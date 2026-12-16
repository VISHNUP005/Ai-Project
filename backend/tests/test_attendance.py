import pytest

from app.config import settings
from app.enums import HolidayType, LeaveStatus
from tests.helpers import OFFICE, add_holiday, add_leave, at

API = "/api/v1"


def check_in(client, headers, **body):
    if body.get("work_mode", "OFFICE") == "OFFICE":
        body = {**OFFICE, **body}                      # ATT-07: OFFICE check-ins need the office location
    return client.post(f"{API}/attendance/check-in", json=body, headers=headers)


def check_out(client, headers, **body):
    return client.post(f"{API}/attendance/check-out", json=body, headers=headers)


def test_check_in_and_out_happy_path(client, world):
    headers = world.h(world.emp)
    at("2026-12-16", "09:30")
    created = check_in(client, headers, work_mode="OFFICE")
    assert created.status_code == 201
    assert created.json()["is_late"] is False and created.json()["work_mode"] == "OFFICE"
    at("2026-12-16", "18:30")
    out = check_out(client, headers)
    body = out.json()
    assert out.status_code == 200
    assert body["worked_minutes"] == 540 and body["status"] == "PRESENT" and body["is_early_leave"] is False


def test_ATT_01_second_check_in_same_day_is_rejected(client, world):
    headers = world.h(world.emp)
    assert check_in(client, headers).status_code == 201
    again = check_in(client, headers)
    assert again.status_code == 409 and again.json()["code"] == "ALREADY_CHECKED_IN"


def test_ATT_01_check_in_after_checkout_is_also_rejected(client, world):
    headers = world.h(world.emp)
    check_in(client, headers)
    at("2026-12-16", "18:00")
    check_out(client, headers)
    assert check_in(client, headers).json()["code"] == "ALREADY_CHECKED_IN"


def test_ATT_02_check_out_requires_open_check_in(client, world):
    headers = world.h(world.emp)
    none = check_out(client, headers)
    assert none.status_code == 409 and none.json()["code"] == "NOT_CHECKED_IN"
    check_in(client, headers)
    at("2026-12-16", "18:00")
    assert check_out(client, headers).status_code == 200
    twice = check_out(client, headers)
    assert twice.status_code == 409 and twice.json()["code"] == "INVALID_STATE"


def test_ATT_03_check_out_must_be_later_than_check_in(client, world):
    headers = world.h(world.emp)
    check_in(client, headers)
    same_instant = check_out(client, headers)
    assert same_instant.status_code == 422


def test_ATT_04_weekend_is_not_a_working_day(client, world):
    at("2026-12-19", "09:30")                                       # Saturday
    response = check_in(client, world.h(world.emp))
    assert response.status_code == 422 and response.json()["code"] == "NON_WORKING_DAY"


def test_ATT_04_public_holiday_blocked_optional_holiday_allowed(client, world, db):
    add_holiday(db, "2026-12-17", HolidayType.PUBLIC, "Public")
    add_holiday(db, "2026-12-18", HolidayType.OPTIONAL, "Optional")
    at("2026-12-17", "09:30")
    assert check_in(client, world.h(world.emp)).json()["code"] == "NON_WORKING_DAY"
    at("2026-12-18", "09:30")
    assert check_in(client, world.h(world.emp)).status_code == 201   # HOL-02


def test_ATT_04_hr_approved_working_day_is_allowed(client, world):
    from datetime import date
    settings.approved_working_days.add(date(2026, 12, 19))
    at("2026-12-19", "09:30")
    assert check_in(client, world.h(world.emp)).status_code == 201


def test_ATT_05_no_check_in_on_approved_leave(client, world, db):
    add_leave(db, world.emp, "2026-12-16", "2026-12-16", LeaveStatus.APPROVED)
    response = check_in(client, world.h(world.emp))
    assert response.status_code == 409 and response.json()["code"] == "INVALID_STATE"


def test_ATT_05_pending_leave_does_not_block(client, world, db):
    add_leave(db, world.emp, "2026-12-16", "2026-12-16", LeaveStatus.PENDING)
    assert check_in(client, world.h(world.emp)).status_code == 201


def test_ATT_06_work_mode_default_and_allowed_values(client, world):
    assert check_in(client, world.h(world.emp)).json()["work_mode"] == "OFFICE"
    assert check_in(client, world.h(world.emp2), work_mode="WFH").json()["work_mode"] == "WFH"
    assert check_in(client, world.h(world.manager), work_mode="FIELD").status_code == 201
    assert check_in(client, world.h(world.hr), work_mode="MOON").status_code == 422


@pytest.mark.parametrize("hhmm,late", [("09:30", False), ("09:45", False), ("09:46", True), ("11:00", True)])
def test_ATT_08_late_mark_after_grace_period(client, world, hhmm, late):
    at("2026-12-16", hhmm)
    assert check_in(client, world.h(world.emp)).json()["is_late"] is late


@pytest.mark.parametrize("out_time,early", [("17:00", True), ("18:29", True), ("18:30", False), ("19:15", False)])
def test_ATT_09_early_leave_before_shift_end(client, world, out_time, early):
    headers = world.h(world.emp)
    check_in(client, headers)
    at("2026-12-16", out_time)
    assert check_out(client, headers).json()["is_early_leave"] is early


@pytest.mark.parametrize("out_time,minutes,status", [
    ("17:30", 480, "PRESENT"), ("19:00", 570, "PRESENT"), ("17:29", 479, "HALF_DAY"),
    ("13:30", 240, "HALF_DAY"), ("13:29", 239, "ABSENT"), ("09:31", 1, "ABSENT")])
def test_ATT_10_11_worked_minutes_and_status(client, world, out_time, minutes, status):
    headers = world.h(world.emp)
    check_in(client, headers)
    at("2026-12-16", out_time)
    body = check_out(client, headers).json()
    assert body["worked_minutes"] == minutes and body["status"] == status


def test_ATT_15_client_cannot_send_times(client, world):
    response = check_in(client, world.h(world.emp), check_in_at="2026-12-16T00:00:00Z")
    assert response.status_code == 422 and response.json()["code"] == "VALIDATION_ERROR"
    check_in(client, world.h(world.emp))
    assert check_out(client, world.h(world.emp), check_out_at="2026-12-16T23:00:00Z").status_code == 422


def test_coordinates_are_validated(client, world):
    assert check_in(client, world.h(world.emp), latitude=95, longitude=10).status_code == 422
    assert check_in(client, world.h(world.emp), latitude=10, longitude=181).status_code == 422


def test_today_endpoint_states(client, world):
    headers = world.h(world.emp)
    assert client.get(f"{API}/attendance/today", headers=headers).json() == {"status": "NOT_CHECKED_IN"}
    check_in(client, headers)
    open_day = client.get(f"{API}/attendance/today", headers=headers).json()
    assert open_day["status"] is None and open_day["check_out_at"] is None
    at("2026-12-16", "18:30")
    check_out(client, headers)
    assert client.get(f"{API}/attendance/today", headers=headers).json()["status"] == "PRESENT"


def test_my_attendance_range_and_validation(client, world):
    headers = world.h(world.emp)
    check_in(client, headers)
    rows = client.get(f"{API}/attendance/me?from=2026-12-01&to=2026-12-31", headers=headers).json()
    assert [r["work_date"] for r in rows] == ["2026-12-16"]
    assert client.get(f"{API}/attendance/me?from=2026-12-31&to=2026-12-01", headers=headers).status_code == 422
    assert client.get(f"{API}/attendance/me?from=2024-01-01&to=2026-12-01", headers=headers).json()["code"] \
        == "LIMIT_EXCEEDED"


def test_LEAVE_14_approved_leave_appears_as_on_leave(client, world, db):
    add_leave(db, world.emp, "2026-12-14", "2026-12-15", LeaveStatus.APPROVED, days=2)
    rows = client.get(f"{API}/attendance/me?from=2026-12-14&to=2026-12-16", headers=world.h(world.emp)).json()
    assert [(r["work_date"], r["status"], r["id"]) for r in rows] == [
        ("2026-12-14", "ON_LEAVE", None), ("2026-12-15", "ON_LEAVE", None)]


def test_team_attendance_shows_direct_reports_only(client, world):
    check_in(client, world.h(world.emp))
    check_in(client, world.h(world.emp2))
    check_in(client, world.h(world.loner))
    team = client.get(f"{API}/attendance/team", headers=world.h(world.manager)).json()
    assert sorted(r["employee_id"] for r in team) == sorted([world.emp.id, world.emp2.id])
    assert client.get(f"{API}/attendance/team?date=2026-12-15", headers=world.h(world.manager)).json() == []


def test_hr_attendance_list_with_filters_and_pagination(client, world):
    for who in (world.emp, world.emp2, world.loner):
        check_in(client, world.h(who))
    headers = world.h(world.hr)
    everything = client.get(f"{API}/attendance", headers=headers).json()
    assert everything["total"] == 3
    one = client.get(f"{API}/attendance?employee_id={world.emp.id}", headers=headers).json()
    assert one["total"] == 1
    assert client.get(f"{API}/attendance?page_size=2", headers=headers).json()["items"].__len__() == 2
    assert client.get(f"{API}/attendance?status=PRESENT", headers=headers).json()["total"] == 0
