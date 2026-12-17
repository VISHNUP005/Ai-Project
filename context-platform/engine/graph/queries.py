"""Exact, evidence-backed questions answered by SQL over a snapshot (no model, no guessing)."""
from __future__ import annotations

from collections import Counter

from ..analyzers.pybackend.rules import coverage_status

CHAIN_KINDS = ["calls", "instantiates", "references", "depends_on"]


def reach(store, conn, sid: int, start: str, max_depth: int = 10, kinds=None) -> list[tuple[str, int]]:
    """Functions reachable from ``start`` (shortest depth each) following call/reference/dependency edges."""
    rows = conn.execute(store.sql(
        "WITH RECURSIVE r(node, depth) AS (SELECT %s::text, 0 UNION SELECT e.dst, r.depth + 1 FROM r "
        "JOIN {s}.edges e ON e.snapshot_id = %s AND e.src = r.node WHERE e.kind = ANY(%s) AND r.depth < %s "
        "AND e.dst LIKE 'fn:%%') SELECT node, min(depth) FROM r GROUP BY node ORDER BY min(depth), node"),
        (start, sid, kinds or CHAIN_KINDS, max_depth)).fetchall()
    return [(n, d) for n, d in rows]


def callers(store, conn, sid: int, fn: str, max_depth: int = 10) -> list[tuple[str, int]]:
    """Everything that (transitively) calls/references/depends on ``fn``."""
    rows = conn.execute(store.sql(
        "WITH RECURSIVE r(node, depth) AS (SELECT %s::text, 0 UNION SELECT e.src, r.depth + 1 FROM r "
        "JOIN {s}.edges e ON e.snapshot_id = %s AND e.dst = r.node WHERE e.kind = ANY(%s) AND r.depth < %s "
        "AND e.src LIKE 'fn:%%') SELECT node, min(depth) FROM r GROUP BY node ORDER BY min(depth), node"),
        (fn, sid, CHAIN_KINDS, max_depth)).fetchall()
    return [(n, d) for n, d in rows if n != fn]


def tables_of(store, conn, sid: int, functions: list[str]) -> list[dict]:
    rows = conn.execute(store.sql(
        "SELECT m.dst, e.kind, e.src, e.file, e.line, e.confidence FROM {s}.edges e "
        "JOIN {s}.edges m ON m.snapshot_id = e.snapshot_id AND m.src = e.dst AND m.kind = 'maps_to' "
        "WHERE e.snapshot_id = %s AND e.src = ANY(%s) AND e.kind IN ('references_model', 'instantiates') "
        "ORDER BY m.dst, e.file, e.line"), (sid, functions)).fetchall()
    out: dict[str, dict] = {}
    for table, kind, src, file, line, conf in rows:
        t = out.setdefault(table, {"table": table.removeprefix("table:"), "access": set(), "via": []})
        t["access"].add("constructs" if kind == "instantiates" else "references")
        t["via"].append({"function": src, "file": file, "line": line})
    return [{**v, "access": sorted(v["access"])} for v in out.values()]


def rule_ids_of(store, conn, sid: int, functions: list[str]) -> list[str]:
    rows = conn.execute(store.sql(
        "SELECT substring(dst from 5) FROM {s}.edges WHERE snapshot_id = %s AND kind = 'annotated_with' AND src = ANY(%s) "
        "UNION SELECT substring(en.dst from 5) FROM {s}.edges hv JOIN {s}.edges en ON en.snapshot_id = hv.snapshot_id "
        "AND en.src = hv.dst AND en.kind = 'enforces' WHERE hv.snapshot_id = %s AND hv.kind = 'has_validation' AND hv.src = ANY(%s)"),
        (sid, functions, sid, functions)).fetchall()
    return sorted(r[0] for r in rows)


def route_trace(store, conn, sid: int, route_id: str) -> dict:
    """Handler -> everything it reaches -> tables, rule IDs, validations: all from graph edges."""
    row = conn.execute(store.sql("SELECT dst FROM {s}.edges WHERE snapshot_id=%s AND src=%s AND kind='handled_by'"), (sid, route_id)).fetchone()
    if row is None:
        raise LookupError(f"no such route in this snapshot: {route_id}")
    handler = row[0]
    hops = reach(store, conn, sid, handler)
    fns = [n for n, _ in hops]
    nvals = conn.execute(store.sql("SELECT count(*) FROM {s}.edges WHERE snapshot_id=%s AND kind='has_validation' AND src=ANY(%s)"),
                         (sid, fns)).fetchone()[0]
    return {"route": route_id, "handler": handler, "functions": hops, "tables": tables_of(store, conn, sid, fns),
            "rule_ids": rule_ids_of(store, conn, sid, fns), "validation_count": nvals}


def routes_reaching_table(store, conn, sid: int, table: str) -> list[dict]:
    """Routes whose handler chain reaches a function that references/constructs the table's model."""
    tid = table if table.startswith("table:") else f"table:{table}"
    users = [r[0] for r in conn.execute(store.sql(
        "SELECT DISTINCT e.src FROM {s}.edges e JOIN {s}.edges m ON m.snapshot_id=e.snapshot_id AND m.src=e.dst AND m.kind='maps_to' "
        "WHERE e.snapshot_id=%s AND m.dst=%s AND e.kind IN ('references_model','instantiates')"), (sid, tid)).fetchall()]
    if not users:
        return []
    rows = conn.execute(store.sql(
        "WITH RECURSIVE r(node, depth) AS (SELECT unnest(%s::text[]), 0 UNION SELECT e.src, r.depth + 1 FROM r "
        "JOIN {s}.edges e ON e.snapshot_id = %s AND e.dst = r.node WHERE e.kind = ANY(%s) AND r.depth < 10 AND e.src LIKE 'fn:%%') "
        "SELECT h.src, n.name, min(r.depth) FROM r JOIN {s}.edges h ON h.snapshot_id = %s AND h.dst = r.node AND h.kind = 'handled_by' "
        "JOIN {s}.nodes n ON n.snapshot_id = h.snapshot_id AND n.node_id = h.src GROUP BY h.src, n.name ORDER BY n.name"),
        (users, sid, CHAIN_KINDS, sid)).fetchall()
    return [{"route": r, "name": n, "depth": d} for r, n, d in rows]


def requirement_trace(store, conn, sid: int, rid: str) -> dict:
    rid = rid.removeprefix("req:")
    node = conn.execute(store.sql("SELECT kind, props FROM {s}.nodes WHERE snapshot_id=%s AND node_id=%s"), (sid, f"req:{rid}")).fetchone()
    if node is None:
        raise LookupError(f"unknown requirement {rid}")
    ann = conn.execute(store.sql(
        "SELECT src, file, line, confidence, props->>'ref_kind', props->>'via' FROM {s}.edges "
        "WHERE snapshot_id=%s AND dst=%s AND kind='annotated_with' ORDER BY file, line"), (sid, f"req:{rid}")).fetchall()
    kinds = Counter(a[4] for a in ann)
    vals = conn.execute(store.sql(
        "SELECT v.node_id, v.file, v.line, v.props, hv.src FROM {s}.edges en JOIN {s}.nodes v ON v.snapshot_id=en.snapshot_id AND v.node_id=en.src "
        "LEFT JOIN {s}.edges hv ON hv.snapshot_id=en.snapshot_id AND hv.dst=v.node_id AND hv.kind='has_validation' "
        "WHERE en.snapshot_id=%s AND en.dst=%s AND en.kind='enforces' ORDER BY v.file, v.line"), (sid, f"req:{rid}")).fetchall()
    tests = conn.execute(store.sql(
        "SELECT src, file, line FROM {s}.edges WHERE snapshot_id=%s AND dst=%s AND kind='mentions' ORDER BY file, line"),
        (sid, f"req:{rid}")).fetchall()
    return {"requirement": rid, "declared": node[0] == "requirement", "text": node[1].get("text"),
            "status": coverage_status(kinds), "ref_kinds": dict(kinds),
            "annotations": [{"owner": a[0], "file": a[1], "line": a[2], "confidence": a[3], "ref_kind": a[4], "via": a[5]} for a in ann],
            "validations": [{"id": v[0], "file": v[1], "line": v[2], "status": v[3].get("status"), "code": v[3].get("code"),
                             "guard": v[3].get("guard"), "function": v[4]} for v in vals],
            "tests": [{"test": t[0], "file": t[1], "line": t[2]} for t in tests]}


def find_nodes(store, conn, sid: int, text: str, kind: str | None = None, limit: int = 30) -> list[dict]:
    rows = conn.execute(store.sql(
        "SELECT node_id, kind, name, file, line FROM {s}.nodes WHERE snapshot_id=%s AND (name ILIKE %s OR node_id ILIKE %s) "
        "AND (%s::text IS NULL OR kind=%s) ORDER BY kind, name LIMIT %s"), (sid, f"%{text}%", f"%{text}%", kind, kind, limit)).fetchall()
    return [{"id": a, "kind": b, "name": c, "file": d, "line": e} for a, b, c, d, e in rows]


# ----------------------------------------------------------------------- diff
_DIFF_EDGE_KINDS = ("annotated_with", "enforces", "calls", "references_model", "instantiates", "handled_by", "accepts", "returns")


def diff(store, conn, a: int, b: int) -> dict:
    """What changed from snapshot ``a`` to ``b``: nodes added/removed/changed (by semantic digest, so
    moved code is not a change) and edges added/removed. Locations are ignored on purpose."""
    nodes = conn.execute(store.sql(
        "SELECT coalesce(x.node_id, y.node_id), coalesce(x.kind, y.kind), x.sig, y.sig, x.props, y.props, "
        "coalesce(y.file, x.file), coalesce(y.line, x.line) FROM (SELECT * FROM {s}.nodes WHERE snapshot_id=%s) x "
        "FULL JOIN (SELECT * FROM {s}.nodes WHERE snapshot_id=%s) y ON x.node_id = y.node_id "
        "WHERE x.sig IS DISTINCT FROM y.sig ORDER BY 2, 1"), (a, b)).fetchall()
    out: dict = {"added": {}, "removed": {}, "changed": {}}
    for nid, kind, sa, sb, pa, pb, file, line in nodes:
        if sa is None:
            out["added"].setdefault(kind, []).append(nid)
        elif sb is None:
            out["removed"].setdefault(kind, []).append(nid)
        else:
            keys = sorted(k for k in set(pa) | set(pb) if pa.get(k) != pb.get(k) and k not in ("evidence",))
            entry = {"id": nid, "changed_properties": keys}
            if kind == "table":
                ca, cb = {c["name"] for c in pa["columns"]}, {c["name"] for c in pb["columns"]}
                entry.update(columns_added=sorted(cb - ca), columns_removed=sorted(ca - cb))
            out["changed"].setdefault(kind, []).append(entry)
    key = ("src", "dst", "kind")
    edge_sql = ("SELECT src, dst, kind FROM {s}.edges WHERE snapshot_id=%s AND kind = ANY(%s) GROUP BY src, dst, kind")
    ea = set(conn.execute(store.sql(edge_sql), (a, list(_DIFF_EDGE_KINDS))).fetchall())
    eb = set(conn.execute(store.sql(edge_sql), (b, list(_DIFF_EDGE_KINDS))).fetchall())
    out["edges_added"] = [dict(zip(key, e)) for e in sorted(eb - ea)]
    out["edges_removed"] = [dict(zip(key, e)) for e in sorted(ea - eb)]
    out["summary"] = {"nodes_added": sum(map(len, out["added"].values())), "nodes_removed": sum(map(len, out["removed"].values())),
                      "nodes_changed": sum(map(len, out["changed"].values())),
                      "edges_added": len(out["edges_added"]), "edges_removed": len(out["edges_removed"])}
    return out
