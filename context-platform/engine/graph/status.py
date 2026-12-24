"""API / requirement status per indexed branch: contract found, backend found, committed, merged, verified, or unknown.

A label is only given when it can be proven from the graph and git; otherwise the answer is
"implementation status unknown" with the reasons. Branch snapshots are never mixed: each row is one commit.
"""
from __future__ import annotations

import hashlib
import json
import os
from collections import Counter

from psycopg.types.json import Jsonb

from ..analyzers.pybackend import compare
from ..gitread import GitPolicyError, GitRepo
from . import queries as q
from .store import GraphStore

STUB_DEPTH = 1     # a stub marker in the handler or the function it calls directly means "stub"


def _route_id(route: str) -> str:
    return route if route.startswith("route:") else f"route:{route}"


def _fingerprint(store, conn, sid: int, route_id: str) -> str | None:
    """Digest of everything the route's implementation consists of (route contract, every function reached,
    tables touched). Equal digests on two branches mean identical implementations."""
    try:
        t = q.route_trace(store, conn, sid, route_id)
    except LookupError:
        return None
    ids = [route_id] + [n for n, _ in t["functions"]] + [f"table:{x['table']}" for x in t["tables"]]
    rows = conn.execute(store.sql("SELECT node_id, sig FROM {s}.nodes WHERE snapshot_id=%s AND node_id=ANY(%s) ORDER BY node_id"), (sid, ids)).fetchall()
    return hashlib.sha256(json.dumps(rows).encode()).hexdigest()[:16]


def _stub_markers(store, conn, sid: int, functions: list[tuple[str, int]]) -> list[dict]:
    depth = dict(functions)
    rows = conn.execute(store.sql(
        "SELECT hv.src, v.file, v.line, v.props->>'exception', v.props->>'status', v.props->>'code' FROM {s}.edges hv "
        "JOIN {s}.nodes v ON v.snapshot_id = hv.snapshot_id AND v.node_id = hv.dst WHERE hv.snapshot_id = %s "
        "AND hv.kind = 'has_validation' AND hv.src = ANY(%s) AND (v.props->>'status' = '501' OR v.props->>'exception' LIKE '%%NotImplementedError')"),
        (sid, list(depth))).fetchall()
    return [{"function": f, "depth": depth[f], "file": fl, "line": ln, "exception": ex, "status": st, "code": cd} for f, fl, ln, ex, st, cd in rows]


def route_status(store: GraphStore, repo_path: str, route: str, default_branch: str = "main", git: GitRepo | None = None) -> dict:
    rid = _route_id(route)
    git = git or GitRepo(repo_path)
    try:
        default_tip = git.resolve(default_branch)
    except GitPolicyError:
        default_tip = None
    out = {"route": rid, "repo": os.path.abspath(repo_path), "default_branch": default_branch, "branches": [], "summary": None}
    with store.connect() as conn:
        snaps = store.latest_snapshots(conn, repo_path)
        by_ref = {s["ref"]: s for s in snaps}
        dsnap = by_ref.get(default_branch)
        default_fresh = bool(dsnap and default_tip and dsnap["commit"] == default_tip)
        default_fp = _fingerprint(store, conn, dsnap["snapshot_id"], rid) if default_fresh else None
        for s in sorted(snaps, key=lambda x: x["ref"]):
            sid, ref, commit = s["snapshot_id"], s["ref"], s["commit"]
            try:
                head = git.resolve(ref)
            except GitPolicyError:
                head = None
            stale = head != commit
            row = {"ref": ref, "commit": commit[:10], "stale": stale,
                   "stale_reason": None if not stale else ("branch no longer exists" if head is None else f"branch moved to {head[:10]} since it was indexed")}
            node = conn.execute(store.sql("SELECT confidence, file, line, props FROM {s}.nodes WHERE snapshot_id=%s AND node_id=%s AND kind='route'"),
                                (sid, rid)).fetchone()
            row["contract_found"] = node is not None
            unknown: list[str] = []
            if stale:
                unknown.append(row["stale_reason"])
            if node is None:
                row.update(backend="not_present", labels=["not present on this branch"] + (["implementation status unknown"] if stale else []),
                           unknown_reasons=unknown)
                out["branches"].append(row)
                continue
            conf, file, line, props = node
            row["evidence"] = {"file": file, "line": line, "confidence": conf}
            trace = q.route_trace(store, conn, sid, rid)
            markers = _stub_markers(store, conn, sid, trace["functions"])
            near = [m for m in markers if m["depth"] <= STUB_DEPTH]
            row["backend"] = "stub" if near else "implemented"
            row["backend_basis"] = ("stub marker (NotImplementedError or HTTP 501) at depth <= 1 of the handler" if near else
                                    "handler chain found with no stub marker nearby; correctness is not verified here")
            row["stub_markers"] = markers
            row["chain"] = {"functions": len(trace["functions"]), "tables": [t["table"] for t in trace["tables"]],
                            "rule_ids": trace["rule_ids"], "validations": trace["validation_count"]}
            if conf == "low":
                unknown.append("route path or prefix is not a literal (shown as «?»)")
            if not props.get("mounted", True):
                unknown.append("router is not mounted in any app found")
            # merged?
            fp = _fingerprint(store, conn, sid, rid)
            if ref == default_branch:
                merged = {"status": "merged" if not stale else "unknown", "basis": "this is the default branch", "confidence": "high"}
            elif default_tip is None:
                merged = {"status": "unknown", "basis": f"default branch '{default_branch}' not found", "confidence": "low"}
            else:
                contained = git.is_ancestor(commit, default_tip)
                if default_fresh and default_fp is not None and default_fp == fp:
                    merged = {"status": "merged", "basis": f"identical implementation present on {default_branch}", "confidence": "high"}
                elif contained:
                    merged = {"status": "merged", "confidence": "high" if default_fresh else "medium",
                              "basis": f"this commit is contained in {default_branch}" + ("" if default_fresh else
                                       f" ({default_branch} snapshot is missing or stale, so later changes there are not checked)")}
                elif default_fresh and default_fp is not None:
                    merged = {"status": "not_merged", "confidence": "high",
                              "basis": f"{default_branch} has this API but with a different implementation: this branch's changes are not merged"}
                elif default_fresh:
                    merged = {"status": "not_merged", "confidence": "high", "basis": f"not contained in {default_branch} and the API is absent there"}
                else:
                    merged = {"status": "unknown", "confidence": "low",
                              "basis": f"not contained in {default_branch}, and {default_branch} is not indexed at its current head"}
            row["merged"] = merged
            v = conn.execute(store.sql("SELECT ok, verified_routes, failed_routes, source_kind, created_at FROM {s}.verifications "
                                       "WHERE snapshot_id=%s ORDER BY verification_id DESC LIMIT 1"), (sid,)).fetchone()
            if v and rid in v[1]:
                row["verified"] = {"status": "verified", "source": v[3], "at": str(v[4])}
            elif v and rid in v[2]:
                row["verified"] = {"status": "mismatch", "source": v[3], "at": str(v[4])}
            else:
                row["verified"] = {"status": "not_verified", "source": v[3] if v else None}
            labels = ["contract found", "backend found (stub)" if near else "backend found", "backend committed"]
            if merged["status"] == "merged":
                labels.append("backend merged")
            if row["verified"]["status"] == "verified":
                labels.append("contract verified")
            if unknown or merged["status"] == "unknown":
                labels.append("implementation status unknown")
                unknown += [merged["basis"]] if merged["status"] == "unknown" else []
            row["labels"], row["unknown_reasons"] = labels, unknown
            out["branches"].append(row)
    present = [b for b in out["branches"] if b["contract_found"]]
    dflt = next((b for b in present if b["ref"] == default_branch), None)
    if dflt and "backend merged" in dflt["labels"]:
        out["summary"] = f"on {default_branch}: " + ", ".join(dflt["labels"])
    elif present:
        out["summary"] = "not on " + default_branch + "; found on " + ", ".join(b["ref"] for b in present)
    else:
        out["summary"] = "not found on any indexed branch: implementation status unknown"
    return out


def requirement_status(store: GraphStore, repo_path: str, requirement: str) -> dict:
    git = GitRepo(repo_path)
    rows = []
    with store.connect() as conn:
        for s in sorted(store.latest_snapshots(conn, repo_path), key=lambda x: x["ref"]):
            try:
                t = q.requirement_trace(store, conn, s["snapshot_id"], requirement)
            except LookupError:
                rows.append({"ref": s["ref"], "status": "requirement not in this snapshot"})
                continue
            try:
                stale = git.resolve(s["ref"]) != s["commit"]
            except GitPolicyError:
                stale = True
            rows.append({"ref": s["ref"], "commit": s["commit"][:10], "stale": stale, "status": t["status"], "ref_kinds": t["ref_kinds"],
                         "validations": len(t["validations"]), "tests_mentioning": len(t["tests"]),
                         "basis": "author annotations in code/tests, not proof of correct implementation"})
    return {"requirement": requirement.removeprefix("req:"), "branches": rows}


def verify_snapshot(store: GraphStore, repo_path: str, ref: str, openapi: dict, source_kind: str = "openapi") -> dict:
    """Cross-check a snapshot's stored contract against an externally produced OpenAPI document and record the result."""
    raw = json.dumps(openapi, sort_keys=True).encode()
    with store.connect() as conn:
        snap = store.snapshot_for_ref(conn, repo_path, ref)
        sid = snap["snapshot_id"]
        routes = [dict(r[1], id=r[0]) for r in conn.execute(store.sql("SELECT node_id, props FROM {s}.nodes WHERE snapshot_id=%s AND kind='route'"), (sid,))]
        schemas = [{"name": n, "fields": p["fields"], "bases": p["bases"]} for n, p in conn.execute(
            store.sql("SELECT name, props FROM {s}.nodes WHERE snapshot_id=%s AND kind='schema'"), (sid,))]
        enums = [{"name": n, "members": p["members"]} for n, p in conn.execute(
            store.sql("SELECT name, props FROM {s}.nodes WHERE snapshot_id=%s AND kind='enum'"), (sid,))]
        rep = compare.compare_openapi(routes, schemas, enums, openapi)
        in_oa = {f"{m} {p}" for m in compare._METHODS for p in openapi.get("paths", {}) if m in openapi["paths"][p]}
        bad_keys = {m["route"] for m in rep["mismatches"] if not m["route"].startswith(("schema ", "enum "))}
        bad_schemas = {m["route"].split(" ", 1)[1] for m in rep["mismatches"] if m["route"].startswith(("schema ", "enum "))}
        verified, failed = [], []
        for r in routes:
            key = f"{r['method']} {r['path']}"
            if key.upper().split(" ", 1)[0] + " " + key.split(" ", 1)[1] not in {k.upper().split(" ", 1)[0] + " " + k.split(" ", 1)[1] for k in in_oa}:
                continue
            body_schemas = {(b.get("schema") or "").split(".")[-1] for b in (r.get("request_body") or [])}
            uses_bad = bool(bad_schemas & body_schemas) or any(s in (r.get("response_model") or "") for s in bad_schemas)
            (failed if key in bad_keys or uses_bad else verified).append(r["id"])
        conn.execute(store.sql("INSERT INTO {s}.verifications (snapshot_id, source_kind, source_sha256, ok, routes_compared, verified_routes, "
                               "failed_routes, details) VALUES (%s,%s,%s,%s,%s,%s,%s,%s)"),
                     (sid, source_kind, hashlib.sha256(raw).hexdigest(), rep["ok"], rep["routes_compared"], Jsonb(sorted(verified)),
                      Jsonb(sorted(failed)), Jsonb({k: rep[k] for k in ("missing_in_static", "extra_in_static", "mismatches")})))
    return {"ok": rep["ok"], "compared": rep["routes_compared"], "verified": len(verified), "failed": len(failed), "report": rep}
