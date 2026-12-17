"""Audit log behaviour and an end-to-end scan of the real HRMS test-bed branches."""
import psycopg
import pytest

from engine.audit import AuditLog, AuditUnavailable
from engine.config import pg_connect_args
from engine.scan import main, scan_repo
from tests.conftest import HRMS

AWS = "AKIA" + "IOSFODNN7" + "EXAMPLE"


def rows(audit, sql, *params):
    with psycopg.connect(**pg_connect_args()) as c:
        return c.execute(sql.replace("{s}", audit.schema), params).fetchall()


def test_scan_writes_run_decisions_and_access_log(make_repo, audit):
    repo = make_repo({"a.py": "x=1", ".env": "K=v", "b.py": f"K='{AWS}'"})
    res = scan_repo(str(repo), "main", audit)
    (run,) = rows(audit, "select repo, ref, commit_sha, total_files, allowed, excluded, blocked, rules_version from {s}.scan_runs")
    assert run[1:3] == ("main", res.commit) and run[3:7] == (3, 1, 1, 1)
    status = dict(rows(audit, "select path, status from {s}.scan_file_decisions"))
    assert status == {"a.py": "allowed", ".env": "excluded", "b.py": "blocked"}
    actions = [a for (a,) in rows(audit, "select action from {s}.repo_access_log order by id")]
    assert actions[0] == "scan_started" and "list_files" in actions
    reads = [p for (p,) in rows(audit, "select path from {s}.repo_access_log where action='read_blob'")]
    assert sorted(reads) == ["a.py", "b.py"]          # .env content was never read, and the log proves it


def test_audit_rows_contain_no_secret_values(make_repo, audit):
    pwd = "Tr0ub4dor&3xyz"
    scan_repo(str(make_repo({"b.py": f"K='{AWS}'\npassword='{pwd}'\n"})), "main", audit)
    dump = str(rows(audit, "select * from {s}.scan_file_decisions")) + str(rows(audit, "select * from {s}.repo_access_log"))
    assert AWS not in dump and pwd not in dump


@pytest.mark.parametrize("sql", [
    "update {s}.scan_runs set blocked = 0", "delete from {s}.scan_runs",
    "update {s}.scan_file_decisions set status='allowed'", "delete from {s}.scan_file_decisions",
    "update {s}.repo_access_log set path='x'", "delete from {s}.repo_access_log",
])
def test_audit_tables_are_append_only(make_repo, audit, sql):
    scan_repo(str(make_repo({"a.py": "x=1"})), "main", audit)
    with pytest.raises(psycopg.errors.RaiseException):
        rows(audit, sql)


def test_no_audit_no_access(make_repo, capsys):
    repo = make_repo({"a.py": "x=1"})
    bad = AuditLog(schema="audit_x", connect_args={**pg_connect_args(), "port": 1})
    with pytest.raises(AuditUnavailable):
        scan_repo(str(repo), "main", bad)
    # the CLI refuses to run at all when it has no audit log and no explicit --no-audit
    import engine.scan as scan_mod
    orig = scan_mod.AuditLog
    scan_mod.AuditLog = lambda *a, **k: bad
    try:
        assert main([str(repo), "--ref", "main"]) == 2
    finally:
        scan_mod.AuditLog = orig
    assert "refusing to read" in capsys.readouterr().err


def test_bad_schema_name_rejected():
    with pytest.raises(ValueError):
        AuditLog(schema="x; drop table y")


hrms = pytest.mark.skipif(not (HRMS / ".git").exists(), reason="hrms repo not present")


@hrms
def test_hrms_all_branches_scan_clean_and_differ_correctly(audit):
    res = {r: scan_repo(str(HRMS), r, audit) for r in
           ("main", "feature/geofence", "feature/half-day-leave", "feature/regularization-api")}
    for r, s in res.items():
        paths = {d.path: d for d in s.decisions}
        assert s.counts["total"] > 70 and s.counts["blocked"] == 0, r
        assert not [p for p in paths if p.endswith((".env", ".db"))], r       # none tracked, none indexed
        assert all(d.status != "allowed" for d in s.decisions if d.path.endswith("uv.lock"))
    main_p = {d.path for d in res["main"].decisions}
    geo = {d.path for d in res["feature/geofence"].decisions}
    assert "backend/app/attendance/geo.py" in geo and "backend/app/attendance/geo.py" not in main_p
    reg = {d.path for d in res["feature/regularization-api"].decisions}
    assert any("regularization" in p for p in reg - main_p) or any("regulariz" in p for p in reg - main_p)
    assert len(rows(audit, "select 1 from {s}.scan_runs")) == 4


@hrms
def test_hrms_main_redacts_demo_password_in_tests_only():
    s = scan_repo(str(HRMS), "main")
    red = {d.path for d in s.decisions if d.status == "redacted"}
    assert red and all(p.startswith("backend/tests/") for p in red)
