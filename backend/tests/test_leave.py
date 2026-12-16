from datetime import date

import pytest

from app import clock
from app.enums import HolidayType, LeaveCode, LeaveStatus
from app.jobs import tasks
from app.leave.models import LeaveBalance, LeaveType
from tests.helpers import add_holiday, add_leave, apply_leave, at, make_employee

API = "/api/v1"
# Today (frozen) is Wednesday 2026-12-16. Mon 21 - Fri 25 Dec 2026 is a clean working week.


def balances(client, headers, year=2026):
    rows = client.get(f"{API}/leave/balances/me?year={year}", headers=headers).json()
    return {r["leave_type"]: r for r in rows}


def decide(client, headers, request_id, action, **body):
    return client.post(f"{API}/leave/requests/{request_id}/{action}", json=body, headers=headers)


def set_balance(db, employee, code, entitled, used=0.0, pending=0.0, year=2026):
    leave_type = db.query(LeaveType).filter_by(code=code).one()
    row = db.query(LeaveBalance).filter_by(employee_id=employee.id, leave_type_id=leave_type.id, year=year).first()
    if row is None:
        row = LeaveBalance(employee_id=employee.id, leave_type_id=leave_type.id, year=year)
        db.add(row)
    row.entitled, row.used, row.pending = entitled, used, pending
    db.commit()


def test_leave_types_catalogue(client, world):
    types = {t["code"]: t for t in client.get(f"{API}/leave/types", headers=world.h(world.emp)).json()}
    assert types["CASUAL"]["annual_entitlement"] == 12 and types["CASUAL"]["max_consecutive_days"] == 3
    assert types["SICK"]["annual_entitlement"] == 10
    assert types["EARNED"]["carry_forward_limit"] == 30
    assert set(types) == {"CASUAL", "SICK", "EARNED", "UNPAID"}


def test_LEAVE_01_balance_is_entitled_minus_used_minus_pending(client, world):
    headers = world.h(world.emp)
    start = balances(client, headers)
    assert start["CASUAL"]["entitled"] == 12 and start["CASUAL"]["available"] == 12
    assert start["EARNED"]["entitled"] == 0
    created = apply_leave(client, headers, "2026-12-21", "2026-12-22").json()
    after_apply = balances(client, headers)["CASUAL"]
    assert (after_apply["pending"], after_apply["used"], after_apply["available"]) == (2, 0, 10)
    decide(client, world.h(world.manager), created["id"], "approve")
    after_approve = balances(client, headers)["CASUAL"]
    assert (after_approve["pending"], after_approve["used"], after_approve["available"]) == (0, 2, 10)


def test_LEAVE_02_dates_must_be_ordered_and_after_joining(client, world, db):
    headers = world.h(world.emp)
    assert apply_leave(client, headers, "2026-12-23", "2026-12-22").status_code == 422
    new_hire = make_employee(db, "new@example.com", dept=world.dept, manager=world.manager,
                             joining=date(2026, 12, 14))
    early = apply_leave(client, world.h(new_hire), "2026-12-11", "2026-12-11")
    assert early.status_code == 422 and "date_of_joining" in early.json()["message"]
    assert apply_leave(client, world.h(new_hire), "2026-12-14", "2026-12-14").status_code == 201


def test_leave_cannot_span_calendar_years(client, world):
    at("2026-12-28", "09:30")
    response = apply_leave(client, world.h(world.emp), "2026-12-31", "2027-01-01")
    assert response.status_code == 422 and "two calendar years" in response.json()["message"]


def test_LEAVE_03_overlap_with_pending_or_approved_is_rejected(client, world):
    headers = world.h(world.emp)
    first = apply_leave(client, headers, "2026-12-21", "2026-12-22").json()
    clash = apply_leave(client, headers, "2026-12-22", "2026-12-23")
    assert clash.status_code == 409 and clash.json()["code"] == "LEAVE_OVERLAP"
    decide(client, world.h(world.manager), first["id"], "reject", remark="busy period")
    assert apply_leave(client, headers, "2026-12-22", "2026-12-23").status_code == 201   # rejected does not block


def test_LEAVE_03_other_employees_do_not_clash(client, world):
    assert apply_leave(client, world.h(world.emp), "2026-12-21", "2026-12-21").status_code == 201
    assert apply_leave(client, world.h(world.emp2), "2026-12-21", "2026-12-21").status_code == 201


@pytest.mark.parametrize("end,status", [("2026-12-23", 201), ("2026-12-24", 422)])
def test_LEAVE_04_casual_leave_max_3_consecutive_working_days(client, world, end, status):
    response = apply_leave(client, world.h(world.emp), "2026-12-21", end)
    assert response.status_code == status
    if status == 422:
        assert response.json()["code"] == "LIMIT_EXCEEDED"


def test_LEAVE_05_weekends_and_public_holidays_are_not_counted(client, world, db):
    headers = world.h(world.emp)
    over_weekend = apply_leave(client, headers, "2026-12-18", "2026-12-21").json()   # Fri..Mon
    assert over_weekend["total_days"] == 2
    add_holiday(db, "2026-12-29", HolidayType.PUBLIC)
    add_holiday(db, "2026-12-30", HolidayType.OPTIONAL)                              # HOL-02: no effect
    with_holidays = apply_leave(client, headers, "2026-12-28", "2026-12-30").json()   # Mon..Wed
    assert with_holidays["total_days"] == 2


def test_LEAVE_05_range_without_working_days_is_rejected(client, world):
    response = apply_leave(client, world.h(world.emp), "2026-12-19", "2026-12-20")   # Sat+Sun
    assert response.status_code == 422 and "no working days" in response.json()["message"]


@pytest.mark.parametrize("end,cert,status", [
    ("2026-12-22", False, 201), ("2026-12-23", False, 422), ("2026-12-23", True, 201)])
def test_LEAVE_06_sick_leave_over_2_days_needs_certificate(client, world, end, cert, status):
    response = apply_leave(client, world.h(world.emp), "2026-12-21", end, "SICK", has_medical_certificate=cert)
    assert response.status_code == status


def test_LEAVE_08_insufficient_balance_is_rejected(client, world, db):
    set_balance(db, world.emp, LeaveCode.CASUAL, entitled=1)
    response = apply_leave(client, world.h(world.emp), "2026-12-21", "2026-12-22")
    assert response.status_code == 422 and response.json()["code"] == "INSUFFICIENT_BALANCE"
    assert response.json()["details"] == {"available": 1, "requested": 2}


def test_LEAVE_08_pending_days_are_reserved(client, world, db):
    set_balance(db, world.emp, LeaveCode.CASUAL, entitled=2)
    headers = world.h(world.emp)
    assert apply_leave(client, headers, "2026-12-21", "2026-12-22").status_code == 201
    assert apply_leave(client, headers, "2026-12-23", "2026-12-23").json()["code"] == "INSUFFICIENT_BALANCE"


def test_LEAVE_08_unpaid_leave_has_no_balance_check(client, world):
    response = apply_leave(client, world.h(world.emp), "2026-12-21", "2026-12-25", "UNPAID")
    assert response.status_code == 201 and response.json()["total_days"] == 5


@pytest.mark.parametrize("start,end,status", [
    ("2026-12-09", "2026-12-09", 201),       # exactly 7 days back
    ("2026-12-08", "2026-12-08", 422),       # 8 days back
    ("2027-03-16", "2027-03-16", 201),       # exactly 90 days ahead
    ("2027-03-17", "2027-03-17", 422)])      # 91 days ahead
def test_LEAVE_09_date_window(client, world, start, end, status):
    response = apply_leave(client, world.h(world.emp), start, end)
    assert response.status_code == status
    if status == 422:
        assert response.json()["code"] == "LIMIT_EXCEEDED"


def test_LEAVE_10_status_transitions(client, world):
    headers, manager = world.h(world.emp), world.h(world.manager)
    rid = apply_leave(client, headers, "2026-12-21", "2026-12-21").json()["id"]
    assert decide(client, manager, rid, "approve").json()["status"] == "APPROVED"
    assert decide(client, manager, rid, "approve").status_code == 409            # already decided
    assert decide(client, manager, rid, "reject", remark="too late").status_code == 409
    rejected = apply_leave(client, headers, "2026-12-22", "2026-12-22").json()["id"]
    decide(client, manager, rejected, "reject", remark="no")
    assert client.post(f"{API}/leave/requests/{rejected}/cancel", headers=headers).status_code == 409
    cancelled = client.post(f"{API}/leave/requests/{rid}/cancel", headers=headers)
    assert cancelled.status_code == 200 and cancelled.json()["status"] == "CANCELLED"
    assert client.post(f"{API}/leave/requests/{rid}/cancel", headers=headers).status_code == 409


def test_LEAVE_10_started_approved_leave_cannot_be_cancelled(client, world, db):
    request = add_leave(db, world.emp, "2026-12-16", "2026-12-16", LeaveStatus.APPROVED)
    response = client.post(f"{API}/leave/requests/{request.id}/cancel", headers=world.h(world.emp))
    assert response.status_code == 409 and response.json()["code"] == "INVALID_STATE"


def test_cancel_only_own_requests(client, world):
    rid = apply_leave(client, world.h(world.emp), "2026-12-21", "2026-12-21").json()["id"]
    assert client.post(f"{API}/leave/requests/{rid}/cancel", headers=world.h(world.emp2)).status_code == 404


def test_LEAVE_11_direct_manager_decides(client, world):
    rid = apply_leave(client, world.h(world.emp), "2026-12-21", "2026-12-21").json()["id"]
    other_manager = world.h(world.admin)             # not the direct manager
    assert decide(client, other_manager, rid, "approve").status_code == 403
    assert decide(client, world.h(world.hr), rid, "approve").status_code == 403    # has a manager, not escalated
    approved = decide(client, world.h(world.manager), rid, "approve", remark="ok").json()
    assert approved["status"] == "APPROVED" and approved["approver_id"] == world.manager.id
    assert approved["decision_remark"] == "ok" and approved["decided_at"] is not None


def test_LEAVE_11_no_manager_goes_to_hr(client, world):
    rid = apply_leave(client, world.h(world.loner), "2026-12-21", "2026-12-21").json()["id"]
    assert decide(client, world.h(world.manager), rid, "approve").status_code == 403
    assert decide(client, world.h(world.hr), rid, "approve").status_code == 200


def test_LEAVE_11_nobody_approves_their_own_leave(client, world):
    rid = apply_leave(client, world.h(world.hr), "2026-12-21", "2026-12-21").json()["id"]
    assert decide(client, world.h(world.hr), rid, "approve").status_code == 403
    assert decide(client, world.h(world.admin), rid, "approve").status_code == 200   # another HR/ADMIN can


def test_LEAVE_11_manager_cannot_approve_own_leave(client, world):
    rid = apply_leave(client, world.h(world.manager), "2026-12-21", "2026-12-21").json()["id"]
    assert decide(client, world.h(world.manager), rid, "approve").status_code == 403
    assert decide(client, world.h(world.admin), rid, "approve").status_code == 200   # their manager


def test_LEAVE_12_rejection_requires_remark(client, world):
    rid = apply_leave(client, world.h(world.emp), "2026-12-21", "2026-12-21").json()["id"]
    manager = world.h(world.manager)
    assert decide(client, manager, rid, "reject").status_code == 422
    assert decide(client, manager, rid, "reject", remark="").status_code == 422
    rejected = decide(client, manager, rid, "reject", remark="team is short")
    assert rejected.status_code == 200 and rejected.json()["decision_remark"] == "team is short"


def test_LEAVE_13_balance_movements(client, world):
    headers, manager = world.h(world.emp), world.h(world.manager)

    def casual():
        row = balances(client, headers)["CASUAL"]
        return row["pending"], row["used"], row["available"]

    a = apply_leave(client, headers, "2026-12-21", "2026-12-21").json()["id"]
    b = apply_leave(client, headers, "2026-12-22", "2026-12-22").json()["id"]
    c = apply_leave(client, headers, "2026-12-23", "2026-12-23").json()["id"]
    assert casual() == (3, 0, 9)
    decide(client, manager, a, "approve")
    assert casual() == (2, 1, 9)
    decide(client, manager, b, "reject", remark="no")                # days released
    assert casual() == (1, 1, 10)
    client.post(f"{API}/leave/requests/{c}/cancel", headers=headers)   # pending cancelled
    assert casual() == (0, 1, 11)
    client.post(f"{API}/leave/requests/{a}/cancel", headers=headers)   # approved (future) cancelled
    assert casual() == (0, 0, 12)


def test_team_requests_visibility(client, world):
    emp_req = apply_leave(client, world.h(world.emp), "2026-12-21", "2026-12-21").json()["id"]
    loner_req = apply_leave(client, world.h(world.loner), "2026-12-22", "2026-12-22").json()["id"]
    manager_view = client.get(f"{API}/leave/requests/team", headers=world.h(world.manager)).json()
    assert [r["id"] for r in manager_view] == [emp_req]
    hr_view = client.get(f"{API}/leave/requests/team", headers=world.h(world.hr)).json()
    assert [r["id"] for r in hr_view] == [loner_req]
    pending = client.get(f"{API}/leave/requests/team?status=PENDING", headers=world.h(world.manager)).json()
    assert len(pending) == 1


def test_my_requests_filters(client, world):
    headers = world.h(world.emp)
    first = apply_leave(client, headers, "2026-12-21", "2026-12-21").json()["id"]
    apply_leave(client, headers, "2026-12-22", "2026-12-22")
    decide(client, world.h(world.manager), first, "approve")
    assert len(client.get(f"{API}/leave/requests/me", headers=headers).json()) == 2
    approved = client.get(f"{API}/leave/requests/me?status=APPROVED", headers=headers).json()
    assert [r["id"] for r in approved] == [first]
    assert client.get(f"{API}/leave/requests/me?year=2025", headers=headers).json() == []


def test_LEAVE_15_pending_leave_escalates_to_hr_after_7_days(client, world, db):
    rid = apply_leave(client, world.h(world.emp), "2026-12-21", "2026-12-21").json()["id"]
    at("2026-12-22", "08:00")
    assert tasks.escalate_pending_leaves(db, clock.now_utc()) == 0
    at("2026-12-24", "08:00")                                                    # 8 days after creation
    assert tasks.escalate_pending_leaves(db, clock.now_utc()) == 1
    assert tasks.escalate_pending_leaves(db, clock.now_utc()) == 0               # idempotent
    hr = world.h(world.hr)
    assert [r["id"] for r in client.get(f"{API}/leave/requests/team", headers=hr).json()] == [rid]
    assert decide(client, hr, rid, "approve").status_code == 200


def test_LEAVE_16_earned_leave_needs_6_months_of_service(client, world, db):
    new_hire = make_employee(db, "new@example.com", dept=world.dept, manager=world.manager,
                             joining=date(2026, 7, 1))
    set_balance(db, new_hire, LeaveCode.EARNED, entitled=5)
    response = apply_leave(client, world.h(new_hire), "2026-12-21", "2026-12-21", "EARNED")
    assert response.status_code == 422 and "6 months" in response.json()["message"]
    set_balance(db, world.emp, LeaveCode.EARNED, entitled=5)
    assert apply_leave(client, world.h(world.emp), "2026-12-21", "2026-12-21", "EARNED").status_code == 201


def test_LEAVE_16_service_boundary_is_inclusive(client, world, db):
    hire = make_employee(db, "edge@example.com", dept=world.dept, manager=world.manager, joining=date(2026, 6, 22))
    set_balance(db, hire, LeaveCode.EARNED, entitled=5)
    assert apply_leave(client, world.h(hire), "2026-12-21", "2026-12-21", "EARNED").status_code == 422   # one day short
    assert apply_leave(client, world.h(hire), "2026-12-22", "2026-12-22", "EARNED").status_code == 201   # exactly 6 months


def test_unknown_leave_type_and_extra_fields_rejected(client, world):
    headers = world.h(world.emp)
    assert apply_leave(client, headers, "2026-12-21", "2026-12-21", "MATERNITY").status_code == 422
    assert apply_leave(client, headers, "2026-12-21", "2026-12-21", duration_type="FIRST_HALF").status_code == 422
