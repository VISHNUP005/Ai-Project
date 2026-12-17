"""One command to bring the platform's stores up to date after a BRD, feature or code change.

  uv run python scripts/sync.py <repo-dir | doc.md> [--ref BRANCH] [--collection NAME] [--skip-embed]

  doc.md   -> 0 services, 4 vectorize the document into Qdrant
  repo dir -> 0 services, 1 safety scan, 2 analyze, 3 graph load; with --docs also 4 for each listed .md file
Stops at the first failing step. Step 5 (code vectorization) does not exist yet and is reported as NOT RUN.
Read-only toward repositories.
"""
from __future__ import annotations

import argparse
import subprocess
import sys
import time
from pathlib import Path
from urllib import request

ROOT = Path(__file__).resolve().parent.parent


def _env() -> dict:
    env = {}
    f = ROOT / ".env"
    if f.exists():
        for line in f.read_text().splitlines():
            if "=" in line and not line.startswith("#"):
                k, v = line.split("=", 1)
                env[k.strip()] = v.strip()
    return env


def _up(url: str) -> bool:
    try:
        request.urlopen(url, timeout=3).read()
        return True
    except Exception:
        return False


def _run(cmd: list[str]) -> tuple[int, str]:
    p = subprocess.run(cmd, cwd=ROOT, capture_output=True, text=True)
    return p.returncode, (p.stdout + p.stderr).strip()


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("target", help="a git repository directory or a markdown document")
    ap.add_argument("--ref", default="HEAD", help="branch/commit to analyze (repositories)")
    ap.add_argument("--collection", default="hrms_requirements", help="Qdrant collection for documents")
    ap.add_argument("--docs", nargs="*", default=[], help="also vectorize these .md files (repositories)")
    ap.add_argument("--no-audit", action="store_true")
    a = ap.parse_args(argv)
    target = Path(a.target).resolve()
    is_doc = target.is_file()
    if not target.exists():
        print(f"error: {target} does not exist", file=sys.stderr)
        return 2
    py = [sys.executable, "-m"]
    results: list[tuple[str, str, str]] = []

    def step(name: str, fn) -> bool:
        t0 = time.time()
        ok, detail = fn()
        results.append((name, "OK" if ok else "FAILED", f"{detail}  ({time.time() - t0:.1f}s)"))
        print(f"[{'ok' if ok else 'FAIL'}] {name}: {detail.splitlines()[-1] if detail else ''}", flush=True)
        if not ok and detail:
            print("\n".join("      " + l for l in detail.splitlines()[-12:]), file=sys.stderr)
        return ok

    env = _env()
    q, o = f"http://localhost:{env.get('QDRANT_PORT', '6333')}/collections", env.get("OLLAMA_URL", "http://localhost:11434") + "/api/tags"

    def services():
        need = {"qdrant": q, "ollama": o} if is_doc else {"qdrant": q}
        down = [n for n, u in need.items() if not _up(u)]
        rc, out = _run(py + ["engine.graph", "snapshots", str(ROOT)] ) if not is_doc else (0, "")
        pg_ok = is_doc or "cannot reach" not in out
        if down or not pg_ok:
            return False, "not running: " + ", ".join(down + ([] if pg_ok else ["postgres"])) + "  (docker compose up -d; open Ollama)"
        return True, "services reachable: " + ", ".join(need) + ("" if is_doc else ", postgres")

    def vectorize(doc: Path):
        def run():
            rc, out = _run([sys.executable, "scripts/ingest_markdown.py", str(doc), "--collection", a.collection])
            return rc == 0, out
        return run

    ok = step("0 services", services)
    if ok and is_doc:
        ok = step("4 vectorize document", vectorize(target))
    elif ok:
        aud = ["--no-audit"] if a.no_audit else []
        ok = step("1 safety scan", lambda: (lambda r: (r[0] == 0, r[1]))(_run(py + ["engine.scan", str(target), "--ref", a.ref] + aud)))
        ok = ok and step("2 analyze", lambda: (lambda r: (r[0] == 0, r[1]))(_run(py + ["engine.analyze", str(target), "--ref", a.ref] + aud)))
        ok = ok and step("3 graph load", lambda: (lambda r: (r[0] == 0, r[1]))(_run(py + ["engine.graph", "load", str(target), "--ref", a.ref] + aud)))
        for d in a.docs:
            ok = ok and step(f"4 vectorize {Path(d).name}", vectorize(Path(d).resolve()))
    if ok and not is_doc:
        results.append(("5 vectorize code", "NOT RUN", "not built yet (Phase 5): code is analysed and in the graph, but not searchable by meaning"))
        print("[--] 5 vectorize code: not built yet (Phase 5)")
    print("\nSUMMARY")
    for n, s, d in results:
        print(f"  {s:8} {n}")
    return 0 if ok else 1


if __name__ == "__main__":
    raise SystemExit(main())
