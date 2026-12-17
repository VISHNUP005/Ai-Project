import pytest

from tests.helpers import PASSWORD

API = "/api/v1"


def new_employee(world, **over):
    body = {"first_name": "Nina", "last_name": "Rao", "email": "nina@example.com", "department_id": world.dept.id,
            "designation": "Engineer", "date_of_joining": "2026-01-05", "initial_password": PASSWORD}
    body.update(over)
    return body


def create(client, headers, body):
    return client.post(f"{API}/employees", json=body, headers=headers)


def test_EMP_01_employee_codes_are_sequential(client, world):
    first = create(client, world.h(world.hr), new_employee(world)).json()
    second = create(client, world.h(world.hr), new_employee(world, email="b@example.com")).json()
    assert first["employee_code"] == "EMP0007"          # six fixture employees exist
    assert second["employee_code"] == "EMP0008"


def test_EMP_02_email_must_be_unique(client, world):
    assert create(client, world.h(world.hr), new_employee(world)).status_code == 201
    dup = create(client, world.h(world.hr), new_employee(world, email="NINA@example.com"))
    assert dup.status_code == 409 and dup.json()["code"] == "DUPLICATE"
    clash = create(client, world.h(world.hr), new_employee(world, email="emp@example.com"))
    assert clash.status_code == 409


def test_EMP_03_department_must_exist_and_manager_is_valid(client, world):
    assert create(client, world.h(world.hr), new_employee(world, department_id=9999)).status_code == 422
    assert create(client, world.h(world.hr), new_employee(world, manager_id=9999)).status_code == 422
    ok = create(client, world.h(world.hr), new_employee(world, manager_id=world.manager.id))
    assert ok.status_code == 201 and ok.json()["manager_id"] == world.manager.id


def test_EMP_04_not_own_manager_and_no_cycles(client, world):
    headers = world.h(world.hr)
    own = client.put(f"{API}/employees/{world.emp.id}", json={"manager_id": world.emp.id}, headers=headers)
    assert own.status_code == 422
    # admin <- manager <- emp : making admin report to emp would create a cycle
    cycle = client.put(f"{API}/employees/{world.admin.id}", json={"manager_id": world.emp.id}, headers=headers)
    assert cycle.status_code == 422 and "cycle" in cycle.json()["message"]
    assert client.put(f"{API}/employees/{world.emp.id}", json={"manager_id": world.hr.id},
                      headers=headers).status_code == 200


def test_EMP_05_joining_date_cannot_be_in_future(client, world):
    response = create(client, world.h(world.hr), new_employee(world, date_of_joining="2026-12-17"))
    assert response.status_code == 422
    assert create(client, world.h(world.hr), new_employee(world, date_of_joining="2026-12-16")).status_code == 201


def test_EMP_06_terminate_never_deletes(client, world, db):
    headers = world.h(world.hr)
    response = client.post(f"{API}/employees/{world.emp.id}/terminate", headers=headers)
    body = response.json()
    assert response.status_code == 200 and body["status"] == "TERMINATED" and body["is_active"] is False
    assert client.get(f"{API}/employees/{world.emp.id}", headers=headers).status_code == 200   # still exists
    assert client.post(f"{API}/employees/{world.emp.id}/terminate", headers=headers).status_code == 409
    login = client.post(f"{API}/auth/login", json={"email": "emp@example.com", "password": PASSWORD})
    assert login.status_code == 401


def test_EMP_06_cannot_terminate_through_update(client, world):
    response = client.put(f"{API}/employees/{world.emp.id}", json={"status": "TERMINATED"},
                          headers=world.h(world.hr))
    assert response.status_code == 422


def test_EMP_07_department_with_active_employees_cannot_be_deleted(client, world):
    headers = world.h(world.hr)
    blocked = client.delete(f"{API}/departments/{world.dept.id}", headers=headers)
    assert blocked.status_code == 409 and blocked.json()["code"] == "INVALID_STATE"
    empty = client.post(f"{API}/departments", json={"name": "Sales"}, headers=headers).json()
    assert client.delete(f"{API}/departments/{empty['id']}", headers=headers).status_code == 204


def test_department_names_are_unique(client, world):
    headers = world.h(world.hr)
    assert client.post(f"{API}/departments", json={"name": "engineering"}, headers=headers).status_code == 409


def test_only_admin_creates_hr_or_admin_users(client, world):
    body = new_employee(world, role="HR")
    assert create(client, world.h(world.hr), body).status_code == 403
    assert create(client, world.h(world.admin), body).status_code == 201


def test_admin_changes_roles_and_cannot_change_own(client, world):
    headers = world.h(world.admin)
    changed = client.post(f"{API}/employees/{world.emp.id}/role", json={"role": "MANAGER"}, headers=headers)
    assert changed.status_code == 200 and changed.json()["role"] == "MANAGER"
    own = client.post(f"{API}/employees/{world.admin.id}/role", json={"role": "EMPLOYEE"}, headers=headers)
    assert own.status_code == 409


def test_visibility_rules(client, world):
    assert client.get(f"{API}/employees/{world.emp.id}", headers=world.h(world.emp)).status_code == 200
    assert client.get(f"{API}/employees/{world.emp2.id}", headers=world.h(world.emp)).status_code == 403
    assert client.get(f"{API}/employees/{world.emp.id}", headers=world.h(world.manager)).status_code == 200
    assert client.get(f"{API}/employees/{world.emp.id}", headers=world.h(world.hr)).status_code == 200
    assert client.get(f"{API}/employees/9999", headers=world.h(world.hr)).status_code == 404


def test_list_scope_manager_sees_team_hr_sees_all(client, world):
    team = client.get(f"{API}/employees", headers=world.h(world.manager)).json()
    assert sorted(e["email"] for e in team["items"]) == ["emp2@example.com", "emp@example.com"]
    everyone = client.get(f"{API}/employees", headers=world.h(world.hr)).json()
    assert everyone["total"] == 6


def test_list_filters_and_search(client, world):
    headers = world.h(world.hr)
    assert client.get(f"{API}/employees?q=loner", headers=headers).json()["total"] == 1
    assert client.get(f"{API}/employees?status=TERMINATED", headers=headers).json()["total"] == 0
    assert client.get(f"{API}/employees?department_id={world.dept.id}", headers=headers).json()["total"] == 6


def test_direct_reports_endpoint(client, world):
    reports = client.get(f"{API}/employees/{world.manager.id}/reports", headers=world.h(world.manager))
    assert [e["email"] for e in reports.json()] == ["emp@example.com", "emp2@example.com"]
    other = client.get(f"{API}/employees/{world.admin.id}/reports", headers=world.h(world.manager))
    assert other.status_code == 403


@pytest.mark.parametrize("query,status", [("page_size=100", 200), ("page_size=101", 422), ("page=0", 422)])
def test_GEN_03_pagination_limits(client, world, query, status):
    assert client.get(f"{API}/employees?{query}", headers=world.h(world.hr)).status_code == status


def test_GEN_03_pagination_defaults(client, world):
    body = client.get(f"{API}/employees", headers=world.h(world.hr)).json()
    assert body["page"] == 1 and body["page_size"] == 20
    paged = client.get(f"{API}/employees?page=2&page_size=4", headers=world.h(world.hr)).json()
    assert len(paged["items"]) == 2 and paged["total"] == 6
