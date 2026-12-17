import subprocess
from pathlib import Path
import uuid
from pathlib import Path

import psycopg
import pytest

from engine.audit import AuditLog, AuditUnavailable
from engine.config import pg_connect_args

HRMS = Path(__file__).resolve().parents[2] / "hrms"


def git(repo: Path, *args: str) -> str:
    return subprocess.run(["git", "-C", str(repo), "-c", "user.name=t", "-c", "user.email=t@example.com",
                           "-c", "commit.gpgsign=false", *args],
                          check=True, capture_output=True, text=True).stdout


@pytest.fixture
def make_repo(tmp_path):
    """Build a throw-away git repo: make_repo({"path": "content" | bytes}) -> Path (committed on main)."""
    def _make(files: dict, name: str = "repo") -> Path:
        repo = tmp_path / name
        repo.mkdir()
        git(repo, "init", "-b", "main")
        for rel, content in files.items():
            p = repo / rel
            p.parent.mkdir(parents=True, exist_ok=True)
            p.write_bytes(content if isinstance(content, bytes) else content.encode())
        git(repo, "add", "-A", "-f")
        git(repo, "commit", "-m", "init")
        return repo
    return _make


@pytest.fixture
def audit():
    """AuditLog on a unique throw-away schema, dropped afterwards."""
    schema = "audit_t_" + uuid.uuid4().hex[:10]
    log = AuditLog(schema=schema)
    try:
        log.init_schema()
    except AuditUnavailable:
        pytest.skip("postgres not running")
    yield log
    with psycopg.connect(**pg_connect_args()) as c:
        c.execute(f"DROP SCHEMA {schema} CASCADE")


@pytest.fixture
def graph():
    """GraphStore on a unique throw-away schema, dropped afterwards."""
    from engine.graph.store import GraphStore
    schema = "graph_t_" + uuid.uuid4().hex[:10]
    store = GraphStore(schema=schema)
    try:
        store.init_schema()
    except AuditUnavailable:
        pytest.skip("postgres not running")
    yield store
    with psycopg.connect(**pg_connect_args()) as c:
        c.execute(f"DROP SCHEMA {schema} CASCADE")


@pytest.fixture(scope="session")
def oracle_main(tmp_path_factory):
    """OpenAPI exported by running the HRMS main app in its own venv (test-only ground truth)."""
    import json
    import subprocess
    from engine.gitread import GitRepo
    py = HRMS / "backend" / ".venv" / "bin" / "python"
    if not ((HRMS / ".git").exists() and py.exists()):
        pytest.skip("hrms repo or venv missing")
    repo = GitRepo(str(HRMS))
    tree = tmp_path_factory.mktemp("oracle_tree")
    for e in repo.list_files("main"):
        if e.path.startswith("backend/") and e.path.endswith(".py") and not e.is_symlink:
            dest = tree / e.path
            dest.parent.mkdir(parents=True, exist_ok=True)
            dest.write_bytes(repo.read_blob(e.sha))
    run = subprocess.run([str(py), str(Path(__file__).parent / "oracle" / "hrms_oracle.py")], cwd=tree / "backend",
                         capture_output=True, text=True, timeout=120)
    assert run.returncode == 0, run.stderr[-500:]
    return json.loads(run.stdout)
