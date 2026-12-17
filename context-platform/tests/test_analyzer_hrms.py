"""Phase 3 acceptance: the static analysis of the real HRMS test-bed (4 branches) is checked against
ground truth produced by FastAPI/SQLAlchemy themselves (tests/oracle/hrms_oracle.py, test-only)."""
import copy
import json
import re
import subprocess
import sys
from pathlib import Path

import pytest

from engine.analyze import analyze_repo, main
from engine.analyzers.pybackend import compare
from engine.gitread import GitRepo
from tests.conftest import HRMS

REFS = ["main", "feature/geofence", "feature/half-day-leave", "feature/regularization-api"]
PY = HRMS / "backend" / ".venv" / "bin" / "python"
ORACLE = Path(__file__).parent / "oracle" / "hrms_oracle.py"

pytestmark = pytest.mark.skipif(not ((HRMS / ".git").exists() and PY.exists()), reason="hrms repo or its venv not present")


@pytest.fixture(scope="module")
def facts():
    return {r: analyze_repo(str(HRMS), r) for r in REFS}


@pytest.fixture(scope="module")
def oracle(tmp_path_factory):
    out = {}
    repo = GitRepo(str(HRMS))
    for ref in REFS:
        tree = tmp_path_factory.mktemp("tree")
        for e in repo.list_files(ref):
            if e.path.startswith("backend/") and e.path.endswith(".py") and not e.is_symlink:
                dest = tree / e.path
                dest.parent.mkdir(parents=True, exist_ok=True)
                dest.write_bytes(repo.read_blob(e.sha))
        run = subprocess.run([str(PY), str(ORACLE)], cwd=tree / "backend", capture_output=True, text=True, timeout=120)
        assert run.returncode == 0, run.stderr[-800:]
        out[ref] = json.loads(run.stdout)
    return out


# ---------------------------------------------------------- ground truth comparison
@pytest.mark.parametrize("ref", REFS)
def test_static_analysis_matches_fastapi_and_sqlalchemy(facts, oracle, ref):
    f, o = facts[ref], oracle[ref]
    rep = compare.compare_openapi(f["routes"], f["schemas"], f["enums"], o["openapi"])
    assert rep["ok"], rep
    assert rep["routes_compared"] == len(f["routes"]) == sum(len(v) for v in o["openapi"]["paths"].values())
    assert rep["schemas_compared"] >= 25 and rep["enums_compared"] >= 7        # not a vacuous comparison
    tb = compare.compare_tables(f["tables"], o["tables"])
    assert tb["ok"], tb
    assert tb["tables_compared"] == len(f["tables"]) >= 10 and tb["columns_compared"] >= 100


def _tamper_drop_param(f, o):
    next(r for r in f["routes"] if r["parameters"])["parameters"].pop()


def _tamper_flip_required(f, o):
    fld = next(s for s in f["schemas"] if s["fields"])["fields"][0]
    fld["required"] = not fld["required"]


def _tamper_enum(f, o):
    f["enums"][0]["members"][0]["value"] = "CHANGED"


def _tamper_status(f, o):
    f["routes"][0]["status_code_effective"] = 999


def _tamper_auth(f, o):
    a = f["routes"][0]["auth"]
    a["authenticated"] = not a["authenticated"]


def _tamper_route(f, o):
    f["routes"].pop()


def _tamper_openapi_path(f, o):
    o["openapi"]["paths"]["/api/v1/ghost"] = {"get": {"responses": {"200": {}}}}


@pytest.mark.parametrize("tamper", [_tamper_drop_param, _tamper_flip_required, _tamper_enum, _tamper_status,
                                    _tamper_auth, _tamper_route, _tamper_openapi_path])
def test_comparison_detects_tampering(facts, oracle, tamper):
    f, o = copy.deepcopy(facts["main"]), copy.deepcopy(oracle["main"])
    tamper(f, o)
    assert compare.compare_openapi(f["routes"], f["schemas"], f["enums"], o["openapi"])["ok"] is False


def test_table_comparison_detects_tampering(facts, oracle):
    f = copy.deepcopy(facts["main"])
    f["tables"][0]["columns"][0]["nullable"] = not f["tables"][0]["columns"][0]["nullable"]
    assert compare.compare_tables(f["tables"], oracle["main"]["tables"])["ok"] is False


# ---------------------------------------------------------- what each branch changes
def test_branch_differences_are_found_where_they_were_built(facts):
    m = {r: facts[r] for r in REFS}
    ids = lambda f, k: {x["id"] for x in f[k]}
    assert m["main"]["stats"]["routes"] == 37 and m["main"]["stats"]["tables"] == 10 and m["main"]["stats"]["enums"] == 7
    assert m["feature/geofence"]["stats"]["routes"] == 37
    assert ids(m["feature/geofence"], "symbols") - ids(m["main"], "symbols") == {
        "fn:app.attendance.geo.haversine_meters", "fn:app.attendance.service._assert_inside_geofence"}
    assert ids(m["feature/geofence"], "constants") - ids(m["main"], "constants") >= {"const:app.config.Settings.geofence_radius_meters"}
    cols = lambda f: {c["name"] for t in f["tables"] if t["table"] == "leave_requests" for c in t["columns"]}
    assert cols(m["feature/half-day-leave"]) - cols(m["main"]) == {"duration_type"}
    assert "cls:app.enums.LeaveDuration" in ids(m["feature/half-day-leave"], "symbols") - ids(m["main"], "symbols")
    reg = m["feature/regularization-api"]
    assert reg["stats"]["routes"] == 41 and reg["stats"]["tables"] == 11
    assert ids(reg, "routes") - ids(m["main"], "routes") == {
        "route:GET /api/v1/attendance/regularizations", "route:POST /api/v1/attendance/regularizations",
        "route:POST /api/v1/attendance/regularizations/{request_id}/approve",
        "route:POST /api/v1/attendance/regularizations/{request_id}/reject"}
    assert all(f["files"]["parse_errors"] == [] and f["stats"]["unresolved_items"] == 0 for f in m.values())


def test_requirement_coverage_tells_the_truth_per_branch(facts):
    st = lambda ref: {c["requirement"]: c["code_status"] for c in facts[ref]["requirement_coverage"]}
    main = st("main")
    assert all(main[f"REG-0{i}"] == "not_referenced_in_code" for i in range(1, 9))
    assert {main[i] for i in ("ATT-07", "ATT-12", "LEAVE-07")} == {"docstring_range_only"}
    assert main["LEAVE-04"] == "annotated_logic" and main["LEAVE-16"] == "annotated_logic"
    assert st("feature/geofence")["ATT-07"] == "annotated_logic"
    # half-day branch added the column/field only, the logic (LEAVE-07) does not exist there yet
    assert st("feature/half-day-leave")["LEAVE-07"] == "annotated_declaration_or_constant_only"
    assert all(st("feature/regularization-api")[f"REG-0{i}"] != "not_referenced_in_code" for i in range(1, 9))
    # Phase 1 verified by hand that every rule implemented on main has a test except ATT-11
    no_tests = set(facts["main"]["stats"]["requirements_without_tests"])
    branch_only = {"ATT-07", "ATT-12", "LEAVE-07", *[f"REG-0{i}" for i in range(1, 9)]}
    assert no_tests - branch_only == {"ATT-11"}


def test_rule_ids_found_equal_an_independent_regex_scan(facts):
    raw = set()
    for p in (HRMS / "backend" / "app").rglob("*.py"):
        raw |= {f"{a}-{b}" for a, b in re.findall(r"(?<![A-Za-z0-9])([A-Z]{2,5})-(\d{2})(?!\d)", p.read_text())}
    f = facts["main"]
    req = {r["id"] for r in f["requirements"]}
    explicit = {r["rule_id"] for r in f["rules"] if r["ref_kind"] != "doc_range"}
    assert explicit == raw & req and len(explicit) == 50


# ---------------------------------------------------------- exact content spot checks
def test_known_business_rule_is_captured_exactly(facts):
    f = facts["main"]
    v = next(x for x in f["validations"] if "LEAVE-04" in x["rule_ids"])
    assert (v["function"], v["status"], v["code"]) == ("fn:app.leave.service.apply", 422, "LIMIT_EXCEEDED")
    assert v["guard"] == "leave_type.max_consecutive_days and total_days > leave_type.max_consecutive_days"
    assert "consecutive working days" in v["message"]
    consts = {c["name"]: c.get("value") for c in f["constants"] if c["module"] == "app.leave.service"}
    assert consts["PAST_DAYS_ALLOWED"] == 7 and consts["FUTURE_DAYS_ALLOWED"] == 90 and consts["ESCALATION_AFTER_DAYS"] == 7
    assert consts["EARNED_MONTHLY_ACCRUAL"] == 1.25 and consts["MIN_SERVICE_MONTHS_FOR_EARNED"] == 6


def test_enum_values_exact_and_ordered(facts):
    e = {x["name"]: [(m["name"], m["value"]) for m in x["members"]] for x in facts["main"]["enums"]}
    assert e["LeaveCode"] == [("CASUAL", "CASUAL"), ("SICK", "SICK"), ("EARNED", "EARNED"), ("UNPAID", "UNPAID")]
    assert [n for n, _ in e["Role"]] == ["EMPLOYEE", "MANAGER", "HR", "ADMIN"]


def test_endpoint_chain_reaches_service_repository_and_tables(facts):
    f = facts["main"]
    c = f["chains"]["route:POST /api/v1/leave/requests"]
    fns = {h["function"]: h for h in c["hops"]}
    assert fns["fn:app.leave.service.apply"]["layer"] == "service" and fns["fn:app.leave.repository.add_request"]["layer"] == "repository"
    assert fns["fn:app.leave.service.apply"]["via"]["from"] == "fn:app.leave.router.apply_leave"
    assert fns["fn:app.leave.repository.add_request"]["via"]["from"] == "fn:app.leave.service.apply"
    tables = {t["table"]: t for t in c["tables"]}
    assert "constructs" in tables["leave_requests"]["access"] and "leave_balances" in tables and "audit_logs" in tables
    assert {"LEAVE-04", "LEAVE-06", "LEAVE-08", "LEAVE-09"} <= set(c["rule_ids"])
    assert all(t["confidence"] == "medium" for t in c["tables"])         # read vs write is not proven, and says so


def test_public_and_role_routes(facts):
    r = {x["id"]: x for x in facts["main"]["routes"]}
    assert not r["route:POST /api/v1/auth/login"]["auth"]["authenticated"] and not r["route:GET /api/v1/health"]["auth"]["authenticated"]
    assert r["route:POST /api/v1/leave/requests/{request_id}/approve"]["auth"]["required_role"] == "MANAGER"
    assert r["route:GET /api/v1/audit-logs"]["auth"]["required_role"] == "ADMIN"
    assert sum(not x["auth"]["authenticated"] for x in r.values()) == 2


# ---------------------------------------------------------- every cited line really says what we claim
@pytest.mark.parametrize("ref", REFS)
def test_every_piece_of_evidence_points_at_matching_source(facts, ref):
    f = facts[ref]
    repo = GitRepo(str(HRMS))
    blobs = {e.path: repo.read_blob(e.sha).decode().splitlines() for e in repo.list_files(ref) if e.path.endswith(".py")}
    line = lambda ev: blobs[ev["file"]][ev["line"] - 1]
    bad = []
    for e in f["edges"]:
        note = e["evidence"].get("note", "")
        if e["kind"] in ("calls", "instantiates", "references", "uses_enum", "references_model", "references_class", "references_schema") \
                and note and note not in " ".join(blobs[e["evidence"]["file"]][e["evidence"]["line"] - 1:e["evidence"]["end_line"]]):
            bad.append(("edge", e["src"], e["dst"], e["evidence"]))
    for r in f["rules"]:
        if r["rule_id"] not in line(r["evidence"]) and r["ref_kind"] != "doc_range" and r["kind"] == "comment":
            bad.append(("rule", r["rule_id"], r["evidence"]))
    for v in f["validations"]:
        if "raise" not in line(v["evidence"]):
            bad.append(("validation", v["id"]))
    for c in f["constants"]:
        if c["name"] not in line(c["evidence"]):
            bad.append(("constant", c["id"]))
    for r in f["routes"]:
        if not line(r["evidence"]).lstrip().startswith("@") or r["handler_name"] not in " ".join(blobs[r["evidence"]["file"]][r["evidence"]["line"] - 1:r["evidence"]["line"] + 8]):
            bad.append(("route", r["id"]))
    for t in f["tables"]:
        if "class " not in line(t["evidence"]):
            bad.append(("table", t["id"]))
    assert not bad, bad[:10]
    assert len(f["edges"]) > 400


def test_facts_contain_no_secret_values(facts):
    dump = json.dumps(facts["main"], default=str)
    assert "BEGIN PRIVATE KEY" not in dump and not re.search(r"AKIA[0-9A-Z]{16}", dump)


# ---------------------------------------------------------- CLI
def test_cli_summary_explain_and_openapi_crosscheck(oracle, tmp_path, capsys):
    openapi = tmp_path / "openapi.json"
    openapi.write_text(json.dumps(oracle["main"]["openapi"]))
    out = tmp_path / "facts.json"
    assert main([str(HRMS), "--ref", "main", "--no-audit", "--out", str(out), "--openapi", str(openapi)]) == 0
    printed = capsys.readouterr().out
    assert "routes 37" in printed and "OpenAPI cross-check: OK  (37 routes compared)" in printed
    assert json.loads(out.read_text())["stats"]["routes"] == 37
    assert main([str(HRMS), "--ref", "main", "--no-audit", "--route", "POST /api/v1/leave/requests"]) == 0
    explained = capsys.readouterr().out
    assert "fn:app.leave.service.apply [service]" in explained and "leave_requests (constructs" in explained
    assert main([str(HRMS), "--ref", "main", "--no-audit", "--route", "GET /nope"]) == 1
    assert main([str(HRMS), "--ref", "does-not-exist", "--no-audit"]) == 2
