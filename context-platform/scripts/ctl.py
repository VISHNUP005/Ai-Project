"""Start, stop and check the whole platform with one command.

  uv run python scripts/ctl.py up         start Docker, Postgres, Qdrant and Ollama (waits until each answers)
  uv run python scripts/ctl.py status     what is running, which repos are indexed, are they current, hook/MCP state
  uv run python scripts/ctl.py doctor     status + what to run to fix each problem (exit 1 if a required piece is broken)
  uv run python scripts/ctl.py backup     dump PostgreSQL (graph, index state and the AUDIT LOG) to data/backups/
  uv run python scripts/ctl.py down       stop the containers, Ollama and Docker Desktop   [--keep-docker]

Read-only toward application repositories. The audit log cannot be rebuilt from git, so it is the one thing to back up;
graph and vectors are rebuilt with scripts/sync.py.
"""
from __future__ import annotations

import argparse
import gzip
import json
import os
import shutil
import subprocess
import sys
import time
from datetime import datetime
from pathlib import Path
from urllib import request

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

REQUIRED_MODEL = "qwen3-embedding:0.6b"
KEEP_BACKUPS = 7


def env() -> dict:
    out = {}
    f = ROOT / ".env"
    if f.exists():
        for line in f.read_text().splitlines():
            if "=" in line and not line.startswith("#"):
                k, v = line.split("=", 1)
                out[k.strip()] = v.strip()
    return out


def http_json(url: str, timeout: float = 3):
    with request.urlopen(url, timeout=timeout) as r:
        body = r.read()
    try:
        return json.loads(body)
    except ValueError:
        return body.decode(errors="replace")


def run(cmd: list[str], timeout: int = 120) -> subprocess.CompletedProcess:
    """Fixed argument lists only, never a shell."""
    return subprocess.run(cmd, capture_output=True, text=True, timeout=timeout, cwd=ROOT)


# ------------------------------------------------------------------------------------------------ checks
def check_services(e: dict, *, run=run, http=http_json) -> list[dict]:
    """Each check: {name, ok, detail, fix, required}."""
    out = []

    def add(name, ok, detail, fix, required=True):
        out.append({"name": name, "ok": bool(ok), "detail": detail, "fix": None if ok else fix, "required": required})

    d = run(["docker", "info", "--format", "{{.ServerVersion}}"], timeout=15) if shutil.which("docker") else None
    add("docker", d is not None and d.returncode == 0, (d.stdout.strip() if d is not None and d.returncode == 0 else "daemon not running"), "open -a Docker")
    names = {}
    if d is not None and d.returncode == 0:
        p = run(["docker", "ps", "--format", "{{.Names}}|{{.Status}}"], timeout=15)
        names = dict(line.split("|", 1) for line in p.stdout.splitlines() if "|" in line)
    for c in ("ctx-postgres", "ctx-qdrant"):
        add(c, c in names, names.get(c, "not running"), "cd context-platform && docker compose up -d")
    try:
        import psycopg
        from engine.config import pg_connect_args
        with psycopg.connect(**{**pg_connect_args(e), "connect_timeout": 3}) as conn:
            conn.execute("SELECT 1")
        add("postgres answers", True, "SELECT 1 ok", "")
    except Exception as ex:
        add("postgres answers", False, type(ex).__name__, "docker compose up -d (wait until healthy)")
    try:
        http(f"http://127.0.0.1:{e.get('QDRANT_PORT', '6333')}/healthz")
        add("qdrant answers", True, "healthz ok", "")
    except Exception as ex:
        add("qdrant answers", False, type(ex).__name__, "docker compose up -d")
    try:
        models = [m["name"] for m in http("http://127.0.0.1:11434/api/tags").get("models", [])]
        add("ollama answers", True, f"{len(models)} model(s)", "")
        add(f"model {REQUIRED_MODEL}", REQUIRED_MODEL in models, "present" if REQUIRED_MODEL in models else "missing", f"ollama pull {REQUIRED_MODEL}  (about 0.6 GB: ask first)")
    except Exception as ex:
        add("ollama answers", False, type(ex).__name__, "open -a Ollama")
    dart = shutil.which("dart")
    add("dart (for Flutter repos)", dart, dart or "not on PATH: Dart files are skipped, Python still works", "install the Dart/Flutter SDK", required=False)
    return out


def check_integration(*, hook_off=None, repos=None, root: Path = ROOT.parent) -> list[dict]:
    from engine import hook as hook_mod, registry
    out = []
    off = hook_off if hook_off is not None else hook_mod.switched_off()
    out.append({"name": "prompt hook", "ok": not off, "detail": f"OFF ({off})" if off else "on", "required": False,
                "fix": None if not off else "uv run python -m engine.hook on"})
    sf, mf = root / ".claude" / "settings.json", root / ".mcp.json"
    out.append({"name": "hook configured in Claude Code", "ok": sf.exists() and "UserPromptSubmit" in sf.read_text(), "detail": str(sf), "required": False,
                "fix": "copy config/claude-settings.example.json to .claude/settings.json (after reviewing it)"})
    out.append({"name": "MCP server configured", "ok": mf.exists() and "context-platform" in mf.read_text(), "detail": str(mf), "required": False,
                "fix": "copy config/mcp.example.json to .mcp.json, then approve it in `claude` with /mcp"})
    reg = registry.load() if repos is None else repos
    out.append({"name": "registered repositories", "ok": bool(reg), "detail": ", ".join(os.path.basename(r["path"]) for r in reg) or "none", "required": False,
                "fix": "uv run python -m engine.hook register <repo> --ref main"})
    return out


def check_freshness(repos: list[dict] | None = None, *, store=None) -> list[dict]:
    """Per registered repo: every indexed ref and whether the branch has moved since."""
    from engine import registry
    from engine.graph.store import GraphStore
    from engine.gitread import GitPolicyError, GitRepo
    store = store or GraphStore()
    rows = []
    for r in (registry.load() if repos is None else repos):
        try:
            git = GitRepo(r["path"])
            with store.connect() as c:
                snaps = store.latest_snapshots(c, r["path"])
        except (GitPolicyError, Exception) as ex:
            rows.append({"name": f"index {os.path.basename(r['path'])}", "ok": False, "detail": f"cannot read: {type(ex).__name__}", "required": False,
                         "fix": "check the path and that Postgres is up"})
            continue
        stale = []
        for s in snaps:
            try:
                if git.resolve(s["ref"]) != s["commit"]:
                    stale.append(s["ref"])
            except GitPolicyError:
                stale.append(s["ref"] + " (branch gone)")
        rows.append({"name": f"index {os.path.basename(r['path'])}", "ok": bool(snaps) and not stale,
                     "detail": f"{len(snaps)} ref(s) indexed" + (f", STALE: {', '.join(stale)}" if stale else ", all current") if snaps else "never indexed",
                     "required": False, "fix": f"uv run python scripts/sync.py {r['path']} --ref {r['ref']}"})
    return rows


def print_report(rows: list[dict], fixes: bool) -> bool:
    ok_all = True
    for r in rows:
        mark = "ok  " if r["ok"] else ("FAIL" if r["required"] else "warn")
        print(f"  [{mark}] {r['name']:34} {r['detail']}")
        if not r["ok"] and fixes and r["fix"]:
            print(f"         fix: {r['fix']}")
        ok_all &= r["ok"] or not r["required"]
    return ok_all


# ------------------------------------------------------------------------------------------------ actions
def wait_for(fn, seconds: int, *, sleep=time.sleep, tick: float = 2.0) -> bool:
    end = time.time() + seconds
    while True:
        if fn():
            return True
        if time.time() >= end:
            return False
        sleep(tick)


def up(*, run=run, http=http_json, sleep=time.sleep, say=print) -> bool:
    e = env()
    docker_up = lambda: run(["docker", "info"], timeout=15).returncode == 0
    if not docker_up():
        say("starting Docker Desktop ...")
        run(["open", "-a", "Docker"])
        if not wait_for(docker_up, 150, sleep=sleep, tick=3):
            say("Docker did not start within 150 s")
            return False
    p = run(["docker", "compose", "up", "-d"], timeout=180)
    if p.returncode != 0:
        say("docker compose up failed: " + p.stderr.strip()[-300:])
        return False
    healthy = lambda: "healthy" in run(["docker", "inspect", "-f", "{{.State.Health.Status}}", "ctx-postgres"], timeout=15).stdout
    if not wait_for(healthy, 60, sleep=sleep):
        say("postgres did not become healthy in 60 s")
        return False

    def ollama_up():
        try:
            http("http://127.0.0.1:11434/api/tags")
            return True
        except Exception:
            return False
    if not ollama_up():
        say("starting Ollama ...")
        run(["open", "-a", "Ollama"])
        if not wait_for(ollama_up, 60, sleep=sleep):
            say("Ollama did not answer within 60 s")
            return False
    say("platform is up")
    return True


def down(*, keep_docker: bool = False, run=run, say=print) -> None:
    run(["docker", "compose", "stop"], timeout=120)
    say("containers stopped (data kept in data/)")
    for pat in ("ollama serve", "Ollama.app/Contents/MacOS/Ollama"):
        run(["pkill", "-f", pat])
    say("ollama stopped")
    if not keep_docker:
        run(["osascript", "-e", 'quit app "Docker"'])
        say("Docker Desktop asked to quit")


def backup(dest: Path | None = None, *, e: dict | None = None, popen=subprocess.Popen, keep: int = KEEP_BACKUPS, now=datetime.now) -> Path:
    """Stream pg_dump from the container into a gzip file; keep the newest ``keep`` backups."""
    e = e or env()
    dest = dest or ROOT / "data" / "backups"
    dest.mkdir(parents=True, exist_ok=True)
    path = dest / f"postgres-{now().strftime('%Y%m%d-%H%M%S')}.sql.gz"
    proc = popen(["docker", "exec", "ctx-postgres", "pg_dump", "-U", e.get("POSTGRES_USER", "ctx"), "-d", e.get("POSTGRES_DB", "context_platform"), "--no-owner"],
                 stdout=subprocess.PIPE, stderr=subprocess.PIPE)
    size = 0
    try:
        with gzip.open(path, "wb") as f:
            for chunk in iter(lambda: proc.stdout.read(1 << 16), b""):
                size += len(chunk)
                f.write(chunk)
        err = proc.stderr.read().decode(errors="replace")
        if proc.wait() != 0 or size == 0:
            raise RuntimeError("pg_dump failed: " + err.strip()[-300:])
    except BaseException:
        path.unlink(missing_ok=True)                  # never leave a half-written backup that looks real
        raise
    path.chmod(0o600)                                 # the dump contains the audit log
    for old in sorted(dest.glob("postgres-*.sql.gz"))[:-keep]:
        old.unlink()
    return path


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(prog="ctl", description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("cmd", choices=["up", "down", "status", "doctor", "backup"])
    ap.add_argument("--keep-docker", action="store_true", help="with down: leave Docker Desktop running")
    a = ap.parse_args(argv)
    if a.cmd == "up":
        if not up():
            return 1
        a.cmd = "status"
    if a.cmd == "down":
        down(keep_docker=a.keep_docker)
        return 0
    if a.cmd == "backup":
        try:
            p = backup()
        except Exception as ex:
            print(f"backup failed: {ex}", file=sys.stderr)
            return 1
        print(f"backup written: {p} ({p.stat().st_size // 1024} KB, permissions 600)")
        return 0
    services = check_services(env())
    print("services")
    ok = print_report(services, fixes=a.cmd == "doctor")
    if all(r["ok"] for r in services if r["name"] in ("postgres answers",)):
        rows = check_integration() + check_freshness()
    else:
        rows = check_integration()
    print("\nintegration and indexes")
    print_report(rows, fixes=a.cmd == "doctor")
    return 0 if ok else 1


if __name__ == "__main__":
    raise SystemExit(main())
