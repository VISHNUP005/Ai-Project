"""The 8 platform tools (Phase 8). Thin, read-only wrappers over the graph, index and retrieval code.

Each tool returns a plain dict. Every result carries ``repo``, ``ref``, ``commit`` and ``stale``; every fact keeps its
file:line evidence and confidence; search hits are labelled as *candidates*. Every call is written to the audit log
(a hash of the query, never the query text). Repo text is wrapped as untrusted by the MCP layer (``engine.mcp_server``).

Only repositories listed in ``config/repos.json`` can be queried.
"""
from __future__ import annotations

import hashlib
import os

from . import registry
from .audit import AuditLog, AuditUnavailable
from .graph import queries as q
from .graph import status as gstatus
from .graph.store import GraphStore
from .gitread import GitPolicyError, GitRepo
from .index import indexer
from .index.state import IndexState
from .index.vec import Embedder, ServiceDown
from .retrieve.analyze import analyze_requirement as _analyze
from .retrieve.pack import _nodes, retrieve

KINDS_SCHEMA = ("table", "model", "schema", "enum")
SYMBOL_KINDS = ("function", "method", "class", "model", "schema", "enum", "table")


class ToolError(Exception):
    """A problem the caller should see verbatim (unknown repo, not indexed, audit unavailable, bad arguments)."""


class Platform:
    """Holds the stores. One per process; connections are opened per call."""

    def __init__(self, store: GraphStore | None = None, state: IndexState | None = None, embedder=None,
                 audit: AuditLog | None = None, repos: list[dict] | None = None, actor: str = "claude-mcp"):
        self.store, self.state, self.embedder = store or GraphStore(), state or IndexState(), embedder
        self.audit = audit or AuditLog(actor=actor)
        self._repos = repos

    def repo(self, repo: str | None) -> dict:
        try:
            return registry.get(repo, self._repos)
        except LookupError as e:
            raise ToolError(str(e)) from e

    def log(self, tool: str, repo: str, ref: str, commit: str | None, query: str) -> None:
        """No audit, no access: if the log cannot be written the tool stops."""
        h = hashlib.sha256(query.encode()).hexdigest()[:12]
        try:
            self.audit.event(AuditLog.new_run_id(), f"tool:{tool}", repo, ref, commit, path=f"query_sha256={h}")
        except AuditUnavailable as e:
            raise ToolError(f"audit log unavailable, refusing to read the repository: {e}") from e

    def open(self, tool: str, repo: str | None, ref: str | None, query: str):
        """Resolve repo/ref, find the snapshot, audit. Returns (entry, ref, conn, snapshot, head)."""
        entry = self.repo(repo)
        ref = ref or entry["ref"]
        try:
            head = GitRepo(entry["path"]).resolve(ref)
        except GitPolicyError as e:
            raise ToolError(str(e)) from e
        conn = self.store.connect()
        snap = next((s for s in self.store.latest_snapshots(conn, entry["path"]) if s["ref"] == ref), None)
        self.log(tool, entry["path"], ref, snap["commit"] if snap else head, query)
        if snap is None:
            conn.close()
            raise ToolError(f"{ref} is not indexed. Run: uv run python scripts/sync.py {entry['path']} --ref {ref}")
        return entry, ref, conn, snap, head

    def base(self, entry, ref, snap, head) -> dict:
        return {"repo": entry["path"], "ref": ref, "commit": snap["commit"], "stale": snap["commit"] != head,
                **({"stale_reason": f"index is at {snap['commit'][:10]} but {ref} is now at {head[:10]}"} if snap["commit"] != head else {})}

    def semantic(self, entry, ref, text: str, k: int = 8) -> tuple[list[dict], str | None]:
        """Vector candidates (never proof). Returns (hits, problem)."""
        try:
            r = indexer.search_raw(entry["path"], ref, text, entry.get("collection"), k=k, state=self.state, embedder=self.embedder or Embedder())
        except ServiceDown as e:
            return [], f"semantic search unavailable ({e}); only exact matches used"
        except LookupError as e:
            return [], str(e)
        return r["hits"], None if not r["stale"] else f"vector index is at {r['commit'][:10]}, behind {ref}"


def _kw(text: str) -> list[str]:
    return [w for w in _analyze(text)["keywords"] if len(w) >= 3]


def _node_names(P: Platform, conn, sid) -> set[str]:
    rows = conn.execute(P.store.sql("SELECT DISTINCT name FROM {s}.nodes WHERE snapshot_id=%s AND kind=ANY(%s)"), (sid, list(SYMBOL_KINDS)))
    return {r[0] for r in rows if len(r[0]) >= 6 or "_" in r[0]}


def _match_nodes(P: Platform, conn, sid: int, kinds: tuple, words: list[str]) -> dict[str, dict]:
    """Nodes of ``kinds`` whose name contains any word; value has the matched words."""
    out: dict[str, dict] = {}
    for w in words:
        for n in q.find_nodes(P.store, conn, sid, w, None, 60):
            if n["kind"] in kinds:
                out.setdefault(n["id"], {**n, "words": []})["words"].append(w)
    return out


def _evidence(n: dict) -> dict:
    return {"file": n["file"], "line": n["line"], "confidence": n["confidence"]}


# ------------------------------------------------------------------------------------------------ 1
def analyze_requirement(P: Platform, prompt: str, repo: str | None = None, ref: str | None = None) -> dict:
    """What the requirement refers to: rule IDs, routes, identifiers, keywords, and which of them exist in the code."""
    entry, ref, conn, snap, head = P.open("analyze_requirement", repo, ref, prompt)
    with conn:
        sid = snap["snapshot_id"]
        an = _analyze(prompt, _node_names(P, conn, sid))
        resolved = {"rule_ids": [], "routes": [], "identifiers": []}
        for rid in an["rule_ids"]:
            try:
                t = q.requirement_trace(P.store, conn, sid, rid)
                resolved["rule_ids"].append({"id": rid, "found": True, "text": t["text"], "code_status": t["status"]})
            except LookupError:
                resolved["rule_ids"].append({"id": rid, "found": False})
        for r in an["routes"]:
            n = _nodes(P.store, conn, sid, [f"route:{r}"]).get(f"route:{r}")
            resolved["routes"].append({"route": r, "found": bool(n), **(_evidence(n) if n else {})})
        for ident in an["identifiers"]:
            rows = conn.execute(P.store.sql("SELECT node_id, kind, file, line, confidence FROM {s}.nodes WHERE snapshot_id=%s AND kind=ANY(%s) "
                                            "AND (name=%s OR name LIKE %s) ORDER BY node_id LIMIT 3"), (sid, list(SYMBOL_KINDS), ident, f"%.{ident}")).fetchall()
            resolved["identifiers"].append({"name": ident, "found": bool(rows),
                                            "matches": [{"id": a, "kind": b, "file": c, "line": d, "confidence": e} for a, b, c, d, e in rows]})
        hits, problem = P.semantic(entry, ref, prompt, 6)
    cands = [{"symbol": h["symbol"], "kind": h["kind"], "score": h["score"], "file": h["location"]["file"], "line": h["location"]["line"]} for h in hits]
    return {**P.base(entry, ref, snap, head), "analysis": an, "resolved": resolved, "semantic_candidates": cands,
            "semantic_candidates_note": "found by meaning: candidates only, not proof of relevance",
            **({"semantic_problem": problem} if problem else {})}


# ------------------------------------------------------------------------------------------------ 2
def find_relevant_schema(P: Platform, query: str, repo: str | None = None, ref: str | None = None, limit: int = 6) -> dict:
    """Tables, models, request/response schemas and enums that match the query, with their definitions verbatim."""
    entry, ref, conn, snap, head = P.open("find_relevant_schema", repo, ref, query)
    with conn:
        sid = snap["snapshot_id"]
        found: dict[str, dict] = {}
        for nid, n in _match_nodes(P, conn, sid, KINDS_SCHEMA, _kw(query)).items():
            found[nid] = {"score": 0.3 * len(set(n["words"])), "by": [f"name contains '{w}'" for w in sorted(set(n["words"]))]}
        hits, problem = P.semantic(entry, ref, query, 8)
        for h in hits:
            if h["score"] < 0.5:
                continue
            targets = [h["symbol"]] if h["kind"] in KINDS_SCHEMA else []
            if h["kind"] in ("function", "method"):
                targets += [f"table:{t['table']}" for t in q.tables_of(P.store, conn, sid, [h["symbol"]])]
            for t in targets:
                f = found.setdefault(t, {"score": 0.0, "by": []})
                f["score"] = max(f["score"], h["score"])
                f["by"].append(f"meaning ({h['score']}) via {h['symbol']}")
        top = sorted(found.items(), key=lambda kv: (-kv[1]["score"], kv[0]))[:limit]
        nodes = _nodes(P.store, conn, sid, [k for k, _ in top])
        results = []
        for nid, f in top:
            n = nodes.get(nid)
            if n:
                results.append({"id": nid, "kind": n["kind"], "name": n["name"], **_evidence(n), "matched_by": f["by"], "definition": n["props"]})
    return {**P.base(entry, ref, snap, head), "results": results,
            "note": "definitions are verbatim facts from static analysis; 'matched_by' says why each was suggested",
            **({"semantic_problem": problem} if problem else {})}


# ------------------------------------------------------------------------------------------------ 3
def _route_summary(node: dict) -> dict:
    p = node["props"]
    return {"route": node["name"], "id": node["id"], **_evidence(node), "handler": p["handler"], "auth": p["auth"],
            "status_code": p.get("status_code_effective"), "response_model": p.get("response_model"),
            "parameters": p.get("parameters"), "request_body": p.get("request_body")}


def _branch_view(st: dict) -> list[dict]:
    return [{"ref": b["ref"], "commit": b["commit"], "labels": b["labels"], "stale": b["stale"],
             "backend": b.get("backend"), "merged": (b.get("merged") or {}).get("status"),
             "verified": (b.get("verified") or {}).get("status"), "unknown_because": b["unknown_reasons"]} for b in st["branches"]]


def find_relevant_apis(P: Platform, query: str | None = None, route: str | None = None, repo: str | None = None, ref: str | None = None,
                       limit: int = 4) -> dict:
    """Endpoints matching a route ('POST /api/v1/x') or a description, with the exact contract and its branch status."""
    if not (query or route):
        raise ToolError("give `query` or `route`")
    entry, ref, conn, snap, head = P.open("find_relevant_apis", repo, ref, f"{route or ''}|{query or ''}")
    problem = None
    git = GitRepo(entry["path"], memo=True)        # one call = one moment: routes share the per-branch git answers
    with conn:
        sid = snap["snapshot_id"]
        score: dict[str, dict] = {}
        if route:
            rid = f"route:{route.removeprefix('route:')}"
            score[rid] = {"score": 10.0, "by": ["exact route"]}
        if query:
            for nid, n in _match_nodes(P, conn, sid, ("route",), _kw(query)).items():
                score.setdefault(nid, {"score": 0.0, "by": []})
                score[nid]["score"] += 0.3 * len(set(n["words"]))
                score[nid]["by"] += [f"route path contains '{w}'" for w in sorted(set(n["words"]))]
            hits, problem = P.semantic(entry, ref, query, 8)
            for h in hits:
                if h["score"] < 0.5 or h["kind"] not in ("function", "method"):
                    continue
                near = [(h["symbol"], 0)] + q.callers(P.store, conn, sid, h["symbol"], 6)
                depth = dict(near)
                for rt, handler in conn.execute(P.store.sql("SELECT src, dst FROM {s}.edges WHERE snapshot_id=%s AND kind='handled_by' AND dst=ANY(%s)"),
                                                (sid, list(depth))).fetchall():
                    s = score.setdefault(rt, {"score": 0.0, "by": []})
                    s["score"] += h["score"] / (1 + depth[handler])
                    s["by"].append(f"meaning ({h['score']}) via {h['symbol']} at depth {depth[handler]}")
                if h["symbol"].startswith(("dfn:", "dcls:")):               # a Dart hit: follow its proven calls to backend routes
                    for rt, d_ in q.dart_routes(P.store, conn, sid, h["symbol"]):
                        s = score.setdefault(rt, {"score": 0.0, "by": []})
                        s["score"] += h["score"] / (2 + d_)
                        s["by"].append(f"meaning ({h['score']}) via mobile code {h['symbol'].split('::')[-1]} (calls it, distance {d_})")
        top = [k for k, _ in sorted(score.items(), key=lambda kv: (-kv[1]["score"], kv[0]))[:limit]]
        nodes = _nodes(P.store, conn, sid, top)
        results = []
        for rid in top:
            n = nodes.get(rid)
            if n is None:
                results.append({"route": rid.removeprefix("route:"), "found": False, "note": f"not in the snapshot of {ref}"})
                continue
            called_by = None
            if q.has_dart(P.store, conn, sid):
                called_by = [{"repository_method": e["entry_name"], "file": e["file"], "line": e["line"], "confidence": e["confidence"],
                              "chain_up": [u["name"] for u in e["upstream"]], "screens": [{"name": s["name"], "precision": s["precision"]} for s in e["screens"]]}
                             for e in q.mobile_callers(P.store, conn, sid, rid)]
            results.append({**_route_summary(n), **({"called_by_mobile": called_by} if called_by is not None else {}),
                            "matched_by": score[rid]["by"], "found": True,
                            "branch_status": _branch_view(gstatus.route_status(P.store, entry["path"], rid, git=git))})
    return {**P.base(entry, ref, snap, head), "results": results,
            "note": "contracts are static-analysis facts with evidence; branch_status says where each is implemented/merged",
            **({"semantic_problem": problem} if problem else {})}


# ------------------------------------------------------------------------------------------------ 4
def get_dependency_map(P: Platform, route: str | None = None, function: str | None = None, repo: str | None = None,
                       ref: str | None = None, max_depth: int = 6) -> dict:
    """What a route (or function) reaches, and what reaches a function; every link has file:line and confidence."""
    if bool(route) == bool(function):
        raise ToolError("give exactly one of `route` or `function`")
    entry, ref, conn, snap, head = P.open("get_dependency_map", repo, ref, route or function or "")
    with conn:
        sid = snap["snapshot_id"]
        out: dict = {**P.base(entry, ref, snap, head)}
        if route:
            try:
                t = q.route_trace(P.store, conn, sid, f"route:{route.removeprefix('route:')}")
            except LookupError as e:
                raise ToolError(str(e)) from e
            fns = [n for n, _ in t["functions"]]
            start = t["handler"]
            out.update(route=t["route"], handler=t["handler"], reaches=[{"function": n, "depth": d} for n, d in t["functions"]],
                       tables=t["tables"], rule_ids=t["rule_ids"], validations=t["validation_count"])
            if q.has_dart(P.store, conn, sid):
                out["mobile_callers"] = q.mobile_callers(P.store, conn, sid, t["route"])
        elif function.startswith(("dcls:", "dfn:")):
            chain = q.mobile_chain(P.store, conn, sid, function)
            if len(chain["nodes"]) <= 1 and not chain["links"]:
                raise ToolError(f"{function} is not a Dart symbol in this snapshot (or it reaches nothing)")
            backend = []
            for r in chain["routes"]:
                try:
                    bt = q.route_trace(P.store, conn, sid, r["route"])
                    backend.append({**r, "handler": bt["handler"], "tables": [x["table"] for x in bt["tables"]], "rule_ids": bt["rule_ids"]})
                except LookupError:
                    backend.append({**r, "handler": None})
            return {**out, "dart_start": function, "reaches": chain["nodes"], "links": chain["links"], "backend_routes": backend,
                    "note": "precision 'exact' = proven calls; 'class-level' = the screen uses a bloc, any of whose methods may be called"}
        else:
            fid = function if function.startswith("fn:") else None
            if fid is None:
                rows = q.find_nodes(P.store, conn, sid, function, "function", 5) + q.find_nodes(P.store, conn, sid, function, "method", 5)
                exact = [r for r in rows if r["name"] == function or r["name"].endswith("." + function) or r["id"] == f"fn:{function}"]
                if len(exact) != 1:
                    raise ToolError(f"`{function}` matches {len(exact)} functions; pass the full id. Candidates: " +
                                    ", ".join(r["id"] for r in (exact or rows)[:8]))
                fid = exact[0]["id"]
            hops = q.reach(P.store, conn, sid, fid, max_depth)
            callers = q.callers(P.store, conn, sid, fid, max_depth)
            fns = [n for n, _ in hops] + [n for n, _ in callers]
            start = fid
            routes = [{"route": r[0], "handler": r[1]} for r in conn.execute(
                P.store.sql("SELECT src, dst FROM {s}.edges WHERE snapshot_id=%s AND kind='handled_by' AND dst=ANY(%s) ORDER BY src"), (sid, fns)).fetchall()]
            out.update(function=fid, reaches=[{"function": n, "depth": d} for n, d in hops], reached_by=[{"function": n, "distance": d} for n, d in callers],
                       routes_that_reach_it=routes, tables=q.tables_of(P.store, conn, sid, [n for n, _ in hops]),
                       rule_ids=q.rule_ids_of(P.store, conn, sid, [n for n, _ in hops]))
        edges = conn.execute(P.store.sql(
            "SELECT src, dst, kind, file, line, confidence FROM {s}.edges WHERE snapshot_id=%s AND src=ANY(%s) AND dst=ANY(%s) "
            "AND kind IN ('calls','instantiates','references','depends_on') ORDER BY src, line"), (sid, fns, fns)).fetchall()
        out["links"] = [{"from": a, "to": b, "kind": c, "file": d, "line": e, "confidence": f} for a, b, c, d, e, f in edges]
        out["start"] = start
    out["note"] = "links come from static analysis (calls/references/dependencies); dynamic dispatch the analyzer cannot prove is not listed"
    return out


# ------------------------------------------------------------------------------------------------ 5
def get_optimized_context(P: Platform, prompt: str, budget: int = 4000, repo: str | None = None, ref: str | None = None) -> dict:
    """The token-budgeted context pack for a requirement (same engine as the automatic hook, but without the feature-request gate)."""
    entry = P.repo(repo)
    ref = ref or entry["ref"]
    budget = max(500, min(int(budget), 12000))
    try:
        r = retrieve(entry["path"], ref, prompt, budget, entry.get("collection"), store=P.store, state=P.state, embedder=P.embedder,
                     audit=P.audit, gate=False, cache=True)
    except (AuditUnavailable, GitPolicyError) as e:
        raise ToolError(str(e)) from e
    meta = {k: r[k] for k in ("ref", "commit", "stale", "tokens_estimate", "budget", "seeds", "omitted", "missing", "channels", "reason") if k in r}
    meta["repo"] = entry["path"]
    return {**meta, "inject": r["inject"], "pack_text": r["text"]}


# ------------------------------------------------------------------------------------------------ 6
def check_context_freshness(P: Platform, repo: str | None = None, ref: str | None = None) -> dict:
    """Is what the platform knows the same commit the branch points at now? Graph, vectors and every indexed ref."""
    entry = P.repo(repo)
    ref = ref or entry["ref"]
    P.log("check_context_freshness", entry["path"], ref, None, ref)
    git = GitRepo(entry["path"])
    try:
        head = git.resolve(ref)
    except GitPolicyError as e:
        raise ToolError(str(e)) from e
    coll = entry.get("collection") or indexer.default_collection(entry["path"])
    vrow = P.state.get(coll, entry["path"], ref)
    with P.store.connect() as conn:
        snaps = {s["ref"]: s for s in P.store.latest_snapshots(conn, entry["path"])}
    s = snaps.get(ref)
    problems = []
    if s is None:
        problems.append("graph: never indexed")
    elif s["commit"] != head:
        problems.append(f"graph: at {s['commit'][:10]}, branch is at {head[:10]}")
    if vrow is None:
        problems.append("vectors: never indexed")
    elif vrow[0] != head:
        problems.append(f"vectors: at {vrow[0][:10]}, branch is at {head[:10]}")
    others = []
    for name, sn in sorted(snaps.items()):
        try:
            cur = git.resolve(name)
        except GitPolicyError:
            cur = None
        others.append({"ref": name, "indexed_commit": sn["commit"][:10], "current_commit": cur[:10] if cur else None, "stale": cur != sn["commit"]})
    return {"repo": entry["path"], "ref": ref, "head": head, "graph_commit": s["commit"] if s else None,
            "vector_commit": vrow[0] if vrow else None, "vector_model": vrow[1] if vrow and len(vrow) > 1 else None,
            "verdict": "fresh" if not problems else "stale or missing", "problems": problems, "all_refs": others,
            "uncommitted_changes": "never indexed: only committed code is analysed",
            "fix": None if not problems else f"uv run python scripts/sync.py {entry['path']} --ref {ref}"}


# ------------------------------------------------------------------------------------------------ 7
def _rule_view(P: Platform, conn, sid: int, rid: str) -> dict:
    t = q.requirement_trace(P.store, conn, sid, rid)
    return {"id": t["requirement"], "text": t["text"], "code_status": t["status"], "annotated_in": t["annotations"],
            "validations": t["validations"], "tests_mentioning": t["tests"],
            "basis": "text is verbatim from the requirements file; annotations are author claims, validations are guards found in code"}


def get_business_rules(P: Platform, rule_ids: list[str] | None = None, query: str | None = None, route: str | None = None,
                       repo: str | None = None, ref: str | None = None, limit: int = 8) -> dict:
    """Rules verbatim with where the code enforces them: by ID, by words in the rule text, or those on a route's call chain."""
    if not (rule_ids or query or route):
        raise ToolError("give `rule_ids`, `query` or `route`")
    entry, ref, conn, snap, head = P.open("get_business_rules", repo, ref, f"{rule_ids}|{query}|{route}")
    with conn:
        sid = snap["snapshot_id"]
        wanted: list[str] = list(rule_ids or [])
        by: dict[str, str] = {r: "requested by ID" for r in wanted}
        if route:
            try:
                for r in q.route_trace(P.store, conn, sid, f"route:{route.removeprefix('route:')}")["rule_ids"]:
                    by.setdefault(r, f"on the call chain of {route}")
            except LookupError as e:
                raise ToolError(str(e)) from e
        if query:
            words = _kw(query)
            rows = conn.execute(P.store.sql("SELECT name, props->>'text' FROM {s}.nodes WHERE snapshot_id=%s AND kind='requirement'"), (sid,)).fetchall()
            scored = []
            for name, text in rows:
                low = (text or "").lower()
                n = sum(1 for w in words if w in low)
                if n:
                    scored.append((-n, name))
            for _, name in sorted(scored)[:limit]:
                by.setdefault(name, "words in the rule text")
        rules, missing = [], []
        for rid in list(by)[:limit * 2]:
            try:
                rules.append({**_rule_view(P, conn, sid, rid), "found_by": by[rid]})
            except LookupError:
                missing.append(rid)
    return {**P.base(entry, ref, snap, head), "rules": rules, **({"not_found": missing} if missing else {})}


# ------------------------------------------------------------------------------------------------ 8
def get_branch_status(P: Platform, route: str | None = None, requirement: str | None = None, repo: str | None = None,
                      default_branch: str | None = None) -> dict:
    """Per branch: contract found / backend found (stub or implemented) / committed / merged / contract verified / unknown."""
    if bool(route) == bool(requirement):
        raise ToolError("give exactly one of `route` or `requirement`")
    entry = P.repo(repo)
    P.log("get_branch_status", entry["path"], entry["ref"], None, route or requirement or "")
    default = default_branch or entry["ref"]
    try:
        if route:
            st = gstatus.route_status(P.store, entry["path"], route, default)
            return {"repo": entry["path"], "route": st["route"], "default_branch": default, "summary": st["summary"], "branches": st["branches"]}
        return {"repo": entry["path"], **gstatus.requirement_status(P.store, entry["path"], requirement)}
    except (GitPolicyError, LookupError) as e:
        raise ToolError(str(e)) from e


# ------------------------------------------------------------------------------------------------ registry
_REPO = {"repo": {"type": "string", "description": "registered repository path or folder name (optional when only one is registered)"},
         "ref": {"type": "string", "description": "branch name (default: the registered default branch)"}}


def _schema(props: dict, required: list[str] | None = None, repo_ref: bool = True) -> dict:
    return {"type": "object", "properties": {**props, **(_REPO if repo_ref else {})}, "required": required or [], "additionalProperties": False}


TOOLS = {
    "analyze_requirement": (analyze_requirement, "Understand a feature requirement: rule IDs, routes and identifiers it mentions (and whether they exist in the code), keywords, and semantic candidates. Read-only.",
                            _schema({"prompt": {"type": "string"}}, ["prompt"])),
    "find_relevant_schema": (find_relevant_schema, "Find database tables, models, request/response schemas and enums relevant to a description, with verbatim definitions and file:line evidence.",
                             _schema({"query": {"type": "string"}, "limit": {"type": "integer", "minimum": 1, "maximum": 20}}, ["query"])),
    "find_relevant_apis": (find_relevant_apis, "Find API endpoints by route ('POST /api/v1/x') or description: exact contract (auth, params, body, response) plus per-branch implementation status.",
                           _schema({"query": {"type": "string"}, "route": {"type": "string"}, "limit": {"type": "integer", "minimum": 1, "maximum": 10}})),
    "get_dependency_map": (get_dependency_map, "Dependency chain for a route or function: what it reaches (handler -> services -> repositories -> tables) and, for a function, which routes reach it; for a route also the Flutter screens/blocs/repositories that call it; a Dart id (dcls:/dfn:) is followed down to backend routes. Each link has file:line and confidence.",
                           _schema({"route": {"type": "string"}, "function": {"type": "string"}, "max_depth": {"type": "integer", "minimum": 1, "maximum": 10}})),
    "get_optimized_context": (get_optimized_context, "Token-budgeted, de-duplicated context pack for a requirement (contract, code, rules, schemas, dependency chain) with an explicit MISSING/UNVERIFIED section.",
                              _schema({"prompt": {"type": "string"}, "budget": {"type": "integer", "minimum": 500, "maximum": 12000}}, ["prompt"])),
    "check_context_freshness": (check_context_freshness, "Is the platform's index the same commit the branch points at now? Reports graph, vectors, every indexed ref, and the fix command.",
                                _schema({})),
    "get_business_rules": (get_business_rules, "Business rules verbatim from the requirements, with the validations and annotations that enforce them. Look up by rule IDs, by words, or by route.",
                           _schema({"rule_ids": {"type": "array", "items": {"type": "string"}}, "query": {"type": "string"}, "route": {"type": "string"},
                                    "limit": {"type": "integer", "minimum": 1, "maximum": 20}})),
    "get_branch_status": (get_branch_status, "Per-branch status of a route or requirement: contract found, backend found (stub/implemented), committed, merged, contract verified, or unknown (with reasons).",
                          {"type": "object", "additionalProperties": False, "required": [],
                           "properties": {"route": {"type": "string"}, "requirement": {"type": "string"},
                                          "default_branch": {"type": "string"}, "repo": _REPO["repo"]}}),
}


def call(P: Platform, name: str, args: dict) -> dict:
    if name not in TOOLS:
        raise ToolError(f"unknown tool {name}")
    fn, _, schema = TOOLS[name]
    extra = set(args) - set(schema["properties"])
    if extra:
        raise ToolError(f"unknown arguments: {sorted(extra)}")
    missing = [k for k in schema["required"] if k not in args]
    if missing:
        raise ToolError(f"missing arguments: {missing}")
    try:
        return fn(P, **args)
    except (LookupError, GitPolicyError) as e:
        raise ToolError(str(e)) from e
