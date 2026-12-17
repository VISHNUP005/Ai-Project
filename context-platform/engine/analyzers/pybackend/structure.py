"""Enums, Pydantic schemas and SQLAlchemy tables, read from class bodies. Values are kept exactly as
written (names, types, defaults, constraints); nothing is normalised or renamed."""
from __future__ import annotations

import ast

from .facts import UNRESOLVED, clip, cls_id, evidence, literal, unparse
from .project import Project, dotted

_FUNC = (ast.FunctionDef, ast.AsyncFunctionDef)
_ENUM_BASES = {"enum.Enum", "enum.StrEnum", "enum.IntEnum", "enum.Flag", "enum.IntFlag"}
_INFER = {"int": "Integer", "str": "String", "float": "Float", "bool": "Boolean", "date": "Date",
          "datetime": "DateTime", "time": "Time", "bytes": "LargeBinary", "Decimal": "Numeric"}


def _classes(project: Project):
    for mod in project.modules.values():
        for name, node in mod.defs.items():
            if isinstance(node, ast.ClassDef):
                yield mod, name, node, ("class", mod.name, name, node)


def _lit(node):
    v = literal(node)
    return None if v is UNRESOLVED else v


def _strip_optional(ann: ast.AST | None) -> tuple[ast.AST | None, bool]:
    """(inner annotation, is_optional) for `X | None`, `Optional[X]`, `Union[X, None]`."""
    if ann is None:
        return None, False
    if isinstance(ann, ast.BinOp) and isinstance(ann.op, ast.BitOr):
        sides = [ann.left, ann.right]
        none = [s for s in sides if isinstance(s, ast.Constant) and s.value is None]
        rest = [s for s in sides if s not in none]
        if none and len(rest) == 1:
            return rest[0], True
        if none:
            return ann, True
    if isinstance(ann, ast.Subscript) and (dotted(ann.value) or [""])[-1] == "Optional":
        return ann.slice, True
    return ann, False


# ---------------------------------------------------------------- enums
def extract_enums(project: Project) -> list[dict]:
    out = []
    for mod, name, node, t in _classes(project):
        if not (project.ancestry(t) & _ENUM_BASES):
            continue
        members, extra = [], []
        for item in node.body:
            if isinstance(item, ast.Assign) and len(item.targets) == 1 and isinstance(item.targets[0], ast.Name):
                key = item.targets[0].id
                if key.startswith("_"):
                    continue
                v = literal(item.value)
                members.append({"name": key, "value": None if v is UNRESOLVED else v,
                                "value_source": unparse(item.value), "line": item.lineno})
        out.append({"id": cls_id(mod.name, name), "name": name, "module": mod.name,
                    "bases": [unparse(b) for b in node.bases], "members": members,
                    "evidence": evidence(mod.path, node), "confidence": "high"})
    return sorted(out, key=lambda e: e["id"])


# -------------------------------------------------------------- schemas
def _field_call(value: ast.AST | None):
    return value if isinstance(value, ast.Call) and (dotted(value.func) or [""])[-1] == "Field" else None


def extract_schemas(project: Project) -> list[dict]:
    out = []
    for mod, name, node, t in _classes(project):
        anc = project.ancestry(t)
        if not any(a.endswith("BaseModel") for a in anc):
            continue
        fields, validators, config = [], [], None
        for item in node.body:
            if isinstance(item, ast.AnnAssign) and isinstance(item.target, ast.Name):
                fname = item.target.id
                if fname == "model_config":
                    config = unparse(item.value)
                    continue
                if fname.startswith("_"):
                    continue
                call = _field_call(item.value)
                required, default_src, kw = item.value is None, None, {}
                if call is not None:
                    kw = {k.arg: unparse(k.value) for k in call.keywords if k.arg}
                    first = call.args[0] if call.args else None
                    if first is not None and not (isinstance(first, ast.Constant) and first.value is Ellipsis):
                        default_src = unparse(first)
                    elif "default" in kw:
                        default_src = kw["default"]
                    elif "default_factory" in kw:
                        default_src = f"<factory {kw['default_factory']}>"
                    required = default_src is None
                elif item.value is not None:
                    default_src = unparse(item.value)
                    required = isinstance(item.value, ast.Constant) and item.value.value is Ellipsis
                    if required:
                        default_src = None
                inner, optional = _strip_optional(item.annotation)
                refs = []
                for sub in ast.walk(item.annotation):
                    if isinstance(sub, ast.Name):
                        r = project.resolve(mod, [sub.id])
                        if r and r[0] == "class":
                            refs.append(cls_id(r[1], r[2]))
                fields.append({
                    "name": fname, "annotation": unparse(item.annotation), "required": required,
                    "nullable": optional, "default": default_src,
                    "alias": _lit(call.keywords[[k.arg for k in call.keywords].index("alias")].value)
                    if call is not None and "alias" in kw else None,
                    "constraints": {k: v for k, v in kw.items() if k not in ("default", "default_factory", "alias")},
                    "refs": sorted(set(refs)), "line": item.lineno})
            elif isinstance(item, _FUNC):
                decos = [unparse(d) for d in item.decorator_list]
                if any(("validator" in (d or "")) for d in decos):
                    validators.append({"name": item.name, "decorators": decos,
                                       "evidence": evidence(mod.path, item), "confidence": "high"})
        out.append({"id": cls_id(mod.name, name), "name": name, "module": mod.name,
                    "bases": [unparse(b) for b in node.bases], "config": config, "fields": fields,
                    "validators": validators, "evidence": evidence(mod.path, node), "confidence": "high"})
    return sorted(out, key=lambda e: e["id"])


# --------------------------------------------------------------- tables
def _is_call(node, name):
    return isinstance(node, ast.Call) and (dotted(node.func) or [""])[-1] == name


def _column(project, mod, item: ast.AnnAssign, inherited_from: str | None) -> dict | None:
    call = item.value
    if not _is_call(call, "mapped_column"):
        return None
    inner = item.annotation
    if isinstance(inner, ast.Subscript) and (dotted(inner.value) or [""])[-1] == "Mapped":
        inner = inner.slice
    py_type, optional = _strip_optional(inner)
    kw = {k.arg: k.value for k in call.keywords if k.arg}
    sql_type, fk, type_source = None, None, None
    for a in call.args:
        if _is_call(a, "ForeignKey"):
            fk = _lit(a.args[0]) if a.args else None
        elif sql_type is None:
            sql_type, type_source = unparse(a), "explicit"
    if sql_type is None:
        base = (dotted(py_type) or [unparse(py_type) or ""])[-1] if py_type is not None else ""
        sql_type, type_source = _INFER.get(base), ("inferred_from_annotation" if base in _INFER else "unknown")
    pk = _lit(kw["primary_key"]) is True if "primary_key" in kw else False
    nullable = _lit(kw["nullable"]) if "nullable" in kw else (False if pk else optional)
    enum_ref = None
    if sql_type and sql_type.startswith("Enum("):
        first = call.args[0].args[0] if call.args and isinstance(call.args[0], ast.Call) and call.args[0].args else None
        r = project.resolve(mod, dotted(first)) if first is not None and dotted(first) else None
        if r and r[0] == "class":
            enum_ref = cls_id(r[1], r[2])
    col = {"name": item.target.id, "python_type": unparse(py_type), "sql_type": sql_type, "type_source": type_source,
           "nullable": nullable, "primary_key": pk, "unique": _lit(kw["unique"]) is True if "unique" in kw else False,
           "index": _lit(kw["index"]) is True if "index" in kw else False, "foreign_key": fk,
           "default": unparse(kw["default"]) if "default" in kw else None,
           "server_default": unparse(kw["server_default"]) if "server_default" in kw else None,
           "enum": enum_ref, "line": item.lineno}
    if inherited_from:
        col["inherited_from"] = inherited_from
    return col


def extract_tables(project: Project) -> list[dict]:
    out = []
    for mod, name, node, t in _classes(project):
        anc = project.ancestry(t)
        if not any(a.endswith("DeclarativeBase") or a.endswith(".Base") or a == "Base" for a in anc):
            continue
        tablename = None
        for item in node.body:
            if isinstance(item, ast.Assign) and any(isinstance(x, ast.Name) and x.id == "__tablename__" for x in item.targets):
                v = literal(item.value)
                tablename = None if v is UNRESOLVED else v
        if tablename is None:
            continue
        columns, relationships, constraints, props = [], [], [], []

        def read_body(cls_node, cls_mod, inherited):
            for item in cls_node.body:
                if isinstance(item, ast.AnnAssign) and isinstance(item.target, ast.Name):
                    c = _column(project, cls_mod, item, inherited)
                    if c:
                        columns.append(c)
                elif isinstance(item, ast.Assign) and len(item.targets) == 1 and isinstance(item.targets[0], ast.Name):
                    key = item.targets[0].id
                    if _is_call(item.value, "relationship"):
                        kw = {k.arg: unparse(k.value) for k in item.value.keywords if k.arg}
                        relationships.append({"name": key, "target": _lit(item.value.args[0]) if item.value.args else None,
                                              "options": kw, "line": item.lineno})
                    elif key == "__table_args__" and isinstance(item.value, (ast.Tuple, ast.List)):
                        for el in item.value.elts:
                            if isinstance(el, ast.Call):
                                constraints.append({"kind": (dotted(el.func) or ["?"])[-1], "source": unparse(el), "line": el.lineno})
                elif isinstance(item, _FUNC) and any((dotted(d) or [""])[-1] == "property" for d in item.decorator_list):
                    props.append(item.name)

        # mixin columns first (SQLAlchemy puts mixin columns before the class's own, roughly), then own
        for b in project.base_targets(t):
            if b and b[0] == "class" and not any(a.endswith("DeclarativeBase") for a in project.ancestry(b)) and b[2] != "Base":
                read_body(b[3], project.modules[b[1]], f"{b[1]}.{b[2]}")
        read_body(node, mod, None)
        out.append({"id": f"table:{tablename}", "table": tablename, "class": cls_id(mod.name, name), "module": mod.name,
                    "columns": columns, "relationships": relationships, "constraints": constraints,
                    "properties": props, "evidence": evidence(mod.path, node), "confidence": "high"})
    return sorted(out, key=lambda e: e["id"])
