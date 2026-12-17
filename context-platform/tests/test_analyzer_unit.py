"""Analyzer behaviour on small synthetic apps. The apps import fastapi/pydantic/sqlalchemy, which are NOT
installed in the platform venv: that is intentional, the analyzer must never import or run repo code."""
import json
from pathlib import Path

import pytest

from engine.analyze import analyze_repo

APP = {
    "app/__init__.py": "",
    "app/enums.py": "from enum import Enum\n\n\nclass Role(str, Enum):\n    ADMIN = 'ADMIN'\n    USER = 'USER'\n",
    "app/deps.py": '''
from typing import Annotated
from fastapi import Depends
from fastapi.security import HTTPBearer
from app.enums import Role

_bearer = HTTPBearer(auto_error=False)


def get_user(creds=Depends(_bearer)):
    return creds


def require(minimum):
    def _check(user=Depends(get_user)):
        return user
    return _check


User = Annotated[dict, Depends(get_user)]
AdminOnly = Annotated[dict, Depends(require(Role.ADMIN))]
''',
    "app/items.py": '''
from fastapi import APIRouter, Query
from pydantic import BaseModel, Field
from app.deps import User, AdminOnly

router = APIRouter(prefix="/items", tags=["items"])


class ItemIn(BaseModel):
    name: str = Field(min_length=1, max_length=20)
    note: str | None = None
    tags: list[str] = Field(default_factory=list)


@router.get("/{item_id}")
def get_item(item_id: int, user: User, verbose: bool = False, since: str | None = Query(None, alias="from")):
    pass


@router.post("", status_code=201, response_model=ItemIn)
def create(data: ItemIn, user: User):
    pass


@router.put("/{item_id}")
def update(item_id: int, admin: AdminOnly, data: ItemIn | None = None):
    pass


@router.get("/public/ping")
def ping():
    pass
''',
    "app/admin.py": '''
from fastapi import APIRouter
router = APIRouter(prefix="/admin")


@router.get("/stats")
def stats():
    pass
''',
    "app/orphan.py": 'from fastapi import APIRouter\nrouter = APIRouter(prefix="/orphan")\n\n\n@router.get("/x")\ndef x():\n    pass\n',
    "app/dyn.py": 'from fastapi import APIRouter\nfrom app.enums import compute\nPREFIX = compute()\nrouter = APIRouter(prefix=PREFIX)\n\n\n@router.get("/y")\ndef y():\n    pass\n',
    "app/main.py": '''
from fastapi import APIRouter, FastAPI
from app.items import router as items_router
from app import admin, dyn


def create():
    application = FastAPI()
    api = APIRouter(prefix="/api")
    for r in (items_router, admin.router):
        api.include_router(r, prefix="/v2")
    api.include_router(dyn.router)
    application.include_router(api)
    return application


app = create()
''',
}


def run(make_repo, files, audit=None):
    repo = make_repo(files)
    return analyze_repo(str(repo), "main", audit)


@pytest.fixture(scope="module")
def facts(tmp_path_factory):
    from tests.conftest import git
    root = tmp_path_factory.mktemp("synthetic")
    repo = root / "r"
    repo.mkdir()
    git(repo, "init", "-b", "main")
    for rel, content in APP.items():
        p = repo / rel
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_text(content)
    git(repo, "add", "-A"); git(repo, "commit", "-m", "x")
    return analyze_repo(str(repo), "main")


def route(facts, method, path):
    return next(r for r in facts["routes"] if r["method"] == method and r["path"] == path)


def test_prefix_resolved_through_nested_include_in_a_loop(facts):
    paths = {(r["method"], r["path"]) for r in facts["routes"]}
    assert ("GET", "/api/v2/items/{item_id}") in paths and ("POST", "/api/v2/items") in paths
    assert ("GET", "/api/v2/admin/stats") in paths           # admin.router resolved via module attribute in the loop
    assert route(facts, "GET", "/api/v2/items/{item_id}")["confidence"] == "high"


def test_parameters_aliases_and_defaults(facts):
    ps = {p["public_name"]: p for p in route(facts, "GET", "/api/v2/items/{item_id}")["parameters"]}
    assert set(ps) == {"item_id", "verbose", "from"}
    assert ps["item_id"]["in"] == "path" and ps["item_id"]["required"] and ps["item_id"]["type"] == "int"
    assert ps["verbose"]["required"] is False and ps["verbose"]["default"] == "False"
    assert ps["from"]["name"] == "since" and ps["from"]["required"] is False


def test_body_required_vs_optional_and_status_code(facts):
    create, update = route(facts, "POST", "/api/v2/items"), route(facts, "PUT", "/api/v2/items/{item_id}")
    assert create["status_code_effective"] == 201 and create["request_body"][0]["required"] is True
    assert create["request_body"][0]["schema"] == "cls:app.items.ItemIn"
    assert update["request_body"][0]["required"] is False
    assert update["status_code_effective"] == 200 and update["status_code_basis"] == "FastAPI default"


def test_auth_from_annotated_alias_and_role_factory(facts):
    assert route(facts, "GET", "/api/v2/items/public/ping")["auth"]["authenticated"] is False
    g = route(facts, "GET", "/api/v2/items/{item_id}")["auth"]
    assert g["authenticated"] and g["required_role"] is None and g["security_schemes"] == ["HTTPBearer"]
    u = route(facts, "PUT", "/api/v2/items/{item_id}")["auth"]
    assert u["authenticated"] and u["required_role"] == "ADMIN" and "convention" in u["role_basis"]
    assert not [p for p in route(facts, "PUT", "/api/v2/items/{item_id}")["parameters"] if p["name"] == "minimum"]  # factory args are not request params


def test_unmounted_router_is_flagged_not_hidden(facts):
    r = route(facts, "GET", "/orphan/x")
    assert r["mounted"] is False and r["confidence"] != "high"
    assert any(u["what"] == "router_not_mounted" and u["route"] == r["id"] for u in facts["unresolved"]["items"])


def test_dynamic_prefix_is_marked_not_guessed(facts):
    r = next(x for x in facts["routes"] if x["handler_name"] == "y")
    assert "«?»" in r["path"] and r["confidence"] == "low"
    assert any(u["what"] == "dynamic_path_part" for u in facts["unresolved"]["items"])


def test_schema_fields_exact(facts):
    s = next(x for x in facts["schemas"] if x["name"] == "ItemIn")
    f = {x["name"]: x for x in s["fields"]}
    assert f["name"]["required"] and f["name"]["constraints"] == {"min_length": "1", "max_length": "20"}
    assert f["note"]["required"] is False and f["note"]["nullable"] and f["note"]["default"] == "None"
    assert f["tags"]["default"] == "<factory list>" and f["tags"]["required"] is False


def test_enum_values_exact(facts):
    e = next(x for x in facts["enums"] if x["name"] == "Role")
    assert [(m["name"], m["value"]) for m in e["members"]] == [("ADMIN", "ADMIN"), ("USER", "USER")]


def test_repo_code_is_never_executed(make_repo, tmp_path):
    marker = tmp_path / "EXECUTED"
    repo = make_repo({"app/__init__.py": "", "app/boom.py": f"open({str(marker)!r}, 'w').write('x')\nraise SystemExit(3)\n",
                      "app/ok.py": "def f():\n    return 1\n"})
    f = analyze_repo(str(repo), "main")
    assert not marker.exists() and "app" not in __import__("sys").modules
    assert {s["name"] for s in f["symbols"]} >= {"f"}


# ---------------------------------------------------------------- rules, raises, constants
RULES_REPO = {
    "REQUIREMENTS.md": "# Reqs\n\n## Items\n\n| ID | Rule |\n|---|---|\n| ITEM-01 | Name is required |\n| ITEM-02 | Max 5 items |\n"
                       "| ITEM-03 | Items need an owner |\n| ITEM-04 | Never implemented |\n",
    "app/__init__.py": "",
    "app/errors.py": "class AppError(Exception):\n    def __init__(self, status_code, code, message, details=None):\n        pass\n",
    "app/service.py": '''"""Items (ITEM-01 .. ITEM-03)."""
from app.errors import AppError

MAX_ITEMS = 5  # ITEM-02
GREETING = "hi"


def add(items, name):
    if not name:  # ITEM-01
        raise AppError(422, "VALIDATION_ERROR", "Name is required")
    # ITEM-02
    if len(items) >= MAX_ITEMS:
        raise AppError(409, "LIMIT_EXCEEDED", f"At most {MAX_ITEMS} items", {"max": MAX_ITEMS})
    if name == "x":
        raise ValueError("no x")
    return items + [name]


def owner(item):
    """ITEM-03: needs an owner."""
    raise NotImplementedError  # ITEM-04
''',
}


@pytest.fixture(scope="module")
def rfacts(tmp_path_factory):
    from tests.conftest import git
    repo = tmp_path_factory.mktemp("rules") / "r"
    repo.mkdir()
    git(repo, "init", "-b", "main")
    for rel, content in RULES_REPO.items():
        p = repo / rel
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_text(content)
    git(repo, "add", "-A"); git(repo, "commit", "-m", "x")
    return analyze_repo(str(repo), "main")


def test_raise_maps_positional_args_using_the_exception_signature(rfacts):
    v = next(x for x in rfacts["validations"] if x["code"] == "LIMIT_EXCEEDED")
    assert (v["status"], v["code"], v["guard"]) == (409, "LIMIT_EXCEEDED", "len(items) >= MAX_ITEMS")
    assert v["message"].startswith("f'At most") and v["args"]["details"]["source"] == "{'max': MAX_ITEMS}"
    assert v["function"] == "fn:app.service.add" and v["exception_ref"] == "cls:app.errors.AppError"


def test_own_line_comment_links_to_the_next_statement_with_lower_confidence(rfacts):
    own = next(r for r in rfacts["rules"] if r["rule_id"] == "ITEM-02" and r["kind"] == "comment" and r["function"])
    trailing = next(r for r in rfacts["rules"] if r["rule_id"] == "ITEM-01" and r["kind"] == "comment")
    assert (own["confidence"], trailing["confidence"]) == ("medium", "high")
    assert own["anchor"]["condition"] == "len(items) >= MAX_ITEMS" and own["anchor"]["effects"][0]["code"] == "LIMIT_EXCEEDED"
    assert trailing["anchor"]["type"] == "if_condition" and trailing["anchor"]["effects"][0]["status"] == 422


def test_validation_rule_ids_come_from_guard_header_comment(rfacts):
    ids = {x["code"] if "code" in x else x["exception"]: x["rule_ids"] for x in rfacts["validations"]}
    assert ids["VALIDATION_ERROR"] == ["ITEM-01"] and ids["LIMIT_EXCEEDED"] == ["ITEM-02"]
    links = next(x for x in rfacts["validations"] if x.get("code") == "LIMIT_EXCEEDED")["rule_id_links"]
    line = RULES_REPO["app/service.py"].splitlines().index("    # ITEM-02") + 1
    assert links == [{"id": "ITEM-02", "line": line, "placement": "above"}]
    assert ids["ValueError"] == []          # a validation nobody annotated is reported as such
    assert rfacts["stats"]["validations_without_rule_id"] >= 1


def test_constants_carry_value_and_rule_id(rfacts):
    c = {x["name"]: x for x in rfacts["constants"]}
    assert c["MAX_ITEMS"]["value"] == 5 and c["MAX_ITEMS"]["rule_ids"] == ["ITEM-02"] and "GREETING" in c


def test_coverage_statuses_are_honest(rfacts):
    st = {c["requirement"]: c["code_status"] for c in rfacts["requirement_coverage"]}
    assert st["ITEM-01"] == "annotated_logic" and st["ITEM-02"] == "annotated_logic"
    assert st["ITEM-03"] == "mentioned_in_docstring_only"          # function docstring only, no code anchor
    assert st["ITEM-04"] == "annotated_stub_only"                    # the only annotated code raises NotImplementedError
    assert rfacts["unknown_rule_ids_in_code"] == []


def test_unknown_id_prefix_and_non_ids_are_handled(make_repo):
    f = run(make_repo, {"REQUIREMENTS.md": "| ITEM-01 | a |\n", "app/__init__.py": "",
                        "app/a.py": "# UTF-8 is fine, ITEM-77 does not exist\nX = 1  # ITEM-01\n"})
    assert f["unknown_rule_ids_in_code"] == ["ITEM-77"]           # typo'd ID is surfaced
    assert all(r["rule_id"] != "UTF-08" for r in f["rules"])        # "UTF-8" is not a rule ID


# ------------------------------------------------------------------- calls
CALLS = {
    "app/__init__.py": "",
    "app/repo.py": "def get(db, i):\n    return db.get(i)\n",
    "app/svc.py": '''
import json
from app import repo
from app.repo import get as fetch


class Svc:
    def helper(self):
        return 1

    def run(self, db):
        self.helper()
        repo.get(db, 1)
        fetch(db, 2)
        x = Other()
        x.method()
        json.dumps({})
        len([])
        db.add(1)
        return missing_name()


class Other:
    def method(self):
        pass
''',
}


def test_edges_only_for_proven_targets(make_repo):
    f = run(make_repo, CALLS)
    edges = {(e["src"], e["dst"], e["kind"]) for e in f["edges"]}
    run_id = "fn:app.svc.Svc.run"
    assert (run_id, "fn:app.svc.Svc.helper", "calls") in edges              # self.method
    assert (run_id, "fn:app.repo.get", "calls") in edges                    # module alias + from-import alias
    assert (run_id, "cls:app.svc.Other", "instantiates") in edges
    assert not [e for e in edges if e[0] == run_id and e[1].endswith(".method")]   # call on a local variable: not guessed
    st = f["unresolved"]["call_stats_per_function"][run_id]
    assert st["external"] == 1 and st["builtin"] == 1 and st["dynamic"] >= 2 and st["unknown"] == 1
    assert len([e for e in f["edges"] if e["src"] == run_id and e["dst"] == "fn:app.repo.get"]) == 2


# ---------------------------------------------------------------- safety integration
def test_blocked_excluded_and_non_app_files_are_not_analysed(make_repo):
    aws = "AKIA" + "IOSFODNN7" + "EXAMPLE"
    f = run(make_repo, {
        "app/__init__.py": "", "app/ok.py": "def ok():\n    pass\n",
        "app/leaky.py": f"KEY = '{aws}'\ndef leaky():\n    pass\n",
        "app/user.g.dart": "x", "build/gen.py": "def gen():\n    pass\n",
        "tests/test_a.py": "def test_a():\n    pass\n", "alembic/versions/001_x.py": "revision = '001'\n",
        "app/broken.py": "def (:\n"})
    names = {s["name"] for s in f["symbols"]}
    assert "ok" in names and "leaky" not in names and "gen" not in names and "test_a" not in names
    sk = f["files"]["skipped"]
    assert "app/leaky.py" in sk["blocked:secret"] and "build/gen.py" in sk["excluded:excluded_dir"]
    assert "tests/test_a.py" in sk["role:test"] and "alembic/versions/001_x.py" in sk["role:migration"]
    assert [e["file"] for e in f["files"]["parse_errors"]] == ["app/broken.py"]       # reported, rest still analysed
    assert aws not in json.dumps(f, default=str)


def test_redacted_values_never_reach_the_facts(make_repo):
    pwd = "Tr0ub4dor&3xyz"
    f = run(make_repo, {"app/__init__.py": "", "app/cfg.py": f"DB_PASSWORD = '{pwd}'\nRETRIES = 3\n"})
    c = {x["name"]: x for x in f["constants"]}
    assert c["RETRIES"]["value"] == 3 and "[REDACTED]" in c["DB_PASSWORD"]["value_source"]
    assert pwd not in json.dumps(f, default=str)


def test_output_is_deterministic(make_repo):
    repo = make_repo(APP | RULES_REPO)
    a, b = analyze_repo(str(repo), "main"), analyze_repo(str(repo), "main")
    for d in (a, b):
        d["meta"].pop("scan_run_id", None)
    assert json.dumps(a, default=str) == json.dumps(b, default=str)


def test_analysis_is_audited(make_repo, audit):
    import psycopg
    from engine.config import pg_connect_args
    repo = make_repo({"app/__init__.py": "", "app/a.py": "def a():\n    pass\n", ".env": "K=v"})
    analyze_repo(str(repo), "main", audit)
    with psycopg.connect(**pg_connect_args()) as c:
        reads = [p for (p,) in c.execute(f"select path from {audit.schema}.repo_access_log where action='read_blob'")]
    assert sorted(reads) == ["app/__init__.py", "app/a.py"]      # .env (excluded by name) was never read


def test_repo_without_python_is_handled(make_repo):
    f = run(make_repo, {"lib/main.dart": "void main() {}", "README.md": "# hi"})
    s = f["stats"]
    assert (s["modules"], s["routes"], s["tables"], s["validations"]) == (0, 0, 0, 0) and f["routes"] == []
