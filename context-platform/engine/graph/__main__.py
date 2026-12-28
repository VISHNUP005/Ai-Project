"""Graph CLI:  uv run python -m engine.graph <command> ...

  load      <repo> --ref R            analyze a ref and store it as a snapshot (no-op if that commit is already stored)
  snapshots <repo>                    list stored snapshots per ref and whether each is up to date
  trace     <repo> --ref R --route "POST /x"       handler -> functions -> tables -> rule IDs (from the graph)
  callers   <repo> --ref R --fn fn:app.x.y         everything that reaches a function
  table     <repo> --ref R --name leave_requests   routes whose chain reaches a table
  req       <repo> --ref R --id LEAVE-04           annotations, validations and tests for a requirement
  find      <repo> --ref R --text apply            search nodes by name
  diff      <repo> A B                              what changed between two refs
  status    <repo> --route "POST /x" | --req ID [--default-branch main]   contract/backend/committed/merged/verified labels
  verify    <repo> --ref R --openapi file.json      cross-check the stored contract against an OpenAPI export
  mobile    <repo> --ref R --route "POST /x"        Flutter screens/blocs/repositories that call a route
  mobile    <repo> --ref R --fn dcls:<file>::Class  what a Dart class/method reaches, down to backend routes
"""
from __future__ import annotations

import argparse
import json
import os
import sys

from ..audit import AuditLog, AuditUnavailable
from ..gitread import GitPolicyError
from . import queries as q
from . import status as st
from .loader import load_ref
from .store import GraphStore


def _show_trace(t: dict) -> None:
    print(f"{t['route']}\n  handler {t['handler']}   ({len(t['functions'])} functions reached, {t['validation_count']} validations)")
    for n, d in t["functions"]:
        print(f"    {'  ' * d}{n}")
    print("  tables:", ", ".join(f"{x['table']} ({'/'.join(x['access'])})" for x in t["tables"]) or "-")
    print("  rule IDs on the chain:", ", ".join(t["rule_ids"]) or "-")


def _show_status(s: dict) -> None:
    print(f"\n{s['route']}\n  {s['summary']}")
    for b in s["branches"]:
        print(f"\n  [{b['ref']} @ {b['commit']}]{'  (STALE: ' + b['stale_reason'] + ')' if b['stale'] else ''}")
        print("    " + " | ".join(b["labels"]))
        if b.get("backend") in ("stub", "implemented"):
            print(f"    backend: {b['backend']} - {b['backend_basis']}")
            for m in b["stub_markers"][:3]:
                print(f"      stub marker: {m['function']} ({m['file']}:{m['line']}) {m['exception'] or ''} {m['status'] or ''} {m['code'] or ''}".rstrip())
            print(f"    merged: {b['merged']['status']} - {b['merged']['basis']}")
            print(f"    verified: {b['verified']['status']}")
            print(f"    evidence: {b['evidence']['file']}:{b['evidence']['line']}  chain: {b['chain']['functions']} functions, "
                  f"tables {b['chain']['tables']}")
        for r in b["unknown_reasons"]:
            print(f"    unknown because: {r}")


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(prog="engine.graph", description="Graph store and queries (read-only toward repositories)")
    ap.add_argument("command", choices=["load", "snapshots", "trace", "callers", "table", "req", "find", "diff", "status", "verify", "mobile"])
    ap.add_argument("repo")
    ap.add_argument("refs", nargs="*")
    ap.add_argument("--ref", default="HEAD")
    for a in ("--route", "--fn", "--name", "--id", "--text", "--req", "--openapi", "--default-branch", "--kind"):
        ap.add_argument(a)
    ap.add_argument("--no-audit", action="store_true")
    ap.add_argument("--json", action="store_true")
    args = ap.parse_args(argv)
    default_branch = args.default_branch or "main"
    store = GraphStore(schema=os.environ.get("CTX_GRAPH_SCHEMA", "graph"))
    audit = None
    try:
        store.init_schema()
        if args.command == "load" and not args.no_audit:
            audit = AuditLog()
            audit.init_schema()
    except AuditUnavailable as e:
        print(f"error: {e}\nstart the database: docker compose up -d", file=sys.stderr)
        return 2
    try:
        if args.command == "load":
            r = load_ref(store, args.repo, args.ref, audit)
            print(f"{'stored new snapshot' if r['created'] else 'already stored (no change)'}: snapshot {r['snapshot_id']}  "
                  f"{args.ref} @ {r['commit'][:10]}  {r['nodes']} nodes, {r['edges']} edges  dangling dropped: {r['dangling_edges_dropped'] or 0}")
            return 0
        if args.command == "snapshots":
            with store.connect() as c:
                for s in store.latest_snapshots(c, args.repo):
                    f = store.freshness(args.repo, s["ref"])
                    print(f"  {s['ref']:30} snapshot {s['snapshot_id']:<4} @ {s['commit'][:10]}  {'STALE (' + f['reason'] + ')' if f['stale'] else 'up to date'}")
            return 0
        if args.command == "status":
            if args.route:
                s = st.route_status(store, args.repo, args.route, default_branch)
                print(json.dumps(s, indent=1, default=str)) if args.json else _show_status(s)
            elif args.req:
                s = st.requirement_status(store, args.repo, args.req)
                print(json.dumps(s, indent=1, default=str)) if args.json else [print(f"  {b['ref']:30} {b['status']}  {b.get('ref_kinds', '')}  tests: {b.get('tests_mentioning', '-')}") for b in s["branches"]]
            else:
                print("status needs --route or --req", file=sys.stderr)
                return 2
            return 0
        if args.command == "verify":
            r = st.verify_snapshot(store, args.repo, args.ref, json.load(open(args.openapi)))
            print(f"{'OK' if r['ok'] else 'DIFFERENCES'}: {r['compared']} routes compared, {r['verified']} verified, {r['failed']} failed")
            return 0 if r["ok"] else 1
        with store.connect() as c:
            if args.command == "diff":
                a_ref, b_ref = (args.refs + [None, None])[:2]
                if not (a_ref and b_ref):
                    print("diff needs two refs: diff <repo> A B", file=sys.stderr)
                    return 2
                d = q.diff(store, c, store.snapshot_for_ref(c, args.repo, a_ref)["snapshot_id"], store.snapshot_for_ref(c, args.repo, b_ref)["snapshot_id"])
                print(json.dumps(d, indent=1)) if args.json else (print(f"{a_ref} -> {b_ref}: {d['summary']}"), [print(f"  {w} {k}: {v}") for w in ("added", "removed") for k, v in d[w].items()],
                                                                   [print(f"  changed {k}: {[e['id'] for e in v]}") for k, v in d["changed"].items()])
                return 0
            sid = store.snapshot_for_ref(c, args.repo, args.ref)["snapshot_id"]
            if args.command == "trace":
                _show_trace(q.route_trace(store, c, sid, args.route if args.route.startswith("route:") else f"route:{args.route}"))
            elif args.command == "callers":
                for n, d in q.callers(store, c, sid, args.fn):
                    print(f"  {'  ' * d}{n}")
            elif args.command == "table":
                for r in q.routes_reaching_table(store, c, sid, args.name):
                    print(f"  {r['name']}  (depth {r['depth']})")
            elif args.command == "req":
                t = q.requirement_trace(store, c, sid, args.id)
                print(json.dumps(t, indent=1, default=str))
            elif args.command == "mobile":
                if args.route:
                    res = q.mobile_callers(store, c, sid, args.route)
                    if args.json:
                        print(json.dumps(res, indent=1, default=str))
                    for e in res:
                        print(f"  {e['http_method']} {e['path_template']} <- {e['entry_name']} ({e['file']}:{e['line']}) [{e['confidence']}]")
                        for u in e["upstream"]:
                            print(f"      {'  ' * (u['depth'] - 1)}<- {u['name']} ({u['file']}:{u['line']}) [{u['confidence']}]")
                        for s_ in e["screens"]:
                            print(f"      screen {s_['name']}: {s_['how']} [{s_['precision']}]")
                    if not res:
                        print("  no mobile client call to this route was found in the analysed Dart code")
                elif args.fn:
                    res = q.mobile_chain(store, c, sid, args.fn)
                    print(json.dumps(res, indent=1, default=str)) if args.json else [print(f"  {l['precision']:11} {l['from'].split('::')[-1]} -{l['kind']}-> {l['to'].split('::')[-1]}  [{l['file']}:{l['line']}, {l['confidence']}]") for l in res["links"] if l["kind"] != "dart_contains"]
                else:
                    print("mobile needs --route or --fn", file=sys.stderr)
                    return 2
            elif args.command == "find":
                for n in q.find_nodes(store, c, sid, args.text, args.kind):
                    print(f"  {n['kind']:12} {n['id']}  ({n['file']}:{n['line']})")
        return 0
    except (LookupError, GitPolicyError, AuditUnavailable) as e:
        print(f"error: {e}", file=sys.stderr)
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
