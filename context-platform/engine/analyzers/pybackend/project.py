"""Parse a set of Python files into modules and resolve names across them (imports, re-exports,
relative imports, methods) without executing anything."""
from __future__ import annotations

import ast
from pathlib import PurePosixPath

LAYER_BY_FILE = {
    "router.py": "router", "routers.py": "router", "routes.py": "router", "api.py": "router",
    "service.py": "service", "services.py": "service",
    "repository.py": "repository", "repositories.py": "repository", "repo.py": "repository",
    "models.py": "model", "schemas.py": "schema", "deps.py": "dependency", "dependencies.py": "dependency",
    "tasks.py": "job", "scheduler.py": "job", "jobs.py": "job", "main.py": "app",
}
_FUNC = (ast.FunctionDef, ast.AsyncFunctionDef)


def classify_role(path: str) -> str:
    p = PurePosixPath(path)
    parts = p.parts
    if any(x in ("tests", "test") for x in parts) or p.name.startswith("test_") or p.name == "conftest.py":
        return "test"
    if "alembic" in parts or "migrations" in parts:
        return "migration"
    return "app"


def layer_of(path: str) -> str:
    return LAYER_BY_FILE.get(PurePosixPath(path).name, "other")


class Module:
    def __init__(self, name: str, path: str, text: str, tree: ast.Module, is_package: bool):
        self.name, self.path, self.text, self.tree, self.is_package = name, path, text, tree, is_package
        self.lines = text.splitlines()
        self.layer = layer_of(path)
        self.imports: dict[str, tuple] = {}
        self.defs: dict[str, ast.AST] = {}
        self._collect()

    # ---- helpers -------------------------------------------------------
    def segment(self, node: ast.AST) -> str:
        return ast.get_source_segment(self.text, node) or ""

    def line_text(self, lineno: int) -> str:
        return self.lines[lineno - 1] if 0 < lineno <= len(self.lines) else ""

    def _package(self) -> str:
        return self.name if self.is_package else self.name.rpartition(".")[0]

    def _collect(self) -> None:
        def top(body):
            for n in body:
                yield n
                if isinstance(n, (ast.If, ast.Try, ast.With)):
                    for sub in ("body", "orelse", "finalbody"):
                        yield from top(getattr(n, sub, []) or [])
                    for h in getattr(n, "handlers", []) or []:
                        yield from top(h.body)

        for n in top(self.tree.body):
            if isinstance(n, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef)):
                self.defs[n.name] = n
            elif isinstance(n, ast.Assign):
                for t in n.targets:
                    if isinstance(t, ast.Name):
                        self.defs[t.id] = n
            elif isinstance(n, ast.AnnAssign) and isinstance(n.target, ast.Name) and n.value is not None:
                self.defs[n.target.id] = n
        # imports: module level first (wins), then function-level (treated module-wide, noted as a limit)
        for n in list(top(self.tree.body)) + [x for x in ast.walk(self.tree) if isinstance(x, (ast.Import, ast.ImportFrom))]:
            if isinstance(n, ast.Import):
                for a in n.names:
                    if a.asname:
                        self.imports.setdefault(a.asname, ("module", a.name))
                    else:
                        root = a.name.split(".")[0]
                        self.imports.setdefault(root, ("module", root))
            elif isinstance(n, ast.ImportFrom):
                base = n.module or ""
                if n.level:
                    pkg = self._package().split(".") if self._package() else []
                    pkg = pkg[: len(pkg) - (n.level - 1)] if n.level > 1 else pkg
                    base = ".".join(pkg + ([n.module] if n.module else []))
                for a in n.names:
                    if a.name != "*":
                        self.imports.setdefault(a.asname or a.name, ("from", base, a.name))


def kind_of(node: ast.AST) -> str:
    return "class" if isinstance(node, ast.ClassDef) else "function" if isinstance(node, _FUNC) else "var"


class Project:
    def __init__(self):
        self.modules: dict[str, Module] = {}
        self.by_path: dict[str, Module] = {}
        self.parse_errors: list[dict] = []

    @classmethod
    def build(cls, files: dict[str, str]) -> "Project":
        proj = cls()
        pkg_dirs = {str(PurePosixPath(p).parent) for p in files if PurePosixPath(p).name == "__init__.py"}
        for path in sorted(files):
            p = PurePosixPath(path)
            root = p.parent
            while str(root) in pkg_dirs:
                root = root.parent
            rel = p.relative_to(root) if str(root) != "." else p
            parts = list(rel.with_suffix("").parts)
            is_pkg = parts[-1] == "__init__"
            if is_pkg:
                parts = parts[:-1]
            name = ".".join(parts)
            if not name:
                continue
            try:
                tree = ast.parse(files[path], filename=path)
            except (SyntaxError, ValueError, RecursionError) as e:
                proj.parse_errors.append({"file": path, "error": f"{type(e).__name__}: {str(e)[:120]}"})
                continue
            if name in proj.modules:   # two roots with the same module name: keep the first, report the other
                proj.parse_errors.append({"file": path, "error": f"duplicate module name {name}"})
                continue
            m = Module(name, path, files[path], tree, is_pkg)
            proj.modules[name] = m
            proj.by_path[path] = m
        return proj

    # ---- name resolution ----------------------------------------------
    def lookup(self, modname: str, name: str, depth: int = 0):
        m = self.modules.get(modname)
        if m is None or depth > 8:
            return None
        if name in m.defs:
            node = m.defs[name]
            return (kind_of(node), modname, name, node)
        if name in m.imports:
            return self.follow(m, name, depth + 1)
        sub = f"{modname}.{name}"
        return ("module", sub) if sub in self.modules else None

    def follow(self, mod: Module, alias: str, depth: int = 0):
        imp = mod.imports.get(alias)
        if imp is None or depth > 8:
            return None
        if imp[0] == "module":
            return ("module", imp[1]) if imp[1] in self.modules else ("external", imp[1], None)
        _, src, attr = imp
        if src in self.modules:
            hit = self.lookup(src, attr, depth + 1)
            return hit
        sub = f"{src}.{attr}"
        if sub in self.modules:
            return ("module", sub)
        return ("external", src, attr)

    def resolve(self, mod: Module, parts: list[str]):
        """Resolve a dotted name used inside ``mod``. Returns
        ('function'|'class'|'var', module, qualname, node) | ('module', name) | ('external', module, attr) | None."""
        first = parts[0]
        if first in mod.defs:
            node = mod.defs[first]
            t = (kind_of(node), mod.name, first, node)
        elif first in mod.imports:
            t = self.follow(mod, first)
        else:
            return None
        for p in parts[1:]:
            if t is None:
                return None
            if t[0] == "module":
                t = self.lookup(t[1], p)
            elif t[0] == "class":
                meth = self.find_method(t, p)
                t = meth
            elif t[0] == "external":
                return t
            else:
                return None
        return t

    def find_method(self, cls_t, name: str, _seen=None):
        """Method ``name`` on a project class (searching project base classes). None if absent."""
        _, modname, qual, node = cls_t
        for item in node.body:
            if isinstance(item, _FUNC) and item.name == name:
                return ("function", modname, f"{qual}.{name}", item)
        _seen = _seen or set()
        if (modname, qual) in _seen:
            return None
        _seen.add((modname, qual))
        for b in self.base_targets(cls_t):
            if b and b[0] == "class":
                hit = self.find_method(b, name, _seen)
                if hit:
                    return hit
        return None

    def base_targets(self, cls_t) -> list:
        _, modname, _, node = cls_t
        mod = self.modules[modname]
        out = []
        for b in node.bases:
            parts = dotted(b if not isinstance(b, ast.Subscript) else b.value)
            out.append(self.resolve(mod, parts) if parts else None)
        return out

    def ancestry(self, cls_t, _seen=None) -> set[str]:
        """Names of every ancestor: 'module.Class' for project classes, 'module.attr' for external,
        raw dotted text for unresolved (e.g. builtins like 'str')."""
        _, modname, qual, node = cls_t
        _seen = _seen if _seen is not None else set()
        if (modname, qual) in _seen:
            return set()
        _seen.add((modname, qual))
        mod = self.modules[modname]
        out: set[str] = set()
        for b in node.bases:
            base = b.value if isinstance(b, ast.Subscript) else b
            parts = dotted(base)
            if not parts:
                continue
            t = self.resolve(mod, parts)
            if t and t[0] == "class":
                out.add(f"{t[1]}.{t[2]}")
                out |= self.ancestry(t, _seen)
            elif t and t[0] == "external":
                out.add(f"{t[1]}.{t[2]}" if t[2] else t[1])
            else:
                out.add(".".join(parts))
        return out


def dotted(node: ast.AST) -> list[str] | None:
    """['a','b','c'] for a.b.c built only from names and attributes, else None."""
    parts: list[str] = []
    while isinstance(node, ast.Attribute):
        parts.append(node.attr)
        node = node.value
    if isinstance(node, ast.Name):
        parts.append(node.id)
        return parts[::-1]
    return None


def iter_functions(mod: Module):
    """Yield (qualname, node, class_name|None, parent_qualname|None) for every function/method, nested included."""
    def walk(body, prefix: str, cls: str | None, parent: str | None):
        for n in body:
            if isinstance(n, _FUNC):
                q = f"{prefix}{n.name}"
                yield q, n, cls, parent
                yield from walk(n.body, f"{q}.", cls, q)
            elif isinstance(n, ast.ClassDef):
                yield from walk(n.body, f"{prefix}{n.name}.", n.name, parent)
            elif isinstance(n, (ast.If, ast.Try, ast.With, ast.For, ast.While)):
                for sub in ("body", "orelse", "finalbody"):
                    yield from walk(getattr(n, sub, []) or [], prefix, cls, parent)
                for h in getattr(n, "handlers", []) or []:
                    yield from walk(h.body, prefix, cls, parent)
    yield from walk(mod.tree.body, "", None, None)
