import pytest

from app.config import settings
from tests.helpers import PASSWORD, at

API = "/api/v1"


def login(client, email, password=PASSWORD):
    return client.post(f"{API}/auth/login", json={"email": email, "password": password})


def test_AUTH_01_02_login_returns_token_and_expiry(client, world, monkeypatch):
    monkeypatch.setattr(settings, "token_minutes", 60)
    body = login(client, "emp@example.com").json()
    assert body["token_type"] == "bearer"
    assert body["expires_in"] == 3600
    assert body["role"] == "EMPLOYEE"
    assert body["employee_id"] == world.emp.id


def test_AUTH_01_password_never_returned(client, world):
    me = client.get(f"{API}/auth/me", headers=world.h(world.emp))
    assert me.status_code == 200
    assert "password" not in me.text.lower()


def test_AUTH_01_wrong_password_and_unknown_user_look_the_same(client, world):
    wrong = login(client, "emp@example.com", "nope-nope")
    unknown = login(client, "ghost@example.com")
    assert wrong.status_code == unknown.status_code == 401
    assert wrong.json()["code"] == unknown.json()["code"] == "UNAUTHENTICATED"
    assert wrong.json()["message"] == unknown.json()["message"]


def test_AUTH_02_token_expires_after_60_minutes(client, world, monkeypatch):
    monkeypatch.setattr(settings, "token_minutes", 60)
    headers = world.h(world.emp)
    assert client.get(f"{API}/auth/me", headers=headers).status_code == 200
    at("2026-12-16", "10:29")
    assert client.get(f"{API}/auth/me", headers=headers).status_code == 200
    at("2026-12-16", "10:31")
    assert client.get(f"{API}/auth/me", headers=headers).status_code == 401


def test_AUTH_03_five_failures_lock_for_15_minutes(client, world):
    for _ in range(5):
        assert login(client, "emp@example.com", "bad-password").json()["code"] == "UNAUTHENTICATED"
    locked = login(client, "emp@example.com")                     # correct password, still locked
    assert locked.status_code == 401 and locked.json()["code"] == "ACCOUNT_LOCKED"
    at("2026-12-16", "09:44")
    assert login(client, "emp@example.com").json()["code"] == "ACCOUNT_LOCKED"
    at("2026-12-16", "09:46")
    assert login(client, "emp@example.com").status_code == 200


def test_AUTH_03_successful_login_resets_failure_counter(client, world):
    for _ in range(4):
        login(client, "emp@example.com", "bad-password")
    assert login(client, "emp@example.com").status_code == 200
    for _ in range(4):
        login(client, "emp@example.com", "bad-password")
    assert login(client, "emp@example.com").status_code == 200   # would be locked if counter had not reset


@pytest.mark.parametrize("method,path", [
    ("GET", "/auth/me"), ("GET", "/employees"), ("GET", "/attendance/today"), ("GET", "/leave/types"),
    ("GET", "/holidays"), ("GET", "/departments"), ("GET", "/reports/leave-balances"),
    ("GET", "/audit-logs"), ("GET", "/payroll/payslips/1?month=2026-12"), ("POST", "/attendance/check-in")])
def test_AUTH_04_endpoints_require_token(client, method, path):
    response = client.request(method, f"{API}{path}")
    assert response.status_code == 401
    assert response.json()["code"] == "UNAUTHENTICATED"


def test_AUTH_04_health_and_login_are_public(client, world):
    assert client.get(f"{API}/health").json() == {"status": "ok"}
    assert login(client, "emp@example.com").status_code == 200


def test_AUTH_04_garbage_token_rejected(client):
    response = client.get(f"{API}/auth/me", headers={"Authorization": "Bearer not.a.token"})
    assert response.status_code == 401


@pytest.mark.parametrize("who,method,path,body", [
    ("emp", "GET", "/employees", None),
    ("emp", "POST", "/holidays", {"holiday_date": "2026-12-25", "name": "X", "type": "PUBLIC"}),
    ("manager", "GET", "/reports/leave-balances", None),
    ("manager", "GET", "/attendance", None),
    ("hr", "GET", "/audit-logs", None),
    ("hr", "POST", "/employees/1/role", {"role": "HR"}),
    ("emp", "GET", "/leave/requests/team", None),
])
def test_AUTH_05_role_checks_enforced_server_side(client, world, who, method, path, body):
    response = client.request(method, f"{API}{path}", json=body, headers=world.h(getattr(world, who)))
    assert response.status_code == 403
    assert response.json()["code"] == "FORBIDDEN"


def test_AUTH_06_deactivated_user_cannot_login_and_token_dies(client, world, db):
    headers = world.h(world.emp)
    world.emp.user.is_active = False
    db.commit()
    assert login(client, "emp@example.com").json()["code"] == "UNAUTHENTICATED"
    assert client.get(f"{API}/auth/me", headers=headers).status_code == 401


def test_change_password_flow(client, world):
    headers = world.h(world.emp)
    assert client.post(f"{API}/auth/change-password", headers=headers,
                       json={"old_password": "wrong-old", "new_password": "NewPassw0rd!"}).status_code == 422
    assert client.post(f"{API}/auth/change-password", headers=headers,
                       json={"old_password": PASSWORD, "new_password": "short"}).status_code == 422
    assert client.post(f"{API}/auth/change-password", headers=headers,
                       json={"old_password": PASSWORD, "new_password": "NewPassw0rd!"}).status_code == 204
    assert login(client, "emp@example.com").status_code == 401
    assert login(client, "emp@example.com", "NewPassw0rd!").status_code == 200
