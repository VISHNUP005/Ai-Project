import os

# Must be set before the app is imported: fast hashing, throw-away DB, no scheduler.
os.environ["HRMS_BCRYPT_ROUNDS"] = "4"
os.environ["HRMS_DATABASE_URL"] = "sqlite:///:memory:"
os.environ["HRMS_JWT_SECRET"] = "test-secret-not-for-production-32-bytes-min"
os.environ["HRMS_ENABLE_SCHEDULER"] = "0"

from datetime import date  # noqa: E402
from types import SimpleNamespace  # noqa: E402

import pytest  # noqa: E402
from fastapi.testclient import TestClient  # noqa: E402
from sqlalchemy import create_engine, event  # noqa: E402
from sqlalchemy.orm import sessionmaker  # noqa: E402
from sqlalchemy.pool import StaticPool  # noqa: E402

import app.models  # noqa: E402,F401
from app import clock  # noqa: E402
from app.config import settings  # noqa: E402
from app.database import Base, get_db  # noqa: E402
from app.enums import Role  # noqa: E402
from app.leave import service as leave_service  # noqa: E402
from app.main import app  # noqa: E402
from tests import helpers  # noqa: E402


@pytest.fixture()
def db():
    engine = create_engine("sqlite://", connect_args={"check_same_thread": False}, poolclass=StaticPool)

    @event.listens_for(engine, "connect")
    def _fk(conn, _):
        conn.execute("PRAGMA foreign_keys=ON")

    Base.metadata.create_all(engine)
    session = sessionmaker(bind=engine, autoflush=False, expire_on_commit=False)()
    leave_service.ensure_leave_types(session)
    yield session
    session.close()
    engine.dispose()


@pytest.fixture()
def client(db):
    def _override():
        yield db

    app.dependency_overrides[get_db] = _override
    helpers.at("2026-12-16", "09:30")                       # Wednesday, working day
    # Tests move the frozen clock by hours; keep tokens valid unless a test checks expiry (AUTH-02).
    default_minutes, settings.token_minutes = settings.token_minutes, 60 * 24 * 30
    yield TestClient(app)
    settings.token_minutes = default_minutes
    app.dependency_overrides.clear()
    clock.set_now(None)
    settings.approved_working_days.clear()


@pytest.fixture()
def world(db, client):
    """admin (no manager) <- manager <- emp, emp2 ; hr and loner have no manager."""
    dept = helpers.make_department(db, "Engineering")
    w = SimpleNamespace(dept=dept)
    w.admin = helpers.make_employee(db, "admin@example.com", Role.ADMIN, dept=dept)
    w.hr = helpers.make_employee(db, "hr@example.com", Role.HR, dept=dept)
    w.manager = helpers.make_employee(db, "manager@example.com", Role.MANAGER, dept=dept, manager=w.admin)
    w.emp = helpers.make_employee(db, "emp@example.com", Role.EMPLOYEE, dept=dept, manager=w.manager)
    w.emp2 = helpers.make_employee(db, "emp2@example.com", Role.EMPLOYEE, dept=dept, manager=w.manager)
    w.loner = helpers.make_employee(db, "loner@example.com", Role.EMPLOYEE, dept=dept)
    w.h = lambda employee: helpers.auth(client, employee)   # noqa: E731  auth headers for an employee
    return w
