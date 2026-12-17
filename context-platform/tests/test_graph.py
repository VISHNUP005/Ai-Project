"""Phase 4 acceptance: graph store, SQL traversals, branch diff, status labels."""
import copy
import json
import uuid

import psycopg
import pytest

from engine.analyze import analyze_repo
from engine.audit import AuditUnavailable
from engine.config import pg_connect_args
from engine.analyzers.pybackend import facts as facts_mod
from engine.analyzers.pybackend.rules import coverage_status
from engine.gitread import GitPolicyError
from engine.graph import queries as q
from engine.graph import status as st
from engine.graph.build import build_graph
from engine.graph.__main__ import main as cli
from engine.graph.loader import load_ref
from engine.graph.store import GraphStore
from tests.conftest import HRMS, git

REFS = ["main", "feature/geofence", "feature/half-day-leave", "feature/regularization-api"]
hrms = pytest.mark.skipif(not (HRMS / ".git").exists(), reason="hrms repo not present")


@pytest.fixture(scope="module")
def hrms_graph():
    """All four HRMS branches loaded once into a throw-away schema: (store, {ref: snapshot_id}, {ref: facts})."""
    store = GraphStore(schema="graph_t_" + uuid.uuid4().hex[:10])
    try:
        store.init_schema()
    except AuditUnavailable:
        pytest.skip("postgres not running")
    sids, facts = {}, {}
    for r in REFS:
        facts[r] = analyze_repo(str(HRMS), r)
        sids[r] = store.store_snapshot(str(HRMS), r, facts[r])["snapshot_id"]
    yield store, sids, facts
    with psycopg.connect(**pg_connect_args()) as c:
        c.execute(f"DROP SCHEMA {store.schema} CASCADE")


# ------------------------------------------------------------------ build (no database)
@hrms
def test_graph_is_complete_consistent_and_evidenced():
    f = analyze_repo(str(HRMS), "main")
    nodes, edges, stats = build_graph(f)
    ids = {n["node_id"] for n in nodes}
    assert stats["dangling_edges_dropped"] == {} and len(ids) == len(nodes)
    assert all(e["src"] in ids and e["dst"] in ids for e in edges)
    assert all(e["file"] and e["line"] and e["confidence"] in ("high", "medium", "low") for e in edges)   # every edge has evidence
    k = stats["nodes_by_kind"]
    assert (k["route"], k["requirement"], k["table"], k["enum"]) == (37, 61, 10, 7) and k["validation"] == 65
    assert stats["edges_by_kind"]["handled_by"] == 37 and stats["edges_by_kind"]["maps_to"] == 10
    n2, e2, _ = build_graph(copy.deepcopy(f))
    assert (nodes, edges) == (n2, e2)                                                                  # deterministic


def test_unknown_rule_ids_become_visible_placeholder_nodes(make_repo):
    repo = make_repo({"REQUIREMENTS.md": "| ITEM-01 | a |\n", "app/__init__.py": "", "app/a.py": "X = 1  # ITEM-01\nY = 2  # ITEM-77\n"})
    nodes, edges, stats = build_graph(analyze_repo(str(repo), "main"))
    kinds = {n["node_id"]: n["kind"] for n in nodes}
    assert kinds["req:ITEM-77"] == "requirement_unknown" and kinds["req:ITEM-01"] == "requirement"
    assert stats["dangling_edges_dropped"] == {}


def test_moving_code_does_not_change_its_digest_but_editing_it_does(make_repo):
    base = {"app/__init__.py": "", "app/a.py": "def f(x):\n    return x + 1\n\n\ndef g():\n    return 2\n"}
    repo = make_repo(base)
    sig = lambda ref: {n["node_id"]: n["sig"] for n in build_graph(analyze_repo(str(repo), ref))[0]}
    first = sig("main")
    git(repo, "checkout", "-b", "moved")
    (repo / "app" / "a.py").write_text("# a new header comment\n\n\n\ndef f(x):\n    return x + 1\n\n\ndef g():\n    return 2\n")
    git(repo, "commit", "-am", "move")
    git(repo, "checkout", "-b", "edited", "main")
    (repo / "app" / "a.py").write_text("def f(x):\n    return x + 2\n\n\ndef g():\n    return 2\n")
    git(repo, "commit", "-am", "edit")
    moved, edited = sig("moved"), sig("edited")
    assert moved["fn:app.a.f"] == first["fn:app.a.f"] and moved["fn:app.a.g"] == first["fn:app.a.g"]
    assert edited["fn:app.a.f"] != first["fn:app.a.f"] and edited["fn:app.a.g"] == first["fn:app.a.g"]


# ------------------------------------------------------------------ store
def test_load_is_idempotent_and_branches_are_never_mixed(graph, make_repo):
    repo = make_repo({"app/__init__.py": "", "app/a.py": "def f():\n    return 1\n"})
    a = load_ref(graph, str(repo), "main")
    b = load_ref(graph, str(repo), "main")
    assert a["created"] and not b["created"] and a["snapshot_id"] == b["snapshot_id"]
    git(repo, "branch", "same-commit")
    c = load_ref(graph, str(repo), "same-commit")
    assert not c["created"] and c["snapshot_id"] == a["snapshot_id"]                 # same commit => one snapshot, two ref labels
    git(repo, "checkout", "-b", "feat")
    (repo / "app" / "b.py").write_text("def only_on_feat():\n    pass\n")
    git(repo, "add", "-A"); git(repo, "commit", "-m", "feat")
    d = load_ref(graph, str(repo), "feat")
    assert d["created"] and d["snapshot_id"] != a["snapshot_id"]
    with graph.connect() as conn:
        count = lambda sid: conn.execute(graph.sql("select count(*) from {s}.nodes where snapshot_id=%s and name='only_on_feat'"), (sid,)).fetchone()[0]
        assert count(a["snapshot_id"]) == 0 and count(d["snapshot_id"]) == 1
        assert conn.execute(graph.sql("select count(*) from {s}.snapshots")).fetchone()[0] == 2
        assert conn.execute(graph.sql("select count(*) from {s}.snapshot_refs")).fetchone()[0] == 4


def test_new_analyzer_version_gets_its_own_snapshot(graph, make_repo, monkeypatch):
    repo = make_repo({"app/__init__.py": "", "app/a.py": "def f():\n    return 1\n"})
    a = load_ref(graph, str(repo), "main")
    monkeypatch.setattr(facts_mod, "ANALYZER_VERSION", "9.9.9")
    b = load_ref(graph, str(repo), "main")
    assert b["created"] and b["snapshot_id"] != a["snapshot_id"]


def test_store_loading_is_audited_and_never_touches_the_repository(graph, audit, make_repo):
    repo = make_repo({"app/__init__.py": "", "app/a.py": "def f():\n    return 1\n", ".env": "K=v"})
    before = (git(repo, "rev-parse", "HEAD"), git(repo, "status", "--porcelain"), git(repo, "branch", "--show-current"))
    load_ref(graph, str(repo), "main", audit)
    load_ref(graph, str(repo), "main", audit)
    assert before == (git(repo, "rev-parse", "HEAD"), git(repo, "status", "--porcelain"), git(repo, "branch", "--show-current"))
    with psycopg.connect(**pg_connect_args()) as c:
        actions = [a for (a,) in c.execute(f"select action from {audit.schema}.repo_access_log where action like 'graph_%' order by id")]
    assert actions == ["graph_snapshot_created", "graph_snapshot_reused"]


def test_snapshot_lookup_follows_the_branch_and_reports_staleness(graph, make_repo):
    repo = make_repo({"app/__init__.py": "", "app/a.py": "def f():\n    return 1\n"})
    load_ref(graph, str(repo), "main")
    assert graph.freshness(str(repo), "main")["stale"] is False
    (repo / "app" / "a.py").write_text("def f():\n    return 2\n")
    git(repo, "commit", "-am", "later")
    fr = graph.freshness(str(repo), "main")
    assert fr["stale"] is True and fr["reason"] == "branch moved since it was indexed"
    with graph.connect() as c, pytest.raises(LookupError, match="not indexed"):
        graph.snapshot_for_ref(c, str(repo), "main")                       # refuse to answer from an older commit
    assert graph.freshness(str(repo), "main")["indexed"] is True
    with pytest.raises(GitPolicyError):
        graph.freshness(str(repo), "no-such-branch")


# ------------------------------------------------------------------ SQL == Python chains
@hrms
@pytest.mark.parametrize("ref", REFS)
def test_sql_graph_traversal_equals_the_analyzer_chains_for_every_route(hrms_graph, ref):
    store, sids, facts = hrms_graph
    with store.connect() as conn:
        for route_id, chain in facts[ref]["chains"].items():
            t = q.route_trace(store, conn, sids[ref], route_id)
            assert dict(t["functions"]) == {h["function"]: h["depth"] for h in chain["hops"]}, route_id
            assert {(x["table"], tuple(x["access"])) for x in t["tables"]} == {(x["table"], tuple(x["access"])) for x in chain["tables"]}, route_id
            assert t["rule_ids"] == chain["rule_ids"] and t["validation_count"] == chain["validation_count"], route_id
    assert len(facts[ref]["chains"]) >= 37


@hrms
def test_reverse_queries_agree_with_forward_chains(hrms_graph):
    store, sids, facts = hrms_graph
    sid, f = sids["main"], facts["main"]
    with store.connect() as c:
        for table in ("leave_requests", "attendance_records", "holidays", "audit_logs"):
            expected = sorted(rid.removeprefix("route:") for rid, ch in f["chains"].items() if table in {t["table"] for t in ch["tables"]})
            assert sorted(r["name"] for r in q.routes_reaching_table(store, c, sid, table)) == expected
        assert {n.split(".")[-1] for n, _ in q.callers(store, c, sid, "fn:app.leave.repository.add_request")} == {"apply", "apply_leave"}
        assert q.callers(store, c, sid, "fn:app.leave.service.apply")[0][0] == "fn:app.leave.router.apply_leave"
        assert [n["id"] for n in q.find_nodes(store, c, sid, "apply_leave", "function")] == ["fn:app.leave.router.apply_leave"]


@hrms
@pytest.mark.parametrize("ref", REFS)
def test_requirement_status_from_graph_equals_analyzer_coverage(hrms_graph, ref):
    store, sids, facts = hrms_graph
    with store.connect() as c:
        for cov in facts[ref]["requirement_coverage"]:
            t = q.requirement_trace(store, c, sids[ref], cov["requirement"])
            assert t["status"] == cov["code_status"], cov["requirement"]
            assert len(t["tests"]) == cov["tests_mentioning"], cov["requirement"]


@hrms
def test_requirement_trace_shows_evidence(hrms_graph):
    store, sids, _ = hrms_graph
    with store.connect() as c:
        t = q.requirement_trace(store, c, sids["main"], "LEAVE-04")
        assert t["status"] == "annotated_logic" and t["declared"]
        assert (t["validations"][0]["code"], t["validations"][0]["status"]) == ("LIMIT_EXCEEDED", 422)
        assert t["validations"][0]["function"] == "fn:app.leave.service.apply" and "max_consecutive_days" in t["validations"][0]["guard"]
        assert all(a["file"] and a["line"] for a in t["annotations"]) and t["tests"]
        with pytest.raises(LookupError):
            q.requirement_trace(store, c, sids["main"], "NOPE-99")


# ------------------------------------------------------------------ diff
@hrms
def test_branch_diffs_show_exactly_what_each_branch_changed(hrms_graph):
    store, sids, _ = hrms_graph
    with store.connect() as c:
        d = lambda ref: q.diff(store, c, sids["main"], sids[ref])
        assert q.diff(store, c, sids["main"], sids["main"])["summary"] == {"nodes_added": 0, "nodes_removed": 0, "nodes_changed": 0,
                                                                           "edges_added": 0, "edges_removed": 0}
        geo = d("feature/geofence")
        assert geo["added"]["function"] == ["fn:app.attendance.geo.haversine_meters", "fn:app.attendance.service._assert_inside_geofence"]
        assert sorted(e["id"] for k in ("function", "class") for e in geo["changed"].get(k, [])) == ["cls:app.config.Settings", "fn:app.attendance.service.check_in"]
        assert geo["summary"]["nodes_removed"] == 0
        half = d("feature/half-day-leave")
        tbl = half["changed"]["table"][0]
        assert tbl["id"] == "table:leave_requests" and tbl["columns_added"] == ["duration_type"] and tbl["columns_removed"] == []
        assert half["added"]["enum"] == ["cls:app.enums.LeaveDuration"] and not half["added"].get("route")
        reg = d("feature/regularization-api")
        assert sorted(reg["added"]["route"]) == ["route:GET /api/v1/attendance/regularizations", "route:POST /api/v1/attendance/regularizations",
                                                 "route:POST /api/v1/attendance/regularizations/{request_id}/approve",
                                                 "route:POST /api/v1/attendance/regularizations/{request_id}/reject"]
        assert reg["added"]["table"] == ["table:regularization_requests"]
        assert [e["id"] for e in reg["changed"]["function"]] == ["fn:app.errors.install_handlers"]


# ------------------------------------------------------------------ status labels
@hrms
def test_route_status_tells_the_truth_per_branch(hrms_graph):
    store, sids, _ = hrms_graph
    by = lambda s: {b["ref"]: b for b in s["branches"]}
    reg = by(st.route_status(store, str(HRMS), "POST /api/v1/attendance/regularizations"))
    r = reg["feature/regularization-api"]
    assert r["labels"] == ["contract found", "backend found (stub)", "backend committed"] and r["merged"]["status"] == "not_merged"
    assert r["stub_markers"][0]["exception"] == "NotImplementedError" and r["evidence"]["file"].endswith("attendance/router.py")
    assert reg["main"]["labels"] == ["not present on this branch"] and reg["feature/geofence"]["contract_found"] is False

    pay = by(st.route_status(store, str(HRMS), "GET /api/v1/payroll/payslips/{employee_id}"))
    assert pay["main"]["backend"] == "stub" and pay["main"]["stub_markers"][0]["status"] == "501"
    assert pay["main"]["labels"][-1] == "backend merged" and pay["feature/geofence"]["merged"]["basis"].startswith("identical implementation")

    chk = by(st.route_status(store, str(HRMS), "POST /api/v1/attendance/check-in"))
    assert chk["feature/geofence"]["merged"]["status"] == "not_merged" and "different implementation" in chk["feature/geofence"]["merged"]["basis"]
    assert "backend merged" not in chk["feature/geofence"]["labels"] and "backend merged" in chk["main"]["labels"]
    assert chk["feature/regularization-api"]["merged"]["status"] == "merged"        # same implementation as main
    assert st.route_status(store, str(HRMS), "GET /nope")["summary"].endswith("implementation status unknown")


@hrms
def test_requirement_status_per_branch(hrms_graph):
    store, _, _ = hrms_graph
    rows = {b["ref"]: b["status"] for b in st.requirement_status(store, str(HRMS), "LEAVE-07")["branches"]}
    assert rows == {"main": "docstring_range_only", "feature/geofence": "docstring_range_only",
                    "feature/half-day-leave": "annotated_declaration_or_constant_only", "feature/regularization-api": "docstring_range_only"}


APP_V1 = {"app/__init__.py": "", "app/main.py": ("from fastapi import APIRouter, FastAPI\nrouter = APIRouter(prefix='/x')\n\n\n"
                                                  "@router.get('/a')\ndef a():\n    return 1\n\n\napp = FastAPI()\napp.include_router(router)\n")}


def test_merge_and_staleness_are_detected_from_git(graph, make_repo):
    repo = make_repo(APP_V1)
    git(repo, "checkout", "-b", "feat")
    (repo / "app" / "main.py").write_text((repo / "app" / "main.py").read_text().replace(
        "app = FastAPI()", "@router.get('/b')\ndef b():\n    return 2\n\n\napp = FastAPI()"))
    git(repo, "commit", "-am", "add /x/b")
    git(repo, "checkout", "main")
    load_ref(graph, str(repo), "main"); load_ref(graph, str(repo), "feat")
    s = {b["ref"]: b for b in st.route_status(graph, str(repo), "GET /x/b")["branches"]}
    assert s["feat"]["labels"] == ["contract found", "backend found", "backend committed"] and s["feat"]["merged"]["status"] == "not_merged"
    assert s["main"]["contract_found"] is False
    git(repo, "merge", "--no-ff", "feat", "-m", "merge feat")
    s = {b["ref"]: b for b in st.route_status(graph, str(repo), "GET /x/b")["branches"]}
    assert s["main"]["stale"] is True and s["main"]["contract_found"] is False        # main's old snapshot predates the merge
    assert s["main"]["labels"] == ["not present on this branch", "implementation status unknown"]
    assert s["feat"]["merged"]["status"] == "merged" and s["feat"]["merged"]["basis"].startswith("this commit is contained in main")
    assert s["feat"]["merged"]["confidence"] == "medium"                              # main's snapshot is stale: says so
    load_ref(graph, str(repo), "main")                                               # re-index main at the merge commit
    s = {b["ref"]: b for b in st.route_status(graph, str(repo), "GET /x/b")["branches"]}
    assert "backend merged" in s["main"]["labels"] and s["main"]["stale"] is False
    assert s["feat"]["merged"]["status"] == "merged" and s["feat"]["merged"]["confidence"] == "high"
    (repo / "app" / "main.py").write_text((repo / "app" / "main.py").read_text() + "\n# later change\n")
    git(repo, "commit", "-am", "later")
    s = {b["ref"]: b for b in st.route_status(graph, str(repo), "GET /x/b")["branches"]}
    assert s["main"]["stale"] and "implementation status unknown" in s["main"]["labels"]
    assert any("moved to" in r for r in s["main"]["unknown_reasons"])


@hrms
def test_contract_verification_against_openapi(graph, oracle_main):
    load_ref(graph, str(HRMS), "main")
    ok = st.verify_snapshot(graph, str(HRMS), "main", oracle_main["openapi"])
    assert ok["ok"] and ok["compared"] == 37 and ok["verified"] == 37 and ok["failed"] == 0
    s = {b["ref"]: b for b in st.route_status(graph, str(HRMS), "POST /api/v1/leave/requests")["branches"]}
    assert s["main"]["verified"]["status"] == "verified" and "contract verified" in s["main"]["labels"]
    bad = copy.deepcopy(oracle_main["openapi"])
    bad["paths"]["/api/v1/leave/requests"]["post"]["responses"] = {"200": {}}          # contract says 200, code says 201
    res = st.verify_snapshot(graph, str(HRMS), "main", bad)
    assert not res["ok"] and res["failed"] == 1
    s = {b["ref"]: b for b in st.route_status(graph, str(HRMS), "POST /api/v1/leave/requests")["branches"]}
    assert s["main"]["verified"]["status"] == "mismatch" and "contract verified" not in s["main"]["labels"]
    other = {b["ref"]: b for b in st.route_status(graph, str(HRMS), "GET /api/v1/leave/types")["branches"]}
    assert other["main"]["verified"]["status"] == "verified"                           # untouched routes stay verified


# ------------------------------------------------------------------ CLI
@hrms
def test_cli_end_to_end(graph, monkeypatch, capsys, tmp_path):
    monkeypatch.setenv("CTX_GRAPH_SCHEMA", graph.schema)
    assert cli(["load", str(HRMS), "--ref", "main", "--no-audit"]) == 0
    assert "stored new snapshot" in capsys.readouterr().out
    assert cli(["load", str(HRMS), "--ref", "main", "--no-audit"]) == 0
    assert "already stored (no change)" in capsys.readouterr().out
    assert cli(["load", str(HRMS), "--ref", "feature/geofence", "--no-audit"]) == 0
    capsys.readouterr()
    assert cli(["snapshots", str(HRMS)]) == 0 and "up to date" in capsys.readouterr().out
    assert cli(["trace", str(HRMS), "--ref", "main", "--route", "POST /api/v1/leave/requests"]) == 0
    out = capsys.readouterr().out
    assert "fn:app.leave.service.apply" in out and "leave_requests (constructs" in out and "LEAVE-04" in out
    assert cli(["diff", str(HRMS), "main", "feature/geofence"]) == 0
    assert "haversine_meters" in capsys.readouterr().out
    assert cli(["status", str(HRMS), "--route", "POST /api/v1/attendance/check-in"]) == 0
    assert "different implementation" in capsys.readouterr().out
    assert cli(["status", str(HRMS), "--req", "ATT-07"]) == 0
    assert "annotated_logic" in capsys.readouterr().out
    assert cli(["trace", str(HRMS), "--ref", "feature/half-day-leave", "--route", "GET /x"]) == 1          # not indexed => refuse
    assert "not indexed" in capsys.readouterr().err
    assert cli(["table", str(HRMS), "--ref", "main", "--name", "holidays"]) == 0
    assert "POST /api/v1/leave/requests" in capsys.readouterr().out
