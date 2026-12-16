"""LEAVE-07 (half-day leave). WORK IN PROGRESS: the model and API schema carry `duration_type`,
the service does not use it yet, so the behavioural tests below are expected to fail until it does."""
import pytest

from tests.helpers import apply_leave


def test_schema_exposes_duration_type(client):
    schemas = client.get("/openapi.json").json()["components"]["schemas"]
    assert schemas["LeaveRequestCreate"]["properties"]["duration_type"]["default"] == "FULL_DAY"
    assert "duration_type" in schemas["LeaveRequestOut"]["properties"]


def test_invalid_duration_type_is_rejected(client, world):
    assert apply_leave(client, world.h(world.emp), "2026-12-21", "2026-12-21", duration_type="HALF").status_code == 422


@pytest.mark.xfail(strict=True, reason="LEAVE-07 not implemented: half-day should count 0.5 day")
@pytest.mark.parametrize("kind", ["FIRST_HALF", "SECOND_HALF"])
def test_LEAVE_07_half_day_counts_half_a_day(client, world, kind):
    response = apply_leave(client, world.h(world.emp), "2026-12-21", "2026-12-21", duration_type=kind)
    assert response.status_code == 201
    assert response.json()["total_days"] == 0.5 and response.json()["duration_type"] == kind


@pytest.mark.xfail(strict=True, reason="LEAVE-07 not implemented: half-day needs start_date == end_date")
def test_LEAVE_07_half_day_must_be_a_single_date(client, world):
    response = apply_leave(client, world.h(world.emp), "2026-12-21", "2026-12-22", duration_type="FIRST_HALF")
    assert response.status_code == 422
