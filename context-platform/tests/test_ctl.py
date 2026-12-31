"""Phase 10: the control script (start/stop/status/backup) and log rotation. External commands are faked."""
import gzip
import io
import json
import subprocess
from datetime import datetime
from pathlib import Path

import pytest

from engine import hook
from scripts import ctl


class Cp:
    def __init__(self, rc=0, out="", err=""):
        self.returncode, self.stdout, self.stderr = rc, out, err


class Recorder:
    """Fake command runner: records every command, answers from a table of (substring -> result)."""
    def __init__(self, answers=None):
        self.calls, self.answers = [], answers or {}

    def __call__(self, cmd, timeout=120):
        self.calls.append(cmd)
        for key, res in self.answers.items():
            if key in " ".join(cmd):
                return res(self) if callable(res) else res
        return Cp()

    def ran(self, text):
        return any(text in " ".join(c) for c in self.calls)


# ---------------------------------------------------------------------------- up
def test_up_starts_docker_then_containers_then_ollama_in_that_order():
    state = {"docker": False, "ollama": False}

    def info(rec):
        return Cp(0 if state["docker"] else 1)

    def opener(rec):
        app = rec.calls[-1][-1]
        state["docker" if app == "Docker" else "ollama"] = True
        return Cp()
    rec = Recorder({"docker info": info, "open -a Docker": opener, "open -a Ollama": opener, "docker inspect": Cp(0, "healthy\n")})

    def http(url, timeout=3):
        if not state["ollama"]:
            raise OSError("down")
        return {"models": []}
    msgs = []
    assert ctl.up(run=rec, http=http, sleep=lambda s: None, say=msgs.append) is True
    order = [" ".join(c) for c in rec.calls if c[0] in ("open", "docker") and c[1] in ("-a", "compose")]
    assert order == ["open -a Docker", "docker compose up -d", "open -a Ollama"]
    assert msgs[-1] == "platform is up"


def test_up_does_not_restart_what_is_already_running():
    rec = Recorder({"docker inspect": Cp(0, "healthy\n")})
    assert ctl.up(run=rec, http=lambda u, timeout=3: {"models": []}, sleep=lambda s: None, say=lambda m: None)
    assert not rec.ran("open -a")


def test_up_gives_up_with_a_message_when_docker_never_starts():
    rec = Recorder({"docker info": Cp(1)})
    msgs = []
    clock = iter(range(0, 10_000, 40))
    import time as _t
    orig = _t.time
    _t.time = lambda: next(clock)
    try:
        assert ctl.up(run=rec, http=lambda u, timeout=3: {}, sleep=lambda s: None, say=msgs.append) is False
    finally:
        _t.time = orig
    assert "Docker did not start" in msgs[-1] and not rec.ran("compose up")


def test_up_stops_when_compose_fails():
    rec = Recorder({"compose up": Cp(1, "", "port is already allocated")})
    msgs = []
    assert ctl.up(run=rec, http=lambda u, timeout=3: {}, sleep=lambda s: None, say=msgs.append) is False
    assert "port is already allocated" in msgs[-1] and not rec.ran("open -a Ollama")


# ---------------------------------------------------------------------------- down
def test_down_stops_containers_ollama_and_docker_and_keeps_data():
    rec = Recorder()
    ctl.down(run=rec, say=lambda m: None)
    cmds = [" ".join(c) for c in rec.calls]
    assert cmds[0] == "docker compose stop" and any("ollama serve" in c for c in cmds) and any("quit app" in c and "Docker" in c for c in cmds)
    assert not any("down" in c.split() or "rm" in c.split() or "-v" in c.split() for c in cmds), "stopping must never delete containers or volumes"


def test_down_can_keep_docker_running():
    rec = Recorder()
    ctl.down(keep_docker=True, run=rec, say=lambda m: None)
    assert not rec.ran("quit app")


# ---------------------------------------------------------------------------- status checks
def test_check_services_reports_what_is_down_and_how_to_fix_it(monkeypatch):
    rec = Recorder({"docker info": Cp(1)})
    monkeypatch.setattr(ctl.shutil, "which", lambda n: "/usr/bin/" + n)

    def http(url, timeout=3):
        raise OSError("refused")
    rows = {r["name"]: r for r in ctl.check_services({}, run=rec, http=http)}
    assert not rows["docker"]["ok"] and rows["docker"]["fix"] == "open -a Docker"
    assert not rows["ollama answers"]["ok"] and rows["ollama answers"]["fix"] == "open -a Ollama"
    assert not rows["qdrant answers"]["ok"] and rows["docker"]["required"]


def test_missing_embedding_model_is_called_out(monkeypatch):
    rec = Recorder({"docker info": Cp(0, "29.0\n"), "docker ps": Cp(0, "ctx-postgres|Up (healthy)\nctx-qdrant|Up\n")})
    monkeypatch.setattr(ctl.shutil, "which", lambda n: None)

    def http(url, timeout=3):
        return {"models": [{"name": "nomic-embed-text:latest"}]} if "tags" in url else "ok"
    rows = {r["name"]: r for r in ctl.check_services({}, run=rec, http=http)}
    m = rows[f"model {ctl.REQUIRED_MODEL}"]
    assert not m["ok"] and "ask first" in m["fix"], "a download is suggested, never done"
    assert rows["dart (for Flutter repos)"]["required"] is False


def test_integration_report_flags_off_switch_and_missing_config(tmp_path):
    rows = {r["name"]: r for r in ctl.check_integration(hook_off="switch file hook.off exists", repos=[], root=tmp_path)}
    assert not rows["prompt hook"]["ok"] and "engine.hook on" in rows["prompt hook"]["fix"]
    assert not rows["hook configured in Claude Code"]["ok"] and not rows["MCP server configured"]["ok"] and not rows["registered repositories"]["ok"]
    (tmp_path / ".claude").mkdir()
    (tmp_path / ".claude" / "settings.json").write_text(json.dumps({"hooks": {"UserPromptSubmit": []}}))
    (tmp_path / ".mcp.json").write_text(json.dumps({"mcpServers": {"context-platform": {}}}))
    rows = {r["name"]: r for r in ctl.check_integration(hook_off=None, repos=[{"path": "/x/hrms"}], root=tmp_path)}
    assert all(r["ok"] for r in rows.values())


def test_report_exit_status_depends_only_on_required_checks(capsys):
    rows = [{"name": "a", "ok": True, "detail": "", "fix": None, "required": True},
            {"name": "b", "ok": False, "detail": "x", "fix": "do b", "required": False}]
    assert ctl.print_report(rows, fixes=True) is True and "fix: do b" in capsys.readouterr().out
    rows[0]["ok"] = False
    assert ctl.print_report(rows, fixes=False) is False


def test_freshness_names_stale_branches_without_touching_the_repo(make_repo, graph):
    from engine.graph.loader import load_ref
    from tests.test_retrieve import APP
    from tests.conftest import git
    repo = make_repo(APP)
    load_ref(graph, str(repo), "main")
    entry = {"path": str(repo.resolve()), "ref": "main"}
    row = ctl.check_freshness([entry], store=graph)[0]
    assert row["ok"] and "all current" in row["detail"]
    (repo / "x.py").write_text("y = 1\n")
    git(repo, "add", "-A")
    git(repo, "commit", "-m", "more")
    row = ctl.check_freshness([entry], store=graph)[0]
    assert not row["ok"] and "STALE: main" in row["detail"] and "scripts/sync.py" in row["fix"]
    assert ctl.check_freshness([{"path": str(repo.parent / "nope"), "ref": "main"}], store=graph)[0]["ok"] is False


# ---------------------------------------------------------------------------- backup
class FakeProc:
    def __init__(self, data=b"-- dump\nCREATE TABLE audit.x ();\n", rc=0, err=b""):
        self.stdout, self.stderr, self._rc = io.BytesIO(data), io.BytesIO(err), rc

    def wait(self):
        return self._rc


def test_backup_writes_a_private_gzip_and_keeps_only_the_newest(tmp_path):
    for i in range(9):
        ctl.backup(tmp_path, e={"POSTGRES_USER": "u", "POSTGRES_DB": "d"}, popen=lambda *a, **k: FakeProc(), keep=3,
                   now=lambda i=i: datetime(2026, 1, 1, 0, 0, i))
    files = sorted(tmp_path.glob("postgres-*.sql.gz"))
    assert [f.name for f in files] == [f"postgres-20260101-00000{i}.sql.gz" for i in (6, 7, 8)], "the three newest are kept"
    assert gzip.open(files[-1]).read().startswith(b"-- dump")
    assert oct(files[-1].stat().st_mode & 0o777) == "0o600", "the dump contains the audit log"


def test_backup_never_leaves_a_broken_file_behind(tmp_path):
    for proc in (FakeProc(b"", 0), FakeProc(b"partial", 1, b"connection refused")):
        with pytest.raises(RuntimeError, match="pg_dump failed"):
            ctl.backup(tmp_path, e={}, popen=lambda *a, **k: proc)
        assert list(tmp_path.glob("postgres-*")) == []


def test_backup_command_uses_the_container_and_no_password_on_the_command_line(tmp_path):
    seen = []

    def popen(cmd, **k):
        seen.append(cmd)
        return FakeProc()
    ctl.backup(tmp_path, e={"POSTGRES_USER": "u", "POSTGRES_DB": "d", "POSTGRES_PASSWORD": "s3cret"}, popen=popen)
    assert seen[0][:4] == ["docker", "exec", "ctx-postgres", "pg_dump"] and "s3cret" not in " ".join(seen[0])


# ---------------------------------------------------------------------------- hook log rotation
def test_hook_log_rotates_and_stays_bounded(tmp_path, monkeypatch):
    monkeypatch.setattr(hook, "LOG", tmp_path / "hook.log")
    monkeypatch.setattr(hook, "LOG_MAX_BYTES", 500)
    import time
    for i in range(200):
        hook.log("skipped", "x" * 20, time.time(), n=i)
    sizes = {p.name: p.stat().st_size for p in tmp_path.iterdir()}
    assert set(sizes) == {"hook.log", "hook.log.1"} and all(v < 1500 for v in sizes.values())
    assert json.loads((tmp_path / "hook.log").read_text().splitlines()[-1])["n"] == 199, "the newest entries are never lost"
