"""Hybrid retrieval + token-budgeted context pack.

Flow: understand the prompt (no model) -> candidates (exact: rule IDs / routes / identifiers; semantic: vectors) ->
graph expansion (proven facts with evidence) -> priority packing into a token budget -> explicit "missing / unverified" section.

Principles
* Embeddings only nominate candidates; everything that states a fact (contracts, columns, rules, dependencies, status) comes from the
  graph and is rendered verbatim from stored values. Facts are never reworded or shortened to save tokens: an item that does not
  fit is left out whole and listed under "omitted for budget".
* Sources from different commits are never mixed: vectors are used only if the vector index is at the same commit as the graph snapshot.
* Everything that came from the repository sits inside one untrusted envelope.
* If nothing relevant is found, nothing is injected.
"""
from __future__ import annotations

import hashlib
import json
import os
from dataclasses import dataclass, field

from ..audit import AuditLog
from ..gitread import GitRepo
from ..graph import queries as q
from ..graph import status as gstatus
from ..graph.store import GraphStore
from ..index import indexer
from ..index.state import IndexState
from ..index.vec import Embedder, ServiceDown
from ..scanners import scan_injection
from ..untrusted import PREAMBLE, wrap
from .analyze import analyze_requirement
from .tokens import estimate_tokens

MIN_VECTOR_SCORE = 0.5     # calibrated on Qwen3-Embedding-0.6B: unrelated prompts scored <= 0.41, relevant ones >= 0.54 (HRMS)
REL_CUT = 0.85             # a vector seed must score at least this fraction of the best vector hit
_CACHE: dict[tuple, dict] = {}


@dataclass
class Item:
    section: str
    key: str
    text: str
    priority: int
    symbols: set = field(default_factory=set)
    tokens: int = 0

    def __post_init__(self):
        self.tokens = estimate_tokens(self.text) + 1


SECTION_TITLES = {"req": "REQUIREMENTS MATCHED", "api": "API CONTRACTS (from route analysis)", "mobile": "MOBILE CLIENT CALLERS (Flutter/Dart static analysis)", "rules": "BUSINESS RULES AND CONSTANTS (verbatim)",
                  "schema": "DATA MODEL AND SCHEMAS", "deps": "DEPENDENCY CHAIN (each link: file:line, confidence)", "code": "CODE (candidates found by meaning or name)"}
ORDER = ["req", "api", "mobile", "rules", "schema", "deps", "code"]


def _nodes(store, conn, sid, ids):
    rows = conn.execute(store.sql("SELECT node_id, kind, name, file, line, props, confidence FROM {s}.nodes WHERE snapshot_id=%s AND node_id=ANY(%s)"),
                        (sid, list(ids))).fetchall() if ids else []
    return {r[0]: {"id": r[0], "kind": r[1], "name": r[2], "file": r[3], "line": r[4], "props": r[5], "confidence": r[6]} for r in rows}


def _loc(n):
    return f"{n['file']}:{n['line']}" if n and n.get("file") else "?"


def _field_line(f):
    bits = [f"{f['name']}: {f['annotation']}", "required" if f.get("required") else "optional"]
    if f.get("default") is not None:
        bits.append(f"default={f['default']}")
    if f.get("alias"):
        bits.append(f"alias={f['alias']}")
    if f.get("constraints"):
        bits.append(f"constraints={json.dumps(f['constraints'], sort_keys=True)}")
    return "  " + " | ".join(bits)


def _column_line(c):
    bits = [f"{c['name']}: {c['sql_type']}" + (f" ({c['python_type']})" if c.get("python_type") else ""), "nullable" if c["nullable"] else "not null"]
    for k in ("primary_key", "unique", "index"):
        if c.get(k):
            bits.append(k)
    for k in ("foreign_key", "default", "server_default", "enum"):
        if c.get(k):
            bits.append(f"{k}={c[k]}")
    return "  " + " | ".join(bits)


def _params(route):
    ps = route["props"].get("parameters") or []
    return "; ".join(f"{p['public_name']}[{p['in']}]:{p['type']}{' required' if p['required'] else ''}" for p in ps) or "(none)"


def retrieve(repo_path: str, ref: str, prompt: str, budget: int = 4000, collection: str | None = None, *,
             store: GraphStore | None = None, state: IndexState | None = None, embedder=None, audit: AuditLog | None = None,
             use_vector: bool = True, use_graph: bool = True, use_exact: bool = True, gate: bool = True,
             max_seeds: int = 6, max_routes: int = 3, max_vector_seeds_with_exact: int = 3, min_score: float = MIN_VECTOR_SCORE, cache: bool = True) -> dict:
    repo = os.path.abspath(repo_path)
    store, state = store or GraphStore(), state or IndexState()
    collection = collection or indexer.default_collection(repo)
    qhash = hashlib.sha256(prompt.encode()).hexdigest()[:12]
    git = GitRepo(repo, memo=True)      # one pack = one moment in time: share git answers between the routes
    head = git.resolve(ref)
    result = {"inject": False, "reason": "", "text": "", "tokens_estimate": 0, "budget": budget, "ref": ref, "head": head, "commit": None,
              "stale": None, "seeds": [], "included_symbols": [], "snippet_symbols": [], "omitted": [], "missing": [], "channels": {},
              "analysis": None, "cache_hit": False, "query_sha256": qhash}
    key = (repo, ref, head, qhash, budget, use_vector, use_graph, use_exact, gate, max_seeds, max_routes, max_vector_seeds_with_exact, min_score)
    if cache and key in _CACHE:
        return {**_CACHE[key], "cache_hit": True}

    with store.connect() as conn:
        snap = next((s for s in store.latest_snapshots(conn, repo) if s["ref"] == ref), None)
        if snap is None:
            result["reason"] = f"{ref} has not been indexed (run scripts/sync.py); no context injected"
            return result
        sid, commit = snap["snapshot_id"], snap["commit"]
        result.update(commit=commit, stale=commit != head)
        names = {r[0] for r in conn.execute(store.sql("SELECT DISTINCT name FROM {s}.nodes WHERE snapshot_id=%s AND kind IN "
                                                       "('function','method','class','model','schema','enum','table')"), (sid,))
                 if len(r[0]) >= 6 or "_" in r[0]}
        an = analyze_requirement(prompt, names)
        result["analysis"] = an
        if gate and not an["is_feature_request"]:
            result["reason"] = "not treated as a feature requirement: " + "; ".join(an["reasons"])
            return result

        missing: list[str] = []
        if commit != head:
            missing.append(f"STALE: the index is at {commit[:10]} but {ref} is now at {head[:10]}; newer commits are not reflected.")
        missing.append("Built from committed code only; uncommitted edits in the working tree are not included.")

        # ------------------------------------------------------------ candidates
        cands: dict[str, dict] = {}

        def add(sym, score, source):
            c = cands.setdefault(sym, {"score": 0.0, "sources": []})
            c["score"] = max(c["score"], score)
            if source not in c["sources"]:
                c["sources"].append(source)

        unresolved = False          # explicit references in the prompt that match nothing: worth telling Claude even if nothing else is found
        req_ids: list[str] = []
        route_seeds: list[str] = []
        if use_exact:
            for rid in an["rule_ids"]:
                try:
                    t = q.requirement_trace(store, conn, sid, rid)
                except LookupError:
                    missing.append(f"Rule ID {rid} is in the prompt but not in the requirements of this snapshot.")
                    unresolved = True
                    continue
                req_ids.append(rid)
                for a in t["annotations"]:
                    if a["ref_kind"] == "behavior" and a["owner"].startswith("fn:"):
                        add(a["owner"], 1.0, f"rule {rid}")
                for v in t["validations"]:
                    if v["function"]:
                        add(v["function"], 1.0, f"rule {rid}")
            for r in an["routes"]:
                rid = f"route:{r}"
                if _nodes(store, conn, sid, [rid]):
                    route_seeds.append(rid)
                else:
                    missing.append(f"Route {r} is in the prompt but not found in this snapshot.")
                    unresolved = True
            for ident in an["identifiers"]:
                rows = conn.execute(store.sql("SELECT node_id FROM {s}.nodes WHERE snapshot_id=%s AND kind IN ('function','method','class','model','schema','enum','table') "
                                              "AND (name=%s OR name LIKE %s) ORDER BY node_id LIMIT 3"), (sid, ident, f"%.{ident}")).fetchall()
                if not rows:
                    missing.append(f"Identifier `{ident}` from the prompt matches nothing in this snapshot.")
                    unresolved = True
                for (nid,) in rows:
                    add(nid, 0.95, f"name {ident}")
        vec_hits, vec_text = [], {}
        if use_vector:
            icommit = (state.get(collection, repo, ref) or [None])[0]
            if icommit is None:
                missing.append(f"No vector index for {ref}: semantic search skipped (only exact matches and graph facts used).")
                result["channels"]["vector"] = "not indexed"
            elif icommit != commit:
                missing.append(f"Vector index is at {icommit[:10]} but the graph is at {commit[:10]}; vectors skipped, not mixed.")
                result["channels"]["vector"] = "commit mismatch"
            else:
                try:
                    r = indexer.search_raw(repo, ref, prompt, collection, k=10, state=state, embedder=embedder or Embedder())
                    vec_hits = r["hits"]
                    vec_text = {h["symbol"]: h for h in vec_hits}
                    result["channels"]["vector"] = f"{len(vec_hits)} hits, model {r['model']}"
                except (ServiceDown, LookupError) as e:
                    missing.append(f"Semantic search unavailable ({type(e).__name__}); only exact matches and graph facts used.")
                    result["channels"]["vector"] = "unavailable"
            if vec_hits:
                top = vec_hits[0]["score"]
                room = max_vector_seeds_with_exact if cands else max_seeds
                for h in vec_hits:
                    if room > 0 and h["score"] >= max(min_score, REL_CUT * top):
                        add(h["symbol"], h["score"], "meaning")
                        room -= 1
        ranked = sorted(cands.items(), key=lambda kv: (-kv[1]["score"], kv[0]))[:max_seeds]
        seeds = [{"symbol": s, "score": round(c["score"], 3), "sources": c["sources"]} for s, c in ranked]
        result["seeds"] = seeds
        if not seeds and not route_seeds and not req_ids and not unresolved:
            result["missing"] = list(dict.fromkeys(missing))
            result["reason"] = "nothing relevant found (no exact match, best semantic score below threshold); no context injected"
            result["channels"]["best_vector_score"] = vec_hits[0]["score"] if vec_hits else None
            return result

        # ------------------------------------------------------------ graph expansion
        seed_ids = [s["symbol"] for s in seeds]
        info = _nodes(store, conn, sid, seed_ids + route_seeds)
        route_score: dict[str, float] = {rs: 10.0 for rs in route_seeds}      # a route's score = sum over seeds of seed score / (1 + distance)
        seed_score = {s['symbol']: s['score'] for s in seeds}
        seed_fns: list[str] = []
        tables: dict[str, int] = {}
        schemas: dict[str, int] = {}
        if use_graph:
            for rank, s in enumerate(seed_ids):
                n = info.get(s)
                if n is None:
                    continue
                if n["kind"] in ("function", "method"):
                    seed_fns.append(s)
                    near = [(s, 0)] + q.callers(store, conn, sid, s, max_depth=6)
                    rows = conn.execute(store.sql("SELECT src, dst FROM {s}.edges WHERE snapshot_id=%s AND kind='handled_by' AND dst=ANY(%s)"),
                                        (sid, [x for x, _ in near])).fetchall()
                    depth = dict(near)
                    for rt, h in rows:
                        route_score[rt] = route_score.get(rt, 0.0) + seed_score[s] / (1 + depth[h])
                    for t in q.tables_of(store, conn, sid, [s]):
                        tables.setdefault(f"table:{t['table']}", rank)
                elif n["kind"] in q.DART_KINDS:
                    for r_, d_ in q.dart_routes(store, conn, sid, s):
                        route_score[r_] = route_score.get(r_, 0.0) + seed_score[s] / (2 + d_)
                elif n["kind"] == "model":
                    tid = conn.execute(store.sql("SELECT dst FROM {s}.edges WHERE snapshot_id=%s AND src=%s AND kind='maps_to'"), (sid, s)).fetchone()
                    if tid:
                        tables.setdefault(tid[0], rank)
                elif n["kind"] == "table":
                    tables.setdefault(s, rank)
                    for r in q.routes_reaching_table(store, conn, sid, s):
                        route_score[r["route"]] = route_score.get(r["route"], 0.0) + seed_score[s] / (2 + r["depth"])
                elif n["kind"] == "enum":
                    schemas.setdefault(s, rank)
                    for (tid,) in conn.execute(store.sql("SELECT src FROM {s}.edges WHERE snapshot_id=%s AND dst=%s AND kind='uses_enum' AND src LIKE 'table:%%' ORDER BY src"), (sid, s)).fetchall():
                        tables.setdefault(tid, rank)
                        for r in q.routes_reaching_table(store, conn, sid, tid):
                            route_score[r["route"]] = route_score.get(r["route"], 0.0) + seed_score[s] / (3 + r["depth"])
                elif n["kind"] == "schema":
                    schemas.setdefault(s, rank)
                    for (rt,) in conn.execute(store.sql("SELECT src FROM {s}.edges WHERE snapshot_id=%s AND dst=%s AND kind IN ('accepts','returns') "
                                                        "ORDER BY src LIMIT 3"), (sid, s)).fetchall():
                        route_score[rt] = route_score.get(rt, 0.0) + seed_score[s] / 2
        direct_tables = {k.split(':', 1)[1] for k in tables}
        chosen_routes = [r for r, _ in sorted(route_score.items(), key=lambda kv: (-kv[1], kv[0]))][:max_routes]

        items: list[Item] = []
        mentioned: set[str] = set(seed_ids)
        validations: dict[str, dict] = {}
        rule_ids_used: set[str] = set(req_ids)
        route_notes: list[str] = []
        schema_prio: dict[str, int] = {}
        table_prio: dict[str, int] = {}
        chain_edges: list[tuple] = []
        top_chain: set[str] = set()
        dart_here = q.has_dart(store, conn, sid)
        for ri, rt in enumerate(chosen_routes):
            t = q.route_trace(store, conn, sid, rt)
            node = _nodes(store, conn, sid, [rt])[rt]
            mentioned |= {n for n, _ in t["functions"]}
            p = node["props"]
            st = gstatus.route_status(store, repo, rt, git=git)
            here = next((b for b in st["branches"] if b["ref"] == ref), None)
            labels = " | ".join(here["labels"]) if here else "unknown"
            others = [f"{b['ref']} ({'; '.join(b['labels'][-2:])})" for b in st["branches"] if b["ref"] != ref and b["contract_found"] and
                      b.get("merged", {}).get("status") != "merged"]
            auth = p["auth"]
            body = "; ".join(f"{b['name']}: {b['schema'].split('.')[-1]}{' (required)' if b['required'] else ''}" for b in p["request_body"] or []) or "(none)"
            txt = (f"{node['name']}  [{node['confidence']}]  handler {p['handler']} ({_loc(node)})\n"
                   f"  auth: authenticated={auth['authenticated']} schemes={auth['security_schemes']} minimum_role={auth['required_role']}\n"
                   f"  status: {p.get('status_code_effective')}  response_model: {p.get('response_model')}\n"
                   f"  params: {_params(node)}\n  body: {body}\n"
                   f"  branch status @{ref}: {labels}" + (f"  [verified: {here['verified']['status']}]" if here and 'verified' in here else "")
                   + (f"\n  also on other branches, not merged: {'; '.join(others)}" if others else ""))
            items.append(Item("api", rt, txt, 10 + 3 * ri, {p["handler"]}))
            if dart_here:
                callers = q.mobile_callers(store, conn, sid, rt)
                if callers:
                    lines = [f"{node['name']} is called by the mobile client:"]
                    for e in callers:
                        lines.append(f"  {e['entry_name']}  ({e['file']}:{e['line']}) [{e['confidence']}]")
                        for d in sorted({u["depth"] for u in e["upstream"]})[:3]:
                            lines.append(f"    called by (distance {d}): " + ", ".join(u["name"] for u in e["upstream"] if u["depth"] == d))
                        if e["screens"]:
                            lines.append("  screens: " + "; ".join(f"{s['name']} ({s['precision']}: {s['how']})" for s in e["screens"][:4]))
                    items.append(Item("mobile", rt, "\n".join(lines), 11 + 3 * ri))
                elif ri == 0:
                    missing.append(f"No call to {node['name']} was found in the analysed Dart code (static analysis: calls with run-time paths are not linked).")
            if here:
                if here.get("backend") == "stub":
                    missing.append(f"{node['name']}: backend is a STUB at {ref} ({here['stub_markers'][0]['file']}:{here['stub_markers'][0]['line']}); do not assume it works.")
                if here["merged"]["status"] != "merged" and here.get("backend"):
                    missing.append(f"{node['name']}: {here['merged']['status']} - {here['merged']['basis']}.")
                for u in here["unknown_reasons"]:
                    missing.append(f"{node['name']}: status unknown because {u}.")
                if "contract verified" not in here["labels"]:
                    route_notes.append(node["name"])
            for b in p["request_body"] or []:
                schemas.setdefault(b["schema"], ri)
                schema_prio[b["schema"]] = min(schema_prio.get(b["schema"], 99), 16 + 3 * ri)
            rm = p.get("response_model")
            if rm:
                row = conn.execute(store.sql("SELECT dst FROM {s}.edges WHERE snapshot_id=%s AND src=%s AND kind='returns' LIMIT 1"), (sid, rt)).fetchone()
                if row:
                    schemas.setdefault(row[0], ri + 1)
                    schema_prio[row[0]] = min(schema_prio.get(row[0], 99), 17 + 3 * ri)
            for tb in t["tables"]:
                tables.setdefault(f"table:{tb['table']}", ri + 2)
                direct = any(tb["table"] == x for x in direct_tables)
                table_prio[f"table:{tb['table']}"] = min(table_prio.get(f"table:{tb['table']}", 99), (18 if direct else 38) + 3 * ri)
            if ri == 0:
                rule_ids_used |= set(t["rule_ids"])
                top_chain.update(n for n, _ in t["functions"])
            fns = [n for n, _ in t["functions"]]
            for v in conn.execute(store.sql("SELECT hv.src, v.node_id FROM {s}.edges hv JOIN {s}.nodes v ON v.snapshot_id=hv.snapshot_id AND v.node_id=hv.dst "
                                            "WHERE hv.snapshot_id=%s AND hv.kind='has_validation' AND hv.src=ANY(%s) ORDER BY hv.src, v.line"), (sid, fns)).fetchall():
                validations.setdefault(v[1], {"fn": v[0], "rank": ri})
            if ri < 2:
                for e in conn.execute(store.sql("SELECT src, dst, kind, file, line, confidence FROM {s}.edges WHERE snapshot_id=%s AND src=ANY(%s) AND dst=ANY(%s) "
                                                "AND kind IN ('calls','instantiates','references','depends_on') ORDER BY src, line"), (sid, fns, fns)).fetchall():
                    chain_edges.append((ri, node["name"], e))
        for fn in seed_fns:
            for v in conn.execute(store.sql("SELECT dst FROM {s}.edges WHERE snapshot_id=%s AND kind='has_validation' AND src=%s"), (sid, fn)).fetchall():
                validations.setdefault(v[0], {"fn": fn, "rank": 0})
            for rid in conn.execute(store.sql("SELECT substring(dst from 5) FROM {s}.edges WHERE snapshot_id=%s AND kind='annotated_with' AND src=%s"),
                                    (sid, fn)).fetchall():
                rule_ids_used.add(rid[0])

        # ---- requirements
        ordered_rules = [r for r in req_ids] + sorted(rule_ids_used - set(req_ids))
        for rid in ordered_rules[:8]:
            try:
                t = q.requirement_trace(store, conn, sid, rid)
            except LookupError:
                continue
            txt = f"{rid}: {t['text']}  [code status: {t['status']}; validations: {len(t['validations'])}; tests mentioning: {len(t['tests'])}]"
            items.append(Item("req", rid, txt, 1 if rid in req_ids else 45))
            if t["status"] not in ("annotated_logic",):
                missing.append(f"{rid}: code status is '{t['status']}' (not a proven implementation).")
        # ---- rules (validations verbatim) and constants
        vnodes = _nodes(store, conn, sid, list(validations))
        fnnodes = _nodes(store, conn, sid, {v["fn"] for v in validations.values()})
        for vid, meta in sorted(validations.items(), key=lambda kv: (kv[1]["rank"], kv[0])):
            v = vnodes[vid]
            p = v["props"]
            fnn = fnnodes[meta["fn"]]
            rids = [r[0] for r in conn.execute(store.sql("SELECT substring(dst from 5) FROM {s}.edges WHERE snapshot_id=%s AND src=%s AND kind='enforces'"), (sid, vid))]
            lit = (p.get("args") or {})
            msg = (lit.get("message") or {}).get("literal", p.get("message"))
            args = [f"{k}={val!r}" if k == "message" else f"{k}={val}" for k, val in (("status", p.get("status")), ("code", p.get("code")), ("message", msg)) if val is not None]
            if set(rids) & set(req_ids) or meta["fn"] in seed_fns:
                prio = 14
            elif (fnn["file"] or "").endswith(("deps.py", "security.py")):
                prio = 60
            else:
                prio = 24 + 10 * meta["rank"]
            items.append(Item("rules", vid, f"{_loc(v)} in {fnn['name']}" + (f" [{', '.join(rids)}]" if rids else "") +
                              f": if {p.get('guard')} -> raise {p.get('exception')}({', '.join(args)})", prio, {meta["fn"]}))
        if rule_ids_used:
            for c in conn.execute(store.sql("SELECT c.node_id, c.name, c.file, c.line, c.props FROM {s}.nodes c JOIN {s}.edges e ON e.snapshot_id=c.snapshot_id AND e.src=c.node_id "
                                            "AND e.kind='annotated_with' WHERE c.snapshot_id=%s AND c.kind='constant' AND e.dst=ANY(%s) GROUP BY 1,2,3,4,5 ORDER BY 1"),
                                  (sid, [f"req:{r}" for r in rule_ids_used])).fetchall():
                items.append(Item("rules", c[0], f"{c[2]}:{c[3]}: const {c[1]} = {c[4].get('value_source')}", 20))
        # ---- schemas and tables
        for tid, rank in sorted(tables.items(), key=lambda kv: (kv[1], kv[0]))[:6]:
            n = _nodes(store, conn, sid, [tid]).get(tid)
            if n:
                items.append(Item("schema", tid, f"table {n['name']} ({_loc(n)})\n" + "\n".join(_column_line(c) for c in n["props"]["columns"]) +
                                  (("\n  relationships: " + json.dumps(n["props"]["relationships"], sort_keys=True)) if n["props"].get("relationships") else ""),
                                  table_prio.get(tid, 18 if tid in {f"table:{d}" for d in direct_tables} else 40 + rank)))
        for sc, rank in sorted(schemas.items(), key=lambda kv: (kv[1], kv[0]))[:6]:
            n = _nodes(store, conn, sid, [sc]).get(sc)
            if n and n["kind"] == "schema":
                items.append(Item("schema", sc, f"schema {n['name']} ({_loc(n)})\n" + "\n".join(_field_line(f) for f in n["props"]["fields"]), schema_prio.get(sc, 42 + rank)))
            elif n and n["kind"] == "enum":
                items.append(Item("schema", sc, f"enum {n['name']} ({_loc(n)}): " + ", ".join(f"{m['name']}={m.get('value')!r}" for m in n["props"]["members"]), schema_prio.get(sc, 41)))
        # ---- dependency chain
        by_route: dict[int, list] = {}
        for ri, name, e in chain_edges:
            by_route.setdefault(ri, []).append((name, e))
        for ri, rows in by_route.items():
            shown = rows[:18]
            short = lambda x: x.split(":", 1)[1].replace("app.", "")
            txt = f"from {rows[0][0]}:\n" + "\n".join(f"  {short(e[0])} -{e[2]}-> {short(e[1])}  [{e[3]}:{e[4]}, {e[5]}]" for _, e in shown)
            if len(rows) > len(shown):
                txt += f"\n  (+{len(rows) - len(shown)} more links not shown)"
            items.append(Item("deps", f"chain{ri}", txt, 30 + 10 * ri))
        # ---- code snippets
        texts = {s: vec_text[s] for s in seed_ids if s in vec_text}
        need = [s for s in seed_ids if s not in texts]
        got = indexer.chunk_texts(repo, ref, need, collection, state) if (use_vector and need and result["channels"].get("vector", "").endswith("hits") is False
                                                                          and (state.get(collection, repo, ref) or [None])[0] == commit) else {}
        for s, g in got.items():
            texts[s] = {"text": g["text"], "location": g["location"], "suspicious": g["suspicious"]}
        for rank, s in enumerate(seed_ids):
            if s in texts:
                loc = texts[s]["location"]
                items.append(Item("code", s, f"{s}  ({loc['file']}:{loc['line']}-{loc['end_line']})\n{texts[s]['text']}", 13 if s in top_chain else (16 + rank if rank < 2 else 50 + rank), {s}))
        snippet_syms = {s for s in seed_ids if s in texts}

        # ------------------------------------------------------------ packing
        covered_note: list[str] = []

        def render(sel: list[Item], omitted: list[str]) -> tuple[str, str]:
            parts = []
            for sec in ORDER:
                rows = [i for i in sel if i.section == sec]
                if rows:
                    parts.append(f"## {SECTION_TITLES[sec]}\n" + "\n".join(i.text for i in rows))
            miss = list(dict.fromkeys(missing))
            if covered_note:
                miss.append("Validations (raise statements with status/code/message) of these functions are in their code above, not repeated: " + ", ".join(covered_note))
            if omitted:
                miss.append("Omitted to fit the token budget (ask for these by name if needed): " + "; ".join(omitted))
            miss.append("Semantic hits are candidates, not proof. Graph facts carry the confidence shown; anything not listed here was not checked.")
            parts.append("## MISSING / UNVERIFIED\n" + "\n".join(f"- {m}" for m in miss))
            body = "\n\n".join(parts)
            sus = bool(scan_injection(body))
            header = (f"[Context from the local context platform | {ref} @ {commit[:10]}{' (STALE)' if commit != head else ''} | "
                      f"{len(seeds)} seed(s) | budget {budget} tokens]\n{PREAMBLE}")
            return header + "\n" + wrap(body, source="context-platform", ref=ref, commit=commit, suspicious=sus), body

        order = sorted(items, key=lambda i: (i.priority, i.key))
        selected, omitted = [], []
        full, _ = render([], [])
        used = estimate_tokens(full) + 40
        code_in: set[str] = set()
        covered: set[str] = set()
        for it in order:
            if it.section == "rules" and it.key.startswith("validation:") and it.symbols and it.symbols <= code_in:
                covered |= it.symbols            # the same raise statement is already in the function's code above: no need to repeat it
                continue
            if used + it.tokens <= budget:
                if it.section == "code":
                    code_in |= it.symbols
                selected.append(it)
                used += it.tokens
            elif it.section == "code" and budget - used > 200:
                lines = it.text.split("\n")
                keep = []
                for ln in lines:
                    if used + estimate_tokens("\n".join(keep + [ln])) + 12 > budget:
                        break
                    keep.append(ln)
                if len(keep) >= 8:
                    t = Item("code", it.key, "\n".join(keep) + "\n# [... cut to fit the token budget ...]", it.priority, it.symbols)
                    selected.append(t)
                    used += t.tokens
                    omitted.append(f"{it.key} (code cut)")
                else:
                    omitted.append(f"{it.section}:{it.key}")
            else:
                omitted.append(f"{it.section}:{it.key}")
        covered_note[:] = sorted(covered)
        while True:
            text, body = render(selected, omitted)
            if estimate_tokens(text) <= budget or not selected:
                break
            dropped = selected.pop()
            omitted.append(f"{dropped.section}:{dropped.key}")
        included = set(mentioned) | {s for it in selected for s in it.symbols}
        sel_snip = {it.key for it in selected if it.section == "code"}
        result.update(inject=True, reason="ok", text=text, tokens_estimate=estimate_tokens(text), omitted=omitted, missing=list(dict.fromkeys(missing)),
                      included_symbols=sorted(included), snippet_symbols=sorted(sel_snip),
                      sections={sec: sum(1 for i in selected if i.section == sec) for sec in ORDER})
    if audit:
        audit.event(AuditLog.new_run_id(), "context_retrieval", repo, ref, commit,
                    path=f"query_sha256={qhash} seeds={len(seeds)} tokens={result['tokens_estimate']} budget={budget}")
    if cache:
        _CACHE[key] = result
    return result
