"""UserPromptSubmit hook logic (Phase 8).

Claude Code runs the hook on every prompt and passes JSON on stdin. We print JSON with ``additionalContext`` when the
prompt is a feature requirement for a registered repository, and print nothing otherwise.

Rules this module keeps:
* fails open: any problem, timeout or missing service means "inject nothing" and exit 0, never a blocked prompt
* off switch: env ``CTX_HOOK=off`` or the file ``config/hook.off`` (``python -m engine.hook off``)
* only registered repos, and only when Claude runs inside one of the registered folders
* the injected text stays under Claude Code's 10,000 character cap, inside the untrusted envelope, never cut in the middle
* the log records a hash of the prompt and timings, never the prompt text
"""
from __future__ import annotations

import argparse
import hashlib
import json
import os
import sys
import threading
import time
from pathlib import Path

from . import registry

HARD_CAP = 9_500          # Claude Code truncates hook output at 10,000 characters
DEADLINE_S = 1.8          # the settings timeout (3 s) is only the backstop
MAX_PROMPT = 2_000        # only the start of a long prompt is used for retrieval
LOG = registry.ROOT / "logs" / "hook.log"


LOG_MAX_BYTES = 1_000_000   # one rotated copy (hook.log.1) is kept, so the log never grows past about 2 MB


def log(outcome: str, reason: str, started: float, **extra) -> None:
    try:
        LOG.parent.mkdir(parents=True, exist_ok=True)
        if LOG.exists() and LOG.stat().st_size > LOG_MAX_BYTES:
            LOG.replace(LOG.with_name(LOG.name + ".1"))
        with LOG.open("a") as f:
            f.write(json.dumps({"ts": time.strftime("%Y-%m-%dT%H:%M:%S%z"), "outcome": outcome, "reason": reason,
                                "ms": round((time.time() - started) * 1000), **extra}) + "\n")
    except OSError:
        pass


def switched_off(env=os.environ) -> str | None:
    if (env.get("CTX_HOOK") or "").lower() in ("off", "0", "false", "no"):
        return "CTX_HOOK=off"
    if registry.switch_file().exists():
        return f"switch file {registry.switch_file().name} exists"
    return None


def decide(event: dict, *, retrieve_fn=None, audit=None, repos: list[dict] | None = None, env=os.environ) -> tuple[dict | None, dict]:
    """Returns (hook output or None, info for the log). Pure enough to test: services are injected."""
    off = switched_off(env)
    if off:
        return None, {"outcome": "skipped", "reason": off}
    name = event.get("hook_event_name")
    if name not in (None, "UserPromptSubmit"):
        return None, {"outcome": "skipped", "reason": f"event {name}"}
    prompt = (event.get("prompt") or "").strip()
    if not prompt:
        return None, {"outcome": "skipped", "reason": "empty prompt"}
    if prompt.startswith("/"):
        return None, {"outcome": "skipped", "reason": "slash command"}
    entry = registry.for_cwd(event.get("cwd") or os.getcwd(), repos)
    if entry is None:
        return None, {"outcome": "skipped", "reason": "cwd is not in a registered repository"}
    qhash = hashlib.sha256(prompt.encode()).hexdigest()[:12]
    if retrieve_fn is None:
        from .retrieve.pack import retrieve as retrieve_fn
    if audit is None:
        from .audit import AuditLog
        audit = AuditLog(actor="claude-hook")
    budget = entry["budget"]
    for _ in range(2):
        r = retrieve_fn(entry["path"], entry["ref"], prompt[:MAX_PROMPT], budget, entry.get("collection"), audit=audit, gate=True, cache=True)
        info = {"repo": os.path.basename(entry["path"]), "ref": entry["ref"], "query_sha256": qhash, "tokens": r["tokens_estimate"]}
        if not r["inject"]:
            return None, {"outcome": "skipped", "reason": r["reason"][:160], **info}
        if len(r["text"]) <= HARD_CAP:
            out = {"hookSpecificOutput": {"hookEventName": "UserPromptSubmit", "additionalContext": r["text"]}}
            return out, {"outcome": "injected", "reason": "ok", "stale": r["stale"], "chars": len(r["text"]), **info}
        budget = int(budget * HARD_CAP / len(r["text"]) * 0.9)           # too long for the hook cap: rebuild smaller, never truncate
    return None, {"outcome": "skipped", "reason": "pack exceeds the hook output cap", **info}


def run(stdin=sys.stdin, stdout=sys.stdout, deadline: float = DEADLINE_S) -> int:
    """Entry point used by hooks/user_prompt_submit.py. Always returns 0."""
    started = time.time()
    done = threading.Event()

    def watchdog():
        if not done.wait(deadline):
            log("skipped", f"timeout after {deadline}s", started)
            os._exit(0)                                   # works even if the main thread is stuck in a blocking call
    threading.Thread(target=watchdog, daemon=True).start()
    try:
        event = json.loads(stdin.read() or "{}")
        out, info = decide(event)
    except Exception as e:                                # fail open
        done.set()
        log("error", f"{type(e).__name__}: {str(e)[:120]}", started)
        return 0
    done.set()
    if out is not None:
        stdout.write(json.dumps(out))
        stdout.flush()
    log(info.pop("outcome"), info.pop("reason"), started, **info)
    return 0


# ---------------------------------------------------------------------------------------------- CLI
def main(argv=None) -> int:
    ap = argparse.ArgumentParser(prog="engine.hook", description="Manage the Claude Code prompt hook")
    sub = ap.add_subparsers(dest="cmd", required=True)
    sub.add_parser("status")
    sub.add_parser("on")
    sub.add_parser("off")
    r = sub.add_parser("register")
    r.add_argument("repo")
    r.add_argument("--ref", default="main")
    r.add_argument("--cwd", action="append", help="folder(s) where Claude Code runs for this repo (default: the repo itself)")
    r.add_argument("--budget", type=int, default=registry.DEFAULT_BUDGET)
    u = sub.add_parser("unregister")
    u.add_argument("repo")
    t = sub.add_parser("test", help="run the hook logic on a prompt and show what it would inject")
    t.add_argument("prompt")
    t.add_argument("--cwd", default=os.getcwd())
    a = ap.parse_args(argv)
    if a.cmd == "status":
        off = switched_off()
        print("hook:", f"OFF ({off})" if off else "on")
        for e in registry.load():
            print(f"  {e['path']}  ref={e['ref']}  budget={e['budget']} tokens  cwds={e['cwds']}")
        if not registry.load():
            print("  no repositories registered")
    elif a.cmd == "on":
        registry.switch_file().unlink(missing_ok=True)
        print("hook on (unless CTX_HOOK=off is set in the environment)")
    elif a.cmd == "off":
        registry.switch_file().parent.mkdir(parents=True, exist_ok=True)
        registry.switch_file().write_text("remove this file or run `python -m engine.hook on` to re-enable\n")
        print("hook off")
    elif a.cmd == "register":
        print("registered:", json.dumps(registry.register(a.repo, a.ref, a.cwd, a.budget)))
    elif a.cmd == "unregister":
        print("removed" if registry.unregister(a.repo) else "was not registered")
    else:
        t0 = time.time()
        out, info = decide({"hook_event_name": "UserPromptSubmit", "prompt": a.prompt, "cwd": a.cwd})
        print(json.dumps(info, default=str), f"[{round((time.time() - t0) * 1000)} ms]", file=sys.stderr)
        if out:
            print(out["hookSpecificOutput"]["additionalContext"])
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
