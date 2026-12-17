"""Compare static analysis with a FastAPI OpenAPI document (as an independent oracle).

The engine never runs repository code. The OpenAPI file is supplied from outside (exported by the
project's own tooling/CI, or by tests for repositories we own) and used only to cross-check.
"""
from __future__ import annotations

_METHODS = {"get", "post", "put", "patch", "delete", "options", "head", "trace"}


def _ref_name(schema: dict | None) -> str | None:
    if not schema:
        return None
    ref = schema.get("$ref") or next((s.get("$ref") for s in schema.get("anyOf", []) + schema.get("oneOf", []) if s.get("$ref")), None)
    return ref.rsplit("/", 1)[-1] if ref else None


def compare_openapi(routes: list[dict], schemas: list[dict], enums: list[dict], openapi: dict) -> dict:
    report = {"missing_in_static": [], "extra_in_static": [], "mismatches": []}
    oa_ops = {}
    for path, item in openapi.get("paths", {}).items():
        for m, op in item.items():
            if m in _METHODS:
                oa_ops[(m.upper(), path)] = op
    static = {(r["method"], r["path"]): r for r in routes}
    report["missing_in_static"] = sorted(f"{m} {p}" for (m, p) in oa_ops.keys() - static.keys())
    report["extra_in_static"] = sorted(f"{m} {p}" for (m, p) in static.keys() - oa_ops.keys())

    def mism(route, what, static_v, oa_v):
        report["mismatches"].append({"route": route, "what": what, "static": static_v, "openapi": oa_v})

    for key in sorted(oa_ops.keys() & static.keys()):
        op, r = oa_ops[key], static[key]
        rid = f"{key[0]} {key[1]}"
        oa_params = {(p["name"], p["in"]): p.get("required", False) for p in op.get("parameters", [])}
        st_params = {(p["public_name"], p["in"]): bool(p["required"]) for p in r["parameters"]}
        if set(oa_params) != set(st_params):
            mism(rid, "parameters", sorted(st_params), sorted(oa_params))
        else:
            for k in oa_params:
                if oa_params[k] != st_params[k]:
                    mism(rid, f"parameter required: {k}", st_params[k], oa_params[k])
        body = op.get("requestBody")
        st_body = r["request_body"]
        if bool(body) != bool(st_body):
            mism(rid, "request body present", bool(st_body), bool(body))
        elif body:
            if bool(body.get("required", False)) != any(b["required"] for b in st_body):
                mism(rid, "request body required", any(b["required"] for b in st_body), body.get("required", False))
            oa_schema = _ref_name(next(iter(body["content"].values()), {}).get("schema"))
            st_schema = (st_body[0]["schema"] or "").split(".")[-1] or None
            if oa_schema != st_schema:
                mism(rid, "request body schema", st_schema, oa_schema)
        oa_ok = sorted(int(c) for c in op.get("responses", {}) if c.isdigit() and c.startswith("2"))
        if oa_ok != [r["status_code_effective"]]:
            mism(rid, "success status code", r["status_code_effective"], oa_ok)
        if bool(op.get("security")) != r["auth"]["authenticated"]:
            mism(rid, "requires authentication", r["auth"]["authenticated"], bool(op.get("security")))

    comps = openapi.get("components", {}).get("schemas", {})
    report["schemas_compared"] = report["enums_compared"] = 0
    for s in schemas:
        c = comps.get(s["name"])
        if c is None:
            continue   # not exposed by any route
        report["schemas_compared"] += 1
        oa_props = set(c.get("properties", {}))
        st_props = {f["alias"] or f["name"] for f in s["fields"]}
        if oa_props != st_props and "Generic" not in " ".join(s["bases"]):
            mism(f"schema {s['name']}", "fields", sorted(st_props), sorted(oa_props))
            continue
        oa_req = set(c.get("required", []))
        st_req = {f["alias"] or f["name"] for f in s["fields"] if f["required"]}
        if oa_req != st_req and "Generic" not in " ".join(s["bases"]):
            mism(f"schema {s['name']}", "required fields", sorted(st_req), sorted(oa_req))
    for e in enums:
        c = comps.get(e["name"])
        report["enums_compared"] += c is not None
        if c is not None and c.get("enum") != [m["value"] for m in e["members"]]:
            mism(f"enum {e['name']}", "values", [m["value"] for m in e["members"]], c.get("enum"))
    report["ok"] = not (report["missing_in_static"] or report["extra_in_static"] or report["mismatches"])
    report["routes_compared"] = len(oa_ops.keys() & static.keys())
    return report


def compare_tables(tables: list[dict], metadata: dict) -> dict:
    """metadata: {table: {columns: {name: {nullable, primary_key, foreign_keys: [..]}}}} from SQLAlchemy itself."""
    rep = {"missing_in_static": sorted(set(metadata) - {t["table"] for t in tables}),
           "extra_in_static": sorted({t["table"] for t in tables} - set(metadata)), "mismatches": []}
    for t in tables:
        m = metadata.get(t["table"])
        if not m:
            continue
        st = {c["name"]: c for c in t["columns"]}
        if set(st) != set(m["columns"]):
            rep["mismatches"].append({"table": t["table"], "what": "columns", "static": sorted(st), "sqlalchemy": sorted(m["columns"])})
            continue
        for name, c in st.items():
            o = m["columns"][name]
            for field, a, b in (("nullable", c["nullable"], o["nullable"]), ("primary_key", c["primary_key"], o["primary_key"]),
                                ("foreign_key", c["foreign_key"], (o["foreign_keys"] or [None])[0]),
                                ("sql_type_class", (c["sql_type"] or "").split("(")[0], o["type"])):
                if a != b:
                    rep["mismatches"].append({"table": t["table"], "column": name, "what": field, "static": a, "sqlalchemy": b})
    rep["tables_compared"] = len({t["table"] for t in tables} & set(metadata))
    rep["columns_compared"] = sum(len(t["columns"]) for t in tables if t["table"] in metadata)
    rep["ok"] = not (rep["missing_in_static"] or rep["extra_in_static"] or rep["mismatches"])
    return rep
