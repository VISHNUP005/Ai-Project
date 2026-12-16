from datetime import date

import pytest

from app import clock
from app.audit.models import AuditLog
from app.enums import AttendanceStatus, LeaveCode, LeaveStatus
from app.jobs import tasks
from app.leave.models import LeaveBalance, LeaveType
from tests.helpers import OFFICE, PASSWORD, add_holiday, add_leave, add_record, apply_leave, at

API = "/api/v1"


# ---------------- holidays ----------------
def holiday(day="2026-12-25", name="Christmas", kind="PUBLIC"):
    return {"holiday_date": day, "name": name, "type": kind}


def test_HOL_01_hr_manages_everyone_reads(client, world):
    created = client.post(f"{API}/holidays", json=holiday(), headers=world.h(world.hr))
    assert created.status_code == 201
    listed = client.get(f"{API}/holidays?year=2026", headers=world.h(world.emp)).json()
    assert [h["name"] for h in listed] == ["Christmas"]
    assert client.post(f"{API}/holidays", json=holiday("2026-12-26"), headers=world.h(world.emp)).status_code == 403
    assert client.post(f"{API}/holidays", json=holiday("2026-12-26"), headers=world.h(world.manager)).status_code == 403
    assert client.get(f"{API}/holidays", headers=world.h(world.emp)).status_code == 200   # defaults to this year


def test_HOL_02_type_is_public_or_optional(client, world):
    assert client.post(f"{API}/holidays", json=holiday(kind="BANK"), headers=world.h(world.hr)).status_code == 422


def test_HOL_03_one_holiday_per_date(client, world):
    headers = world.h(world.hr)
    client.post(f"{API}/holidays", json=holiday(), headers=headers)
    duplicate = client.post(f"{API}/holidays", json=holiday(name="Other"), headers=headers)
    assert duplicate.status_code == 409 and duplicate.json()["code"] == "DUPLICATE"
    other = client.post(f"{API}/holidays", json=holiday("2026-12-28", "Boxing"), headers=headers).json()
    clash = client.put(f"{API}/holidays/{other['id']}", json={"holiday_date": "2026-12-25"}, headers=headers)
    assert clash.status_code == 409


def test_HOL_04_past_holidays_cannot_be_changed(client, world, db):
    past = add_holiday(db, "2026-12-15", name="Yesterday")
    today = add_holiday(db, "2026-12-16", name="Today")
    headers = world.h(world.hr)
    assert client.put(f"{API}/holidays/{past.id}", json={"name": "X"}, headers=headers).status_code == 409
    assert client.delete(f"{API}/holidays/{past.id}", headers=headers).status_code == 409
    assert client.put(f"{API}/holidays/{today.id}", json={"name": "Renamed"}, headers=headers).status_code == 200
    assert client.delete(f"{API}/holidays/{today.id}", headers=headers).status_code == 204
    assert client.delete(f"{API}/holidays/9999", headers=headers).status_code == 404


# ---------------- reports ----------------
def test_ATT_14_absent_days_are_computed_in_the_monthly_report(client, world, db):
    # Dec 1..16 2026 has 12 working days (Tue 1 .. Wed 16, weekends excluded).
    add_record(db, world.emp, "2026-12-01", AttendanceStatus.PRESENT, minutes=500)
    add_record(db, world.emp, "2026-12-02", AttendanceStatus.HALF_DAY, late=True, minutes=250)
    add_record(db, world.emp, "2026-12-03", AttendanceStatus.ABSENT, minutes=100)
    add_record(db, world.emp, "2026-12-04", AttendanceStatus.INCOMPLETE)
    add_leave(db, world.emp, "2026-12-07", "2026-12-08", LeaveStatus.APPROVED, days=2)
    add_leave(db, world.emp, "2026-12-09", "2026-12-09", LeaveStatus.PENDING)              # pending is not leave
    rows = client.get(f"{API}/reports/attendance-summary?month=2026-12&department_id={world.dept.id}",
                      headers=world.h(world.hr)).json()
    emp = next(r for r in rows if r["employee_id"] == world.emp.id)
    assert emp["working_days"] == 12
    assert (emp["present"], emp["half_day"], emp["incomplete"], emp["late"], emp["leave_days"]) == (1, 1, 1, 1, 2)
    assert emp["absent"] == 7        # 1 recorded ABSENT + 6 days with no record (9,10,11,14,15,16)


def test_report_public_holidays_and_joining_date_are_respected(client, world, db):
    add_holiday(db, "2026-12-10")
    from tests.helpers import make_employee
    new_hire = make_employee(db, "new@example.com", dept=world.dept, manager=world.manager, joining=date(2026, 12, 14))
    rows = client.get(f"{API}/reports/attendance-summary?month=2026-12", headers=world.h(world.hr)).json()
    assert next(r for r in rows if r["employee_id"] == world.loner.id)["working_days"] == 11    # 12 - holiday
    assert next(r for r in rows if r["employee_id"] == new_hire.id)["working_days"] == 3        # Dec 14, 15, 16


def test_report_future_month_has_no_absences(client, world):
    rows = client.get(f"{API}/reports/attendance-summary?month=2027-02", headers=world.h(world.hr)).json()
    assert all(r["working_days"] == 0 and r["absent"] == 0 for r in rows)


@pytest.mark.parametrize("month", ["2026-13", "2026-1", "dec-2026", ""])
def test_report_month_format_validated(client, world, month):
    assert client.get(f"{API}/reports/attendance-summary?month={month}", headers=world.h(world.hr)).status_code == 422


def test_leave_balance_report(client, world):
    apply_leave(client, world.h(world.emp), "2026-12-21", "2026-12-22")
    rows = client.get(f"{API}/reports/leave-balances?year=2026", headers=world.h(world.hr)).json()
    assert len(rows) == 6 * 4                                                       # employees x leave types
    casual = next(r for r in rows if r["employee_id"] == world.emp.id and r["leave_type"] == "CASUAL")
    assert (casual["entitled"], casual["pending"], casual["available"]) == (12, 2, 10)


# ---------------- audit ----------------
def test_AUD_01_actions_are_audited(client, world):
    apply_leave(client, world.h(world.emp), "2026-12-21", "2026-12-21")
    client.post(f"{API}/auth/login", json={"email": "emp@example.com", "password": "wrong-password"})
    client.post(f"{API}/attendance/check-in", json=OFFICE, headers=world.h(world.emp))
    client.post(f"{API}/employees/{world.emp2.id}/terminate", headers=world.h(world.hr))
    client.post(f"{API}/employees/{world.emp.id}/role", json={"role": "MANAGER"}, headers=world.h(world.admin))
    logs = client.get(f"{API}/audit-logs?page_size=100", headers=world.h(world.admin)).json()["items"]
    actions = {entry["action"] for entry in logs}
    assert {"LEAVE_APPLIED", "LOGIN_FAILED", "ATTENDANCE_CHECK_IN", "EMPLOYEE_TERMINATED", "ROLE_CHANGED"} <= actions
    role_change = next(e for e in logs if e["action"] == "ROLE_CHANGED")
    assert role_change["summary"] == {"from": "EMPLOYEE", "to": "MANAGER"}
    assert role_change["actor_id"] == world.admin.user.id


def test_AUD_01_failed_login_for_unknown_user_has_no_actor_and_no_password(client, world):
    client.post(f"{API}/auth/login", json={"email": "ghost@example.com", "password": "very-secret-pw"})
    body = client.get(f"{API}/audit-logs?action=LOGIN_FAILED", headers=world.h(world.admin))
    entry = body.json()["items"][0]
    assert entry["actor_id"] is None and entry["summary"]["email"] == "ghost@example.com"
    assert "very-secret-pw" not in body.text


def test_AUD_01_filters(client, world):
    apply_leave(client, world.h(world.emp), "2026-12-21", "2026-12-21")
    headers = world.h(world.admin)
    mine = client.get(f"{API}/audit-logs?actor_id={world.emp.user.id}", headers=headers).json()
    assert mine["total"] >= 1 and all(e["actor_id"] == world.emp.user.id for e in mine["items"])
    assert client.get(f"{API}/audit-logs?action=NOPE", headers=headers).json()["total"] == 0


def test_AUD_02_audit_log_is_append_only(client, world, db):
    apply_leave(client, world.h(world.emp), "2026-12-21", "2026-12-21")
    entry = db.query(AuditLog).first()
    entry.action = "TAMPERED"
    with pytest.raises(RuntimeError, match="immutable"):
        db.commit()
    db.rollback()
    db.delete(db.query(AuditLog).first())
    with pytest.raises(RuntimeError, match="immutable"):
        db.commit()
    db.rollback()
    for method in ("put", "patch", "delete", "post"):
        assert getattr(client, method)(f"{API}/audit-logs/1", headers=world.h(world.admin)).status_code in (404, 405)


# ---------------- general ----------------
def test_GEN_02_error_format_is_uniform(client, world):
    cases = [
        client.get(f"{API}/employees/9999", headers=world.h(world.hr)),            # 404
        client.get(f"{API}/employees", headers=world.h(world.emp)),                 # 403
        client.get(f"{API}/auth/me"),                                               # 401
        client.post(f"{API}/auth/login", json={}),                                  # 422
        client.get(f"{API}/no-such-route"),                                         # 404 router
    ]
    for response in cases:
        body = response.json()
        assert set(body) == {"code", "message", "details"}, body
        assert isinstance(body["details"], dict)
    assert [c.json()["code"] for c in cases] == ["NOT_FOUND", "FORBIDDEN", "UNAUTHENTICATED",
                                                 "VALIDATION_ERROR", "NOT_FOUND"]


def test_GEN_01_timestamps_are_utc_iso8601(client, world):
    headers = world.h(world.emp)
    at("2026-12-16", "09:30")                                  # 04:00 UTC
    body = client.post(f"{API}/attendance/check-in", json=OFFICE, headers=headers).json()
    assert body["check_in_at"].startswith("2026-12-16T04:00:00") and body["check_in_at"].endswith("Z")
    assert body["work_date"] == "2026-12-16"


def test_payroll_endpoint_is_a_documented_stub(client, world):
    response = client.get(f"{API}/payroll/payslips/{world.emp.id}?month=2026-12", headers=world.h(world.emp))
    assert response.status_code == 501 and response.json()["code"] == "NOT_IMPLEMENTED"
    assert client.get(f"{API}/payroll/payslips/1?month=bad", headers=world.h(world.emp)).status_code == 422
    assert "/api/v1/payroll/payslips/{employee_id}" in client.get("/openapi.json").json()["paths"]


# ---------------- background jobs (requirements section 6) ----------------
def test_ATT_13_open_check_ins_are_closed_as_incomplete(client, world, db):
    check_in = lambda who: client.post(f"{API}/attendance/check-in", json=OFFICE, headers=world.h(who))  # noqa: E731
    check_in(world.emp)
    check_in(world.emp2)
    at("2026-12-16", "18:30")
    client.post(f"{API}/attendance/check-out", json={}, headers=world.h(world.emp2))
    at("2026-12-16", "23:59")
    assert tasks.close_open_attendance(db, clock.today_local()) == 1
    assert tasks.close_open_attendance(db, clock.today_local()) == 0                 # idempotent
    today = client.get(f"{API}/attendance/today", headers=world.h(world.emp)).json()
    assert today["status"] == "INCOMPLETE" and today["flag"] == "MISSING_CHECKOUT"
    emp2_today = client.get(f"{API}/attendance/today", headers=world.h(world.emp2)).json()
    assert emp2_today["status"] == "PRESENT" and emp2_today["flag"] is None      # checked out normally (540 min)
