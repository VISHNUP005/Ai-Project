"""Regularization (REG-01..REG-08). The API contract and table exist; the service is not implemented
yet and answers 501. The tests pin the contract so the implementation can be added against it."""
import pytest

API = "/api/v1/attendance/regularizations"
BODY = {"work_date": "2026-12-15", "requested_check_in": "2026-12-15T04:00:00Z",
        "requested_check_out": "2026-12-15T13:00:00Z", "reason": "Forgot to check out yesterday"}


def test_contract_is_published_in_openapi(client):
    spec = client.get("/openapi.json").json()
    assert set(spec["paths"][ "/api/v1/attendance/regularizations"]) == {"post", "get"}
    assert "post" in spec["paths"]["/api/v1/attendance/regularizations/{request_id}/approve"]
    assert "post" in spec["paths"]["/api/v1/attendance/regularizations/{request_id}/reject"]
    create = spec["components"]["schemas"]["RegularizationCreate"]
    assert set(create["required"]) == {"work_date", "requested_check_in", "requested_check_out", "reason"}
    assert create["properties"]["reason"]["minLength"] == 10 and create["properties"]["reason"]["maxLength"] == 500


def test_REG_01_reason_length_is_validated_by_the_contract(client, world):
    response = client.post(API, json={**BODY, "reason": "too short"}, headers=world.h(world.emp))
    assert response.status_code == 422 and response.json()["code"] == "VALIDATION_ERROR"


def test_REG_08_reject_requires_a_remark_in_the_contract(client, world):
    assert client.post(f"{API}/1/reject", json={}, headers=world.h(world.manager)).status_code == 422


def test_endpoints_require_the_documented_roles(client, world):
    assert client.post(API, json=BODY).status_code == 401
    assert client.post(f"{API}/1/approve", json={}, headers=world.h(world.emp)).status_code == 403


@pytest.mark.parametrize("method,path,who,body", [
    ("post", API, "emp", BODY),
    ("get", API, "emp", None),
    ("post", f"{API}/1/approve", "manager", {"remark": "ok"}),
    ("post", f"{API}/1/reject", "manager", {"remark": "no"}),
])
def test_service_is_not_implemented_yet(client, world, method, path, who, body):
    response = getattr(client, method)(path, headers=world.h(getattr(world, who)), **({"json": body} if body is not None else {}))
    assert response.status_code == 501
    assert response.json()["code"] == "NOT_IMPLEMENTED"
