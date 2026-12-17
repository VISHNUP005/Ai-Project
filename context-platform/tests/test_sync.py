import sys

from scripts import sync


def test_sync_reports_phase5_honestly_and_stops_on_failure(monkeypatch, capsys, make_repo):
    repo = make_repo({"app/__init__.py": "", "app/a.py": "def f():\n    return 1\n"})
    calls = []

    def fake_run(cmd):
        calls.append(" ".join(cmd[2:4]) if cmd[1] == "-m" else cmd[1])
        return (1, "boom") if "engine.analyze" in cmd else (0, "fine")

    monkeypatch.setattr(sync, "_run", fake_run)
    monkeypatch.setattr(sync, "_up", lambda url: True)
    assert sync.main([str(repo), "--ref", "main"]) == 1
    assert calls[-1].startswith("engine.analyze") and not any(c.startswith("engine.graph load") for c in calls)         # stopped at the first failure
    out = capsys.readouterr().out
    assert "[FAIL] 2 analyze" in out and "NOT RUN" not in out.split("SUMMARY")[0]

    calls.clear()
    monkeypatch.setattr(sync, "_run", lambda cmd: (0, "fine"))
    assert sync.main([str(repo), "--ref", "main"]) == 0
    assert "NOT RUN  5 vectorize code" in capsys.readouterr().out


def test_sync_refuses_when_services_are_down(monkeypatch, capsys, tmp_path):
    doc = tmp_path / "b.md"
    doc.write_text("# x\n")
    monkeypatch.setattr(sync, "_up", lambda url: False)
    assert sync.main([str(doc)]) == 1
    cap = capsys.readouterr()
    assert "not running: qdrant, ollama" in cap.out + cap.err
