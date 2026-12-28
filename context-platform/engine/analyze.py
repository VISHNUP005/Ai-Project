"""Analyze the Python backend of a repository ref and emit verified facts.

    uv run python -m engine.analyze ../hrms --ref main                 # summary
    uv run python -m engine.analyze ../hrms --ref main --out facts.json
    uv run python -m engine.analyze ../hrms --ref main --route "POST /api/v1/leave/requests"
    uv run python -m engine.analyze ../hrms --ref main --openapi openapi.json   # cross-check

Reads files only through the Phase 2 safety layer (scan_repo): excluded/blocked files are never
analysed, redacted files are analysed in redacted form. Repository code is parsed, never executed.
"""
from __future__ import annotations

import argparse
import ast
import hashlib
import json
import sys
from collections import Counter, defaultdict

from .analyzers.pybackend import calls, compare, facts, rules, routes, structure
from .analyzers.pybackend.project import Project, classify_role, iter_functions
from .audit import AuditLog, AuditUnavailable
from .gitread import GitPolicyError
from .scan import scan_repo


def _symbols(project: Project, kind_by_class: dict) -> tuple[list[dict], dict]:
    out, layers = [], {}
    for mod in project.modules.values():
        for qual, fn, cls, parent in iter_functions(mod):
            a = fn.args
            sig = ast.unparse(a)
            fid = facts.fn_id(mod.name, qual)
            layers[fid] = mod.layer
            out.append({"id": fid, "kind": "method" if cls else "function", "name": fn.name, "qualname": qual,
                        "class": cls, "module": mod.name, "layer": mod.layer, "is_async": isinstance(fn, ast.AsyncFunctionDef),
                        "body_sha": hashlib.sha256(ast.dump(fn).encode()).hexdigest()[:16],
                        "signature": f"({sig})" + (f" -> {ast.unparse(fn.returns)}" if fn.returns else ""),
                        "decorators": [ast.unparse(d) for d in fn.decorator_list],
                        "doc": (ast.get_docstring(fn) or "").split("\n")[0] or None,
                        "evidence": facts.evidence(mod.path, fn), "confidence": "high" if mod.layer == "other" else "medium",
                        "layer_basis": "file name convention" if mod.layer != "other" else None})
        for name, node in mod.defs.items():
            if isinstance(node, ast.ClassDef):
                cid = facts.cls_id(mod.name, name)
                out.append({"id": cid, "kind": "class", "name": name, "qualname": name, "module": mod.name, "layer": mod.layer,
                            "role": kind_by_class.get(cid, "class"),
                            "body_sha": hashlib.sha256(ast.dump(node).encode()).hexdigest()[:16], "bases": [ast.unparse(b) for b in node.bases],
                            "doc": (ast.get_docstring(node) or "").split("\n")[0] or None,
                            "evidence": facts.evidence(mod.path, node), "confidence": "high"})
    return sorted(out, key=lambda s: s["id"]), layers


def dart_app_files(texts: dict[str, str]) -> dict[str, str]:
    """Dart sources that belong to the app: under lib/, not generated. Tests and tooling folders are not analysed here."""
    return {p: t for p, t in texts.items() if p.endswith(".dart") and "/lib/" in "/" + p and not p.endswith((".g.dart", ".freezed.dart", ".gr.dart"))}


def analyze_files(texts: dict[str, str], meta: dict, skipped: dict, dart_runner=None) -> dict:
    app_files = {p: t for p, t in texts.items() if p.endswith(".py") and classify_role(p) == "app"}
    test_files = {p: t for p, t in texts.items() if p.endswith(".py") and classify_role(p) == "test"}
    project = Project.build(app_files)

    enums = structure.extract_enums(project)
    schemas = structure.extract_schemas(project)
    tables = structure.extract_tables(project)
    schema_ids = {s["id"] for s in schemas}
    enum_ids = {e["id"] for e in enums}
    table_by_class = {t["class"]: t["table"] for t in tables}
    route_list, unresolved = routes.extract_routes(project, schema_ids)

    requirements = rules.extract_requirements(texts)
    req_ids = {r["id"] for r in requirements}
    rule_out = rules.extract_rules(project, req_ids)
    test_refs = rules.extract_test_refs(test_files, req_ids)

    kind_by_class = {**{e["id"]: "enum" for e in enums}, **{s["id"]: "schema" for s in schemas},
                     **{t["class"]: "model" for t in tables}}
    symbols, layers = _symbols(project, kind_by_class)
    edges, call_stats = calls.extract_edges(project, table_by_class, enum_ids, schema_ids)

    rules_by_fn: dict[str, set] = defaultdict(set)
    for r in rule_out["rules"]:
        if r["function"]:
            rules_by_fn[r["function"]].add(r["rule_id"])
    vals_by_fn: Counter = Counter(v["function"] for v in rule_out["validations"])
    for v in rule_out["validations"]:
        rules_by_fn[v["function"]].update(v["rule_ids"])
    chains = calls.build_chains(route_list, edges, layers, table_by_class, rules_by_fn, vals_by_fn)

    # requirement coverage: what the code and tests CLAIM (author annotations), by the kind of place annotated
    def ref_kind(r: dict) -> str:
        if r["kind"].endswith("docstring"):
            return "doc_range" if r["confidence"] == "low" else "doc"
        effects = r["anchor"].get("effects") or []
        if effects and all((e.get("exception") or "").endswith("NotImplementedError") for e in effects):
            return "stub"
        layer = project.by_path[r["file"]].layer if r["file"] in project.by_path else "other"
        if layer in ("model", "schema"):
            return "declaration"
        return "constant" if r["function"] is None else "behavior"

    code_refs: dict[str, list] = defaultdict(list)
    for r in rule_out["rules"]:
        r["ref_kind"] = ref_kind(r)
        code_refs[r["rule_id"]].append(r)
    test_by_id: dict[str, list] = defaultdict(list)
    for t in test_refs:
        test_by_id[t["rule_id"]].append(t)

    coverage = []
    for req in sorted(requirements, key=lambda r: r["id"]):
        refs = code_refs.get(req["id"], [])
        kinds = Counter(r["ref_kind"] for r in refs)
        coverage.append({
            "requirement": req["id"], "code_status": rules.coverage_status(kinds), "ref_kinds": dict(kinds),
            "files": sorted({r["file"] for r in refs if r["ref_kind"] not in ("doc_range",)}),
            "tests_mentioning": len(test_by_id.get(req["id"], [])),
            "test_files": sorted({t["file"] for t in test_by_id.get(req["id"], [])}),
            "basis": "author annotations (comments/docstrings/test names); not proof of correct implementation"})
    unknown = sorted(set(code_refs) - req_ids)

    dart = None
    dart_files = dart_app_files(texts)
    if dart_files:
        from .analyzers.dart import mobile, runner
        try:
            dart = mobile.analyze_dart(dart_files, route_list, (dart_runner or runner.run_extractor)(dart_files))
        except runner.DartUnavailable as e:
            dart = {"unavailable": str(e), "files": sorted(dart_files), "symbols": [], "edges": [], "endpoint_calls": [],
                    "unresolved": [{"kind": "dart_not_analyzed", "reason": str(e)}], "stats": {}}

    kinds = Counter(e["kind"] for e in edges)
    result = {
        "schema_version": facts.SCHEMA_VERSION, "analyzer_version": facts.ANALYZER_VERSION, "meta": meta,
        "files": {"analyzed": sorted(app_files), "tests_scanned_for_rule_refs": sorted(test_files),
                  "skipped": skipped, "parse_errors": project.parse_errors},
        "symbols": symbols, "routes": route_list, "schemas": schemas, "enums": enums, "tables": tables,
        "validations": rule_out["validations"], "rules": rule_out["rules"], "constants": rule_out["constants"],
        "requirements": requirements, "requirement_coverage": coverage, "unknown_rule_ids_in_code": unknown,
        "test_rule_refs": test_refs, "edges": edges, "chains": chains,
        "unresolved": {"items": unresolved, "call_stats_per_function": call_stats},
    }
    if dart is not None:
        result["dart"] = dart
    result["stats"] = {
        "modules": len(project.modules), "functions": sum(1 for s in symbols if s["kind"] != "class"),
        "classes": sum(1 for s in symbols if s["kind"] == "class"), "routes": len(route_list),
        "routes_public": sum(1 for r in route_list if not r["auth"]["authenticated"]),
        "routes_unmounted": sum(1 for r in route_list if not r["mounted"]),
        "schemas": len(schemas), "enums": len(enums), "tables": len(tables),
        "validations": len(rule_out["validations"]),
        "validations_without_rule_id": sum(1 for v in rule_out["validations"] if not v["rule_ids"]),
        "rule_mentions": len(rule_out["rules"]), "constants": len(rule_out["constants"]),
        "requirements": len(requirements),
        "requirement_status_counts": dict(Counter(c["code_status"] for c in coverage)),
        "requirements_by_status": {st: [c["requirement"] for c in coverage if c["code_status"] == st]
                                   for st in sorted({c["code_status"] for c in coverage}) if st != "annotated_logic"},
        "requirements_without_tests": [c["requirement"] for c in coverage if not c["tests_mentioning"]],
        "edges": dict(kinds), "unresolved_items": len(unresolved),
    }
    if dart is not None:
        result["stats"]["dart"] = dart["stats"]
    return result


def analyze_repo(repo_path: str, ref: str, audit: AuditLog | None = None, *, with_texts: bool = False):
    scan = scan_repo(repo_path, ref, audit, keep_text=True)
    texts = {d.path: d.text for d in scan.decisions if d.status in ("allowed", "redacted") and d.text is not None}
    skipped: dict = defaultdict(list)
    for d in scan.decisions:
        if d.path.endswith(".py") and d.status in ("excluded", "blocked"):
            skipped[f"{d.status}:{d.category}"].append(d.path)
        elif d.path.endswith(".py") and classify_role(d.path) != "app":
            skipped[f"role:{classify_role(d.path)}"].append(d.path)
    meta = {"repo": scan.repo, "ref": ref, "commit": scan.commit, "scan_run_id": scan.run_id,
            "safety_rules_version": scan.rules_version, "scan_counts": scan.counts}
    result = analyze_files(texts, meta, {k: sorted(v) for k, v in sorted(skipped.items())})
    return (result, texts) if with_texts else result      # texts are the released (redacted) contents


# ---------------------------------------------------------------- CLI
def _summary(f: dict) -> None:
    s, m = f["stats"], f["meta"]
    print(f"\n{m['repo']}  ref={m['ref']}  commit={m['commit'][:10]}  analyzer={f['analyzer_version']}")
    print(f"  modules {s['modules']}  functions {s['functions']}  classes {s['classes']}  | routes {s['routes']} "
          f"(public {s['routes_public']}, unmounted {s['routes_unmounted']})  schemas {s['schemas']}  enums {s['enums']}  tables {s['tables']}")
    print(f"  validations {s['validations']} ({s['validations_without_rule_id']} without a rule ID)   rule mentions {s['rule_mentions']}   constants {s['constants']}")
    print(f"  requirements {s['requirements']}: {s['requirement_status_counts']}")
    for st, ids in s["requirements_by_status"].items():
        print(f"     {st}: {ids}")
    print(f"     without any test mentioning them: {s['requirements_without_tests']}")
    print(f"  edges {s['edges']}   unresolved items {s['unresolved_items']}   parse errors {len(f['files']['parse_errors'])}")
    if f["unknown_rule_ids_in_code"]:
        print(f"  rule IDs in code but not in requirements: {f['unknown_rule_ids_in_code']}")
    print("\n  METHOD PATH                                          AUTH     HANDLER (file:line)")
    for r in f["routes"]:
        who = "public" if not r["auth"]["authenticated"] else (r["auth"]["required_role"] or "any user") + "+" if r["auth"]["required_role"] else "any user"
        print(f"  {r['method']:6} {r['path']:48} {who:9}{r['handler_name']} ({r['evidence']['file'].split('/', 1)[-1]}:{r['evidence']['line']})")


def _explain(f: dict, key: str) -> int:
    rid = key if key.startswith("route:") else f"route:{key}"
    r = next((x for x in f["routes"] if x["id"] == rid), None)
    if r is None:
        print(f"no such route: {key}", file=sys.stderr)
        return 1
    c = f["chains"][r["id"]]
    print(f"\n{r['method']} {r['path']}   [{r['confidence']} confidence]   handler {r['handler']}  ({r['evidence']['file']}:{r['evidence']['line']})")
    print(f"  auth: authenticated={r['auth']['authenticated']}  minimum role={r['auth']['required_role'] or 'none stated'}   status {r['status_code_effective']}")
    print("  params:", ", ".join(f"{p['public_name']}[{p['in']}{'*' if p['required'] else ''}]:{p['type']}" for p in r["parameters"]) or "-")
    for b in r["request_body"] or []:
        print(f"  body: {b['schema']}  required={b['required']}")
    print(f"  response_model: {r['response_model']}")
    print("  call chain (tree by who called/depends on whom):")
    kids: dict = defaultdict(list)
    for h in c["hops"][1:]:
        kids[h["via"]["from"]].append(h)

    def show(fn, depth):
        for h in kids.get(fn, []):
            v = h["via"]
            print(f"    {'  ' * depth}{h['function']} [{h['layer']}]  <- {v['kind']} {v['file']}:{v['line']}")
            show(h["function"], depth + 1)
    print(f"    {c['handler']} [{c['hops'][0]['layer']}]")
    show(c["handler"], 1)
    print("  tables:", ", ".join(f"{t['table']} ({'/'.join(t['access'])})" for t in c["tables"]) or "-")
    print(f"  rule IDs annotated along the chain: {', '.join(c['rule_ids']) or '-'}   validations: {c['validation_count']}")
    return 0


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(prog="engine.analyze", description="Static backend analysis (read-only, no code execution)")
    ap.add_argument("repo")
    ap.add_argument("--ref", default="HEAD")
    ap.add_argument("--out", help="write all facts as JSON to this file")
    ap.add_argument("--route", help='explain one route, e.g. "POST /api/v1/leave/requests"')
    ap.add_argument("--openapi", help="cross-check against an exported openapi.json")
    ap.add_argument("--no-audit", action="store_true")
    args = ap.parse_args(argv)
    audit = None
    if args.no_audit:
        print("WARNING: audit log disabled for this run", file=sys.stderr)
    else:
        try:
            audit = AuditLog()
            audit.init_schema()
        except AuditUnavailable as e:
            print(f"refusing to read the repository without an audit log: {e}", file=sys.stderr)
            return 2
    try:
        f = analyze_repo(args.repo, args.ref, audit)
    except (GitPolicyError, AuditUnavailable) as e:
        print(f"error: {e}", file=sys.stderr)
        return 2
    if args.out:
        with open(args.out, "w") as fh:
            json.dump(f, fh, indent=1, default=str)
        print(f"wrote {args.out}")
    if args.route:
        return _explain(f, args.route)
    _summary(f)
    if args.openapi:
        rep = compare.compare_openapi(f["routes"], f["schemas"], f["enums"], json.load(open(args.openapi)))
        print(f"\nOpenAPI cross-check: {'OK' if rep['ok'] else 'DIFFERENCES'}  ({rep['routes_compared']} routes compared)")
        for k in ("missing_in_static", "extra_in_static"):
            if rep[k]:
                print(f"  {k}: {rep[k]}")
        for mm in rep["mismatches"][:30]:
            print("  mismatch:", mm)
        return 0 if rep["ok"] else 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
