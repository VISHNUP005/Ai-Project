"""Business rules as written in code: validations (raise statements with their guard condition),
named constants/config defaults, and the rule IDs that authors annotated in comments/docstrings.

Linking code to requirement IDs here means "the code says it implements ID X" (author annotation,
quoted with file and line). It is NOT proof that the rule is correctly implemented.
"""
from __future__ import annotations

import ast
import io
import re
import tokenize

from .facts import UNRESOLVED, clip, cls_id, evidence, fn_id, literal, unparse
from .project import Module, Project, dotted, iter_functions

RULE_ID = re.compile(r"(?<![A-Za-z0-9])([A-Z]{2,5})-(\d{2})(?!\d)")
RULE_RANGE = re.compile(r"(?<![A-Za-z0-9])([A-Z]{2,5})-(\d{2})\s*\.\.\s*(?:\1-)?(\d{2})(?!\d)")
_CONST = re.compile(r"^[A-Z][A-Z0-9_]{2,}$")
_FUNC = (ast.FunctionDef, ast.AsyncFunctionDef)
_COMPOUND = (ast.If, ast.For, ast.AsyncFor, ast.While, ast.With, ast.AsyncWith, ast.Try, *_FUNC, ast.ClassDef)


# ------------------------------------------------------------- requirements
_ROW = re.compile(r"^\|\s*([A-Z]{2,5}-\d{2})\s*\|(.*)\|\s*$")


def extract_requirements(texts: dict[str, str]) -> list[dict]:
    out = []
    for path, text in sorted(texts.items()):
        if not path.lower().endswith(".md"):
            continue
        section = ""
        for i, line in enumerate(text.splitlines(), 1):
            if line.startswith("#"):
                section = line.lstrip("# ").strip()
            m = _ROW.match(line)
            if m:
                cells = [c.strip() for c in m.group(2).split("|")]
                out.append({"id": m.group(1), "text": " | ".join(c for c in cells if c), "section": section,
                            "evidence": {"file": path, "line": i}, "confidence": "high"})
    return out


# --------------------------------------------------------------- comments
def _comments(mod: Module) -> dict[int, tuple[str, bool]]:
    """line -> (comment text, is_trailing). Trailing means code precedes the comment on that line."""
    out = {}
    try:
        for tok in tokenize.generate_tokens(io.StringIO(mod.text).readline):
            if tok.type == tokenize.COMMENT:
                line = tok.start[0]
                out[line] = (tok.string, bool(mod.line_text(line)[: tok.start[1]].strip()))
    except (tokenize.TokenError, IndentationError, SyntaxError):
        pass
    return out


def _ids(text: str) -> list[str]:
    return [f"{p}-{n}" for p, n in RULE_ID.findall(text)]


def _expand_ranges(text: str) -> list[str]:
    out = []
    for p, a, b in RULE_RANGE.findall(text):
        out += [f"{p}-{n:02d}" for n in range(int(a), int(b) + 1)]
    return out


# --------------------------------------------------------------- raise parsing
def _walk_no_defs(nodes):
    stack = list(nodes)[::-1]
    while stack:
        n = stack.pop()
        yield n
        for child in reversed(list(ast.iter_child_nodes(n))):
            if not isinstance(child, (*_FUNC, ast.ClassDef, ast.Lambda)):
                stack.append(child)


def parse_raise(project: Project, mod: Module, r: ast.Raise) -> dict:
    out: dict = {"line": r.lineno}
    exc = r.exc
    if exc is None:
        return {**out, "exception": None, "note": "re-raise"}
    call = exc if isinstance(exc, ast.Call) else None
    name_node = call.func if call else exc
    parts = dotted(name_node)
    out["exception"] = ".".join(parts) if parts else unparse(name_node)
    if call is None:
        return out
    argnames = None
    t = project.resolve(mod, parts) if parts else None
    if t and t[0] == "class":
        out["exception_ref"] = cls_id(t[1], t[2])
        init = project.find_method(t, "__init__")
        if init:
            argnames = [a.arg for a in init[3].args.args[1:]]
    args = {}
    for i, a in enumerate(call.args):
        args[argnames[i] if argnames and i < len(argnames) else f"arg{i}"] = a
    for k in call.keywords:
        if k.arg:
            args[k.arg] = k.value
    out["args"] = {k: {"source": unparse(v), **({"literal": literal(v)} if literal(v) is not UNRESOLVED else {})}
                   for k, v in args.items()}
    for key, names in (("status", ("status", "status_code")), ("code", ("code", "error_code")),
                       ("message", ("message", "detail", "msg"))):
        for n in names:
            if n in out["args"]:
                a = out["args"][n]
                out[key] = a.get("literal", a["source"]) if key != "message" else a["source"]
                if key == "message" and "literal" in a:
                    out["message_literal"] = a["literal"]
                break
    return out


def _guards(body, target):
    """Chain of (test_source, branch) for the ifs enclosing ``target`` inside ``body`` (outer to inner)."""
    def rec(stmts, chain):
        for s in stmts:
            if s is target:
                return chain
            if isinstance(s, ast.If):
                hit = rec(s.body, chain + [(s, "if")])
                if hit is not None:
                    return hit
                hit = rec(s.orelse, chain + [(s, "else")])
                if hit is not None:
                    return hit
            elif isinstance(s, (_FUNC, ast.ClassDef)):
                continue
            else:
                for f in ("body", "orelse", "finalbody"):
                    hit = rec(getattr(s, f, []) or [], chain)
                    if hit is not None:
                        return hit
                for h in getattr(s, "handlers", []) or []:
                    hit = rec(h.body, chain)
                    if hit is not None:
                        return hit
        return None
    return rec(body, []) or []


def _header_lines(s: ast.stmt) -> tuple[int, int]:
    body = getattr(s, "body", None)
    if isinstance(s, _COMPOUND) and body:
        return s.lineno, body[0].lineno - 1
    return s.lineno, getattr(s, "end_lineno", s.lineno)


def _locate(stmts, line):
    for s in stmts:
        if s.lineno <= line <= (s.end_lineno or s.lineno):
            child = None
            for f in ("body", "orelse", "finalbody"):
                sub = getattr(s, f, None)
                if sub and child is None:
                    child = _locate(sub, line)
            for h in getattr(s, "handlers", []) or []:
                if child is None:
                    child = _locate(h.body, line)
            return child or s
    return None


def _next_stmt(stmts, line):
    best = None
    for n in _walk_no_defs(stmts):
        if isinstance(n, ast.stmt) and n.lineno > line and (best is None or n.lineno < best.lineno):
            best = n
    return best


def _doc_node(node):
    body = getattr(node, "body", [])
    if body and isinstance(body[0], ast.Expr) and isinstance(body[0].value, ast.Constant) and isinstance(body[0].value.value, str):
        return body[0]
    return None


# ------------------------------------------------------------------ main
def extract_rules(project: Project, known_ids: set[str]) -> dict:
    validations, rules, constants = [], [], []
    prefixes = {i.split("-")[0] for i in known_ids}
    for mod in project.modules.values():
        comments = _comments(mod)
        funcs = list(iter_functions(mod))

        def enclosing(line):
            best = None
            for q, node, cls, parent in funcs:
                if node.lineno <= line <= (node.end_lineno or node.lineno) and (best is None or node.lineno >= best[1].lineno):
                    best = (q, node)
            return best

        def known(ids):
            return [i for i in ids if not prefixes or i.split("-")[0] in prefixes]

        # -- validations: every raise inside a function
        for q, fn, cls, parent in funcs:
            for n in _walk_no_defs(fn.body):
                if not isinstance(n, ast.Raise):
                    continue
                chain = _guards(fn.body, n)
                guard = chain[-1] if chain else None
                links, seen_links = [], set()

                def collect(lo, hi, with_above):
                    rng = list(range(lo, hi + 1))
                    if with_above:                       # own-line comments directly above the statement
                        ln = lo - 1
                        while ln in comments and not comments[ln][1]:
                            rng.append(ln)
                            ln -= 1
                    for ln in rng:
                        if ln in comments:
                            for i in known(_ids(comments[ln][0])):
                                if (i, ln) not in seen_links:
                                    seen_links.add((i, ln))
                                    links.append({"id": i, "line": ln, "placement": "trailing" if comments[ln][1] else "above"})

                collect(n.lineno, n.end_lineno or n.lineno, guard is None)
                if guard:
                    g, branch = guard
                    lo, hi = _header_lines(g)
                    collect(lo, hi if branch == "if" else g.lineno, True)
                ids = sorted({x["id"] for x in links})
                rec = parse_raise(project, mod, n)
                rec.update({
                    "id": f"validation:{mod.name}.{q}:{n.lineno}", "function": fn_id(mod.name, q), "file": mod.path,
                    "guard": (unparse(guard[0].test) if guard[1] == "if" else f"not ({unparse(guard[0].test)})") if guard else None,
                    "guard_chain": [(unparse(g.test) if b == "if" else f"not ({unparse(g.test)})") for g, b in chain],
                    "rule_ids": ids, "rule_id_links": links, "snippet": clip(mod.segment(n)), "evidence": evidence(mod.path, n, "raise"),
                    "confidence": "high"})
                validations.append(rec)

        # -- rule mentions in comments
        for line, (text, trailing) in sorted(comments.items()):
            ids = known(_ids(text))
            if not ids:
                continue
            enc = enclosing(line)
            body = enc[1].body if enc else mod.tree.body
            stmt = _locate(body, line) if trailing else _next_stmt(body, line)
            if stmt is None:
                continue
            anchor = {"line": stmt.lineno}
            if isinstance(stmt, _COMPOUND) and getattr(stmt, "body", None):
                lo, hi = _header_lines(stmt)
                anchor["snippet"] = clip("\n".join(mod.lines[lo - 1:hi]).strip())
                if isinstance(stmt, ast.If):
                    anchor["type"], anchor["condition"] = "if_condition", unparse(stmt.test)
                    anchor["effects"] = [parse_raise(project, mod, r) for r in _walk_no_defs(stmt.body) if isinstance(r, ast.Raise)]
                else:
                    anchor["type"] = "block_header"
            else:
                anchor["type"] = "statement"
                anchor["snippet"] = clip(mod.segment(stmt))
                if isinstance(stmt, ast.Raise):
                    anchor["effects"] = [parse_raise(project, mod, stmt)]
            for i in ids:
                rules.append({"rule_id": i, "kind": "comment", "function": fn_id(mod.name, enc[0]) if enc else None,
                              "file": mod.path, "line": line, "anchor": anchor,
                              "evidence": {"file": mod.path, "line": line, "note": text.strip()[:160]},
                              "link": "author_annotation",
                              "confidence": "high" if trailing else "medium"})

        # -- rule mentions in docstrings
        scopes = [("module", None, mod.tree)] + [("function", fn_id(mod.name, q), n) for q, n, *_ in funcs] + \
                 [("class", cls_id(mod.name, n.name), n) for n in mod.defs.values() if isinstance(n, ast.ClassDef)]
        for kind, ident, node in scopes:
            doc = ast.get_docstring(node, clean=False)
            dn = _doc_node(node)
            if not doc or dn is None:
                continue
            found = [(i, "medium") for i in known(_ids(doc))]
            ranged = set(known(_expand_ranges(doc)))
            have = {i for i, _ in found}
            found += [(i, "low") for i in sorted(ranged - have)]
            for i, conf in found:
                rules.append({"rule_id": i, "kind": f"{kind}_docstring", "function": ident if kind == "function" else None,
                              "owner": ident, "file": mod.path, "line": dn.lineno,
                              "anchor": {"type": "definition", "line": getattr(node, "lineno", 1),
                                         "snippet": clip(doc.strip().split("\n")[0])},
                              "evidence": {"file": mod.path, "line": dn.lineno, "note": "docstring"},
                              "link": "author_annotation" if conf == "medium" else "docstring_range_expansion",
                              "confidence": conf})

        # -- constants and config defaults
        def add_const(name, node, value, owner=None, kind="module_constant"):
            lit = literal(value)
            lines = range(node.lineno, (node.end_lineno or node.lineno) + 1)
            ids = sorted({i for ln in lines if ln in comments for i in known(_ids(comments[ln][0]))})
            constants.append({"id": f"const:{mod.name}.{owner + '.' if owner else ''}{name}", "name": name, "kind": kind,
                              "module": mod.name, "owner": owner, "value_source": clip(unparse(value)),
                              **({"value": lit} if lit is not UNRESOLVED else {}), "rule_ids": ids,
                              "evidence": evidence(mod.path, node), "confidence": "high"})

        for name, node in mod.defs.items():
            if isinstance(node, (ast.Assign, ast.AnnAssign)) and _CONST.match(name) and node.value is not None:
                add_const(name, node, node.value)
            elif isinstance(node, ast.ClassDef) and (mod.path.endswith("config.py") or name == "Settings") and \
                    any("dataclass" in (unparse(d) or "") for d in node.decorator_list):
                for item in node.body:
                    if isinstance(item, ast.AnnAssign) and isinstance(item.target, ast.Name) and item.value is not None:
                        add_const(item.target.id, item, item.value, owner=name, kind="config_default")
    return {"validations": sorted(validations, key=lambda v: (v["file"], v["evidence"]["line"])),
            "rules": sorted(rules, key=lambda r: (r["rule_id"], r["file"], r["line"])),
            "constants": sorted(constants, key=lambda c: c["id"])}


def coverage_status(kinds) -> str:
    """Requirement status from the kinds of places an ID is annotated (a Counter of ref_kind)."""
    if kinds.get("behavior"):
        return "annotated_logic"
    if kinds.get("stub"):
        return "annotated_stub_only"
    if kinds.get("declaration") or kinds.get("constant"):
        return "annotated_declaration_or_constant_only"
    if kinds.get("doc"):
        return "mentioned_in_docstring_only"
    return "docstring_range_only" if kinds.get("doc_range") else "not_referenced_in_code"


# ------------------------------------------------------------- test refs
_TEST_ID = re.compile(r"(?<![A-Za-z0-9])([A-Z]{2,5})[-_](\d{2})(?!\d)")


def extract_test_refs(files: dict[str, str], known_ids: set[str]) -> list[dict]:
    """Which tests mention which rule IDs (in names, comments, docstrings). Medium confidence:
    a mention is a claim by the test author, not proof the test exercises the rule."""
    prefixes = {i.split("-")[0] for i in known_ids}
    out = []
    for path, text in sorted(files.items()):
        try:
            tree = ast.parse(text)
        except (SyntaxError, ValueError):
            tree = None
        funcs = [(n.name, n.lineno, n.end_lineno) for n in ast.walk(tree) if isinstance(n, _FUNC)] if tree else []
        for lineno, line in enumerate(text.splitlines(), 1):
            for p, n in _TEST_ID.findall(line):
                if prefixes and p not in prefixes:
                    continue
                inner = [f for f in funcs if f[1] <= lineno <= (f[2] or f[1])]
                name = max(inner, key=lambda f: f[1])[0] if inner else None
                out.append({"rule_id": f"{p}-{n}", "file": path, "line": lineno, "test": name, "confidence": "medium"})
    return out
