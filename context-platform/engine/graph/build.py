"""Turn analyzer facts into graph nodes and edges (pure functions, no database).

Every edge carries evidence (file, line) and a confidence. Nothing is added that the analyzer did not
prove; unknown rule IDs become explicit placeholder nodes instead of being dropped or invented.
"""
from __future__ import annotations

import hashlib
import json
from collections import Counter

_VOLATILE = {"evidence", "line", "end_line", "confidence", "lines", "file"}   # moving code must not look like a change


def _strip(o):
    if isinstance(o, dict):
        return {k: _strip(v) for k, v in sorted(o.items()) if k not in _VOLATILE}
    if isinstance(o, list):
        return [_strip(x) for x in o]
    return o


def sig(kind: str, name: str, props: dict) -> str:
    """Semantic digest of a node: same code in a different place => same digest."""
    return hashlib.sha256(json.dumps([kind, name, _strip(props)], sort_keys=True, default=str).encode()).hexdigest()[:20]


def _node(nodes: dict, node_id, kind, name, props=None, *, module=None, evidence=None, layer=None, confidence="high"):
    ev = evidence or {}
    props = props or {}
    nodes[node_id] = {"node_id": node_id, "kind": kind, "name": name, "module": module, "file": ev.get("file"),
                      "line": ev.get("line"), "end_line": ev.get("end_line"), "layer": layer,
                      "confidence": confidence, "props": props, "sig": sig(kind, name, props)}


def _edge(edges: list, src, dst, kind, evidence=None, confidence="high", **props):
    ev = evidence or {}
    edges.append({"src": src, "dst": dst, "kind": kind, "file": ev.get("file"), "line": ev.get("line"),
                  "end_line": ev.get("end_line"), "note": ev.get("note"), "confidence": confidence, "props": props})


def build_graph(facts: dict) -> tuple[list[dict], list[dict], dict]:
    nodes: dict[str, dict] = {}
    edges: list[dict] = []

    schemas = {s["id"]: s for s in facts["schemas"]}
    enums = {e["id"]: e for e in facts["enums"]}
    tables_by_class = {t["class"]: t for t in facts["tables"]}

    # ---- modules and symbols
    for s in facts["symbols"]:
        mod = f"module:{s['module']}"
        if mod not in nodes:
            _node(nodes, mod, "module", s["module"], {}, module=s["module"], evidence={"file": s["evidence"]["file"], "line": 1},
                  layer=s["layer"])
        if s["kind"] == "class":
            role = s.get("role", "class")
            props = {"bases": s["bases"], "doc": s["doc"], "body_sha": s["body_sha"]}
            if role == "schema":
                d = schemas[s["id"]]
                props.update(fields=d["fields"], validators=d["validators"], config=d["config"])
            elif role == "enum":
                props.update(members=enums[s["id"]]["members"])
            elif role == "model":
                props.update(table=tables_by_class[s["id"]]["table"])
            _node(nodes, s["id"], role, s["name"], props, module=s["module"], evidence=s["evidence"], layer=s["layer"])
        else:
            props = {k: s[k] for k in ("signature", "decorators", "doc", "class", "is_async", "body_sha")}
            _node(nodes, s["id"], s["kind"], s["qualname"], props, module=s["module"], evidence=s["evidence"],
                  layer=s["layer"], confidence=s["confidence"])
        _edge(edges, mod, s["id"], "contains", s["evidence"])

    # ---- tables, foreign keys, enums used by columns
    for t in facts["tables"]:
        props = {k: t[k] for k in ("columns", "relationships", "constraints", "properties")}
        props["class"] = t["class"]
        _node(nodes, t["id"], "table", t["table"], props, module=t["module"], evidence=t["evidence"], layer="model")
        _edge(edges, t["class"], t["id"], "maps_to", t["evidence"])
    for t in facts["tables"]:
        for c in t["columns"]:
            ev = {"file": t["evidence"]["file"], "line": c["line"]}
            if c["foreign_key"]:
                ref = f"table:{c['foreign_key'].split('.')[0]}"
                if ref in nodes:
                    _edge(edges, t["id"], ref, "foreign_key", ev, column=c["name"], references=c["foreign_key"])
            if c.get("enum") and c["enum"] in nodes:
                _edge(edges, t["id"], c["enum"], "uses_enum", ev, column=c["name"])

    # ---- schema field types
    for s in facts["schemas"]:
        for f in s["fields"]:
            for ref in f["refs"]:
                if ref in nodes and ref != s["id"]:
                    _edge(edges, s["id"], ref, "has_field_of_type", {"file": s["evidence"]["file"], "line": f["line"]}, field=f["name"])

    # ---- routes
    for r in facts["routes"]:
        props = {k: r[k] for k in ("method", "path", "handler", "parameters", "request_body", "response_model", "status_code_effective",
                                   "auth", "dependencies", "tags", "mounted", "router_prefix", "summary") if k in r}
        _node(nodes, r["id"], "route", f"{r['method']} {r['path']}", props, module=r["module"], evidence=r["evidence"],
              layer="router", confidence=r["confidence"])
        _edge(edges, r["id"], r["handler"], "handled_by", r["evidence"], r["confidence"])
        for b in r["request_body"] or []:
            if b["schema"] in nodes:
                _edge(edges, r["id"], b["schema"], "accepts", b["evidence"], parameter=b["name"], required=b["required"])
        for sid in r["response_schemas"]:
            if sid in nodes:
                _edge(edges, r["id"], sid, "returns", r["evidence"])
        for d in r["dependencies"]:
            if d.get("target", "") and d["target"].startswith("fn:") and d["target"] in nodes:
                # the handler depends on it (same convention the chain builder uses)
                _edge(edges, r["handler"], d["target"], "depends_on", d["evidence"], d["confidence"], depth=d["depth"],
                      factory_args=d.get("factory_args"))

    # ---- call / reference edges
    for e in facts["edges"]:
        _edge(edges, e["src"], e["dst"], e["kind"], e["evidence"], e["confidence"])

    # ---- requirements, validations, constants, annotations, tests
    for q in facts["requirements"]:
        _node(nodes, f"req:{q['id']}", "requirement", q["id"], {"text": q["text"], "section": q["section"]}, evidence=q["evidence"])
    for c in facts["constants"]:
        _node(nodes, c["id"], "constant", c["name"], {k: c.get(k) for k in ("value", "value_source", "kind", "owner")},
              module=c["module"], evidence=c["evidence"])
    # validation ids are built from content, not line numbers, so code that merely moves keeps its identity
    vid: dict[str, str] = {}
    seen_vid: Counter = Counter()
    for v in facts["validations"]:
        h = hashlib.sha256(json.dumps([v.get("exception"), v.get("status"), v.get("code"), v.get("message"), v.get("guard"),
                                       v.get("args")], sort_keys=True, default=str).encode()).hexdigest()[:8]
        base = f"validation:{v['function'][3:]}:{h}"
        seen_vid[base] += 1
        vid[v["id"]] = base if seen_vid[base] == 1 else f"{base}#{seen_vid[base]}"
    for v in facts["validations"]:
        props = {k: v.get(k) for k in ("exception", "status", "code", "message", "guard", "args") if k in v}
        _node(nodes, vid[v["id"]], "validation", v.get("code") or v.get("exception") or "raise", props, evidence=v["evidence"])
        if v["function"] in nodes:
            _edge(edges, v["function"], vid[v["id"]], "has_validation", v["evidence"])

    def req_node(rule_id: str) -> str:
        nid = f"req:{rule_id}"
        if nid not in nodes:   # referenced by code but absent from the requirements: keep it visible
            _node(nodes, nid, "requirement_unknown", rule_id, {"declared": False}, confidence="low")
        return nid

    for v in facts["validations"]:
        for link in v["rule_id_links"]:
            _edge(edges, vid[v["id"]], req_node(link["id"]), "enforces",
                  {"file": v["evidence"]["file"], "line": link["line"]}, "high" if link["placement"] == "trailing" else "medium",
                  placement=link["placement"])
    for c in facts["constants"]:
        for rid in c["rule_ids"]:
            _edge(edges, c["id"], req_node(rid), "annotated_with", c["evidence"], ref_kind="constant", via="comment")
    for r in facts["rules"]:
        src = r["function"] or r.get("owner")
        if not src or src not in nodes:
            src = f"file:{r['file']}"
            if src not in nodes:
                _node(nodes, src, "file", r["file"], {}, evidence={"file": r["file"], "line": 1})
        _edge(edges, src, req_node(r["rule_id"]), "annotated_with", r["evidence"], r["confidence"],
              ref_kind=r["ref_kind"], via=r["kind"], link=r["link"])
    for t in facts["test_rule_refs"]:
        tid = f"test:{t['file']}::{t['test']}" if t["test"] else f"file:{t['file']}"
        if tid not in nodes:
            if t["test"]:
                _node(nodes, tid, "test", t["test"], {}, evidence={"file": t["file"], "line": t["line"]})
            else:
                _node(nodes, tid, "file", t["file"], {}, evidence={"file": t["file"], "line": 1})
        _edge(edges, tid, req_node(t["rule_id"]), "mentions", {"file": t["file"], "line": t["line"]}, t["confidence"])

    # ---- Flutter/Dart (present only when the repo has Dart app files and the Dart SDK was available)
    for s in (facts.get("dart") or {}).get("symbols", []):
        if s["kind"] == "class":
            kind = {"widget": "widget", "widget_state": "widget_state", "bloc": "bloc", "repository": "repository", "api_client": "api_client",
                    "model": "dart_model", "enum": "dart_enum"}.get(s["role"], "dart_class")
            props = {k: s[k] for k in ("role_basis", "extends", "extends_args", "implements", "fields", "enum_values", "body_sha")}
        else:
            kind = "dart_method" if s["kind"] == "method" else "dart_function"
            props = {k: s.get(k) for k in ("signature", "is_async", "constructor", "class", "body_sha")}
        _node(nodes, s["id"], kind, s["qualname"], props, module=s["file"], evidence=s["evidence"], layer=s["layer"], confidence=s["confidence"])
    for e in (facts.get("dart") or {}).get("edges", []):
        _edge(edges, e["src"], e["dst"], e["kind"], e["evidence"], e["confidence"], **e["props"])

    # ---- integrity: an edge may only join two existing nodes; anything else is reported, never stored
    ids = set(nodes)
    kept = [e for e in edges if e["src"] in ids and e["dst"] in ids]
    dangling = Counter(e["kind"] for e in edges if not (e["src"] in ids and e["dst"] in ids))
    stats = {"nodes": len(nodes), "edges": len(kept), "dangling_edges_dropped": dict(dangling),
             "nodes_by_kind": dict(Counter(n["kind"] for n in nodes.values())),
             "edges_by_kind": dict(Counter(e["kind"] for e in kept))}
    return sorted(nodes.values(), key=lambda n: n["node_id"]), kept, stats
