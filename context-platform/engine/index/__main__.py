"""Code indexing CLI.

  uv run python -m engine.index <repo> --ref <branch> [--collection NAME]        index (incremental)
  uv run python -m engine.index <repo> --ref <branch> --search "half day leave"   find code by meaning (candidates only)
  uv run python -m engine.index <repo> --status                                    which commit each ref was indexed at
"""
from __future__ import annotations

import argparse
import json
import sys

from ..audit import AuditLog, AuditUnavailable
from ..gitread import GitPolicyError, GitRepo
from .indexer import default_collection, index_ref, search
from .state import IndexState
from .vec import ServiceDown


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(prog="engine.index", description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("repo")
    ap.add_argument("--ref", default="HEAD")
    ap.add_argument("--collection")
    ap.add_argument("--search")
    ap.add_argument("-k", type=int, default=5)
    ap.add_argument("--status", action="store_true")
    ap.add_argument("--no-audit", action="store_true")
    ap.add_argument("--json", action="store_true")
    a = ap.parse_args(argv)
    col = a.collection or default_collection(a.repo)
    try:
        if a.status:
            st = IndexState()
            st.init_schema()
            for ref, commit, n in st.all(col, a.repo):
                try:
                    stale = GitRepo(a.repo).resolve(ref) != commit
                except GitPolicyError:
                    stale = True
                print(f"  {ref:30} @ {commit[:10]}  {n} chunks  {'STALE' if stale else 'up to date'}")
            return 0
        if a.search:
            r = search(a.repo, a.ref, a.search, col, a.k)
            if a.json:
                print(json.dumps(r, indent=1))
                return 0
            print(f"{a.ref} @ {r['commit'][:10]}{'  (STALE: branch has moved)' if r['stale'] else ''}  model {r['model']}  (candidates, not proof)")
            for h in r["hits"]:
                loc = h["location"]
                print(f"  {h['score']:.3f}  {h['symbol']}  {loc['file']}:{loc['line']}-{loc['end_line']}" + (f"  serves {h['serves']}" if h["serves"] else ""))
            return 0
        audit = None
        if not a.no_audit:
            audit = AuditLog()
            audit.init_schema()
        r = index_ref(a.repo, a.ref, col, audit)
        print(f"indexed {a.ref} @ {r['commit'][:10]} into '{r['collection']}': {r['chunks']} chunks "
              f"({r['embedded']} embedded, {r['reused']} reused unchanged, {r['tagged_existing']} re-tagged), "
              f"old-commit cleanup: {r['points_untagged_from_old_commit']} untagged, {r['points_deleted']} deleted; "
              f"withheld {r['withheld_secret']} (secret-like), truncated {r['truncated']}; collection now {r['points_total']} points")
        return 0
    except (ServiceDown, AuditUnavailable) as e:
        print(f"error: {e}\nstart services: docker compose up -d ; open -a Ollama", file=sys.stderr)
        return 2
    except (LookupError, RuntimeError, GitPolicyError) as e:
        print(f"error: {e}", file=sys.stderr)
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
