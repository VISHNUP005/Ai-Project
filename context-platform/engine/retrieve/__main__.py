"""Context pack CLI:  uv run python -m engine.retrieve <repo> --ref main "Add a half-day option to leave application" [--budget 4000]"""
from __future__ import annotations

import argparse
import json
import sys

from ..audit import AuditLog, AuditUnavailable
from ..gitread import GitPolicyError
from .pack import retrieve


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(prog="engine.retrieve", description=__doc__)
    ap.add_argument("repo")
    ap.add_argument("prompt")
    ap.add_argument("--ref", default="main")
    ap.add_argument("--budget", type=int, default=4000)
    ap.add_argument("--collection")
    ap.add_argument("--no-vector", action="store_true")
    ap.add_argument("--no-graph", action="store_true")
    ap.add_argument("--no-gate", action="store_true", help="skip the feature-request check")
    ap.add_argument("--no-audit", action="store_true")
    ap.add_argument("--json", action="store_true")
    a = ap.parse_args(argv)
    try:
        audit = None
        if not a.no_audit:
            audit = AuditLog()
            audit.init_schema()
        r = retrieve(a.repo, a.ref, a.prompt, a.budget, a.collection, audit=audit, use_vector=not a.no_vector, use_graph=not a.no_graph,
                     gate=not a.no_gate, cache=False)
    except (AuditUnavailable, LookupError, GitPolicyError) as e:
        print(f"error: {e}", file=sys.stderr)
        return 2
    if a.json:
        print(json.dumps({k: v for k, v in r.items() if k != "text"}, indent=1, default=str))
        return 0
    if not r["inject"]:
        print(f"NOTHING INJECTED: {r['reason']}")
        return 0
    print(r["text"])
    print(f"\n--- {r['tokens_estimate']} tokens (budget {r['budget']}); seeds: " + ", ".join(f"{s['symbol']} {s['score']} {s['sources']}" for s in r["seeds"]), file=sys.stderr)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
