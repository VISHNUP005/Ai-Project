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


# ----------------------------------------------------------------------- Flutter/Dart <-> backend
MOBILE_FORWARD = ("calls_method", "calls_endpoint", "widget_uses_bloc", "injects", "dart_contains")


def has_dart(store, conn, sid: int) -> bool:
    return conn.execute(store.sql("SELECT 1 FROM {s}.nodes WHERE snapshot_id=%s AND kind='dart_method' LIMIT 1"), (sid,)).fetchone() is not None


def _dn(store, conn, sid: int, ids) -> dict[str, dict]:
    rows = conn.execute(store.sql("SELECT node_id, kind, name, file, line FROM {s}.nodes WHERE snapshot_id=%s AND node_id=ANY(%s)"), (sid, list(ids))).fetchall() if ids else []
    return {r[0]: {"id": r[0], "kind": r[1], "name": r[2], "file": r[3], "line": r[4]} for r in rows}


def mobile_callers(store, conn, sid: int, route_id: str, max_depth: int = 6) -> list[dict]:
    """Mobile code that calls a backend route, and everything above it: repository method <- bloc method <- widget code,
    plus the screens (widgets) that use the bloc. Every link keeps its file:line and confidence."""
    rid = route_id if route_id.startswith("route:") else f"route:{route_id}"
    entries = conn.execute(store.sql("SELECT src, file, line, confidence, props FROM {s}.edges WHERE snapshot_id=%s AND dst=%s AND kind='calls_endpoint' "
                                     "ORDER BY file, line"), (sid, rid)).fetchall()
    out = []
    for src, file, line, conf, props in entries:
        seen, frontier, upstream = {src}, [src], []
        for depth in range(1, max_depth + 1):
            nxt = []
            for node in frontier:
                for a, f, ln, c in conn.execute(store.sql("SELECT src, file, line, confidence FROM {s}.edges WHERE snapshot_id=%s AND dst=%s AND kind='calls_method' "
                                                         "ORDER BY src"), (sid, node)).fetchall():
                    if a not in seen:
                        seen.add(a)
                        nxt.append(a)
                        upstream.append({"id": a, "depth": depth, "calls": node, "file": f, "line": ln, "confidence": c})
            frontier = nxt
            if not frontier:
                break
        owners = {}
        for node in [src] + [u["id"] for u in upstream]:
            for (cls,) in conn.execute(store.sql("SELECT src FROM {s}.edges WHERE snapshot_id=%s AND dst=%s AND kind='dart_contains'"), (sid, node)).fetchall():
                owners[node] = cls
        names = _dn(store, conn, sid, set(owners.values()) | seen)
        screens: dict[str, dict] = {}
        callee_of = {u["id"]: u["calls"] for u in upstream}
        for node, cls in owners.items():                      # exact first: the screen's own code calls into the chain
            if names.get(cls, {}).get("kind") == "widget" and node in callee_of:
                screens.setdefault(cls, {"widget": cls, "how": f"{names[node]['name']} calls {names[callee_of[node]]['name']}", "precision": "exact", "file": names[cls]["file"], "line": names[cls]["line"]})
        for node, cls in owners.items():                      # then screens that merely use a bloc that reaches the call
            if names.get(cls, {}).get("kind") == "bloc":
                for w, f, ln, c in conn.execute(store.sql("SELECT src, file, line, confidence FROM {s}.edges WHERE snapshot_id=%s AND dst=%s AND kind='widget_uses_bloc' "
                                                         "ORDER BY src"), (sid, cls)).fetchall():
                    screens.setdefault(w, {"widget": w, "how": f"uses {names[cls]['name']}, which reaches this call", "precision": "class-level", "file": f, "line": ln, "confidence": c})
        wn = _dn(store, conn, sid, screens)
        out.append({"entry": src, "entry_name": names[src]["name"], "file": file, "line": line, "confidence": conf,
                    "http_method": props.get("http_method"), "path_template": props.get("path_template"),
                    "upstream": [{**u, "name": names[u["id"]]["name"]} for u in upstream],
                    "screens": [{**s, "name": wn[w]["name"]} for w, s in sorted(screens.items()) if w in wn]})
    return out


def mobile_chain(store, conn, sid: int, start: str, max_depth: int = 8) -> dict:
    """Forward from a screen/bloc/repository class or method down to backend routes.

    Two passes, so the result says how sure each route is:
      exact        reached only through proven calls (`x.method()` on a typed field, `context.read<B>().method()`, same-class calls)
      class-level  reached only by assuming a screen may call *any* method of a bloc it uses (`widget_uses_bloc`)
    Every link keeps its file:line and confidence."""
    def walk(edge_kinds, seed_nodes, seen):
        frontier, links = list(seed_nodes), []
        for depth in range(1, max_depth + 1):
            nxt = []
            for node in frontier:
                for dst, kind, f, ln, c in conn.execute(store.sql(
                        "SELECT dst, kind, file, line, confidence FROM {s}.edges WHERE snapshot_id=%s AND src=%s AND kind=ANY(%s) ORDER BY kind, dst"),
                        (sid, node, edge_kinds)).fetchall():
                    links.append({"from": node, "to": dst, "kind": kind, "file": f, "line": ln, "confidence": c, "depth": depth})
                    if dst not in seen and not dst.startswith("route:"):
                        seen.add(dst)
                        nxt.append(dst)
            frontier = nxt
            if not frontier:
                break
        return links

    exact_kinds = ["calls_method", "calls_endpoint", "dart_contains"]
    seen = {start}
    links = [dict(l, precision="exact") for l in walk(exact_kinds, [start], seen)]
    exact_nodes = set(seen)
    loose_seeds = []
    for n in sorted(exact_nodes):                                   # blocs a screen uses, found from the screen or its methods
        for dst, f, ln, c in conn.execute(store.sql("SELECT dst, file, line, confidence FROM {s}.edges WHERE snapshot_id=%s AND src=%s AND kind='widget_uses_bloc'"),
                                          (sid, n)).fetchall():
            links.append({"from": n, "to": dst, "kind": "widget_uses_bloc", "file": f, "line": ln, "confidence": c, "depth": 1, "precision": "class-level"})
            if dst not in seen:
                seen.add(dst)
                loose_seeds.append(dst)
    loose_seen = set(seen)
    links += [dict(l, precision="class-level") for l in walk(exact_kinds, loose_seeds, loose_seen)]
    ids = {start} | {l["to"] for l in links} | {l["from"] for l in links}
    nodes = _dn(store, conn, sid, ids)
    exact_routes = {l["to"] for l in links if l["kind"] == "calls_endpoint" and l["precision"] == "exact"}
    all_routes = {l["to"] for l in links if l["kind"] == "calls_endpoint"}
    return {"start": start, "nodes": [nodes[i] for i in sorted(ids) if i in nodes], "links": links,
            "routes": [{"route": r, "precision": "exact" if r in exact_routes else "class-level"} for r in sorted(all_routes)]}


DART_KINDS = ("widget", "widget_state", "bloc", "repository", "api_client", "dart_model", "dart_class", "dart_method", "dart_function")


def dart_routes(store, conn, sid: int, symbol: str) -> list[tuple[str, int]]:
    """Backend routes a Dart symbol reaches through *proven* calls only: [(route id, distance)]."""
    best: dict[str, int] = {}
    for l in mobile_chain(store, conn, sid, symbol, max_depth=6)["links"]:
        if l["kind"] == "calls_endpoint" and l["precision"] == "exact":
            best[l["to"]] = min(best.get(l["to"], 99), l["depth"])
    return sorted(best.items(), key=lambda kv: (kv[1], kv[0]))
