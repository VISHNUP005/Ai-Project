from datetime import date

from app.enums import LeaveCode
from app.jobs import tasks
from app.leave import repository as leave_repo
from app.leave.models import LeaveBalance
from tests.helpers import make_employee


def balance(db, employee, code, year):
    leave_type = leave_repo.get_type_by_code(db, code)
    return leave_repo.get_balance(db, employee.id, leave_type.id, year)


def test_earned_leave_accrues_1_25_per_month_after_6_months_of_service(client, world, db):
    recent = make_employee(db, "recent@example.com", dept=world.dept, manager=world.manager, joining=date(2026, 7, 1))
    # 6 fixture employees joined in 2024 (eligible); the new hire joined 2026-07-01 (eligible from 2027-01-01)
    assert tasks.accrue_earned_leave(db, date(2026, 12, 1)) == 6
    assert balance(db, world.emp, LeaveCode.EARNED, 2026).entitled == 1.25
    assert balance(db, recent, LeaveCode.EARNED, 2026) is None
    tasks.accrue_earned_leave(db, date(2027, 1, 1))
    assert balance(db, recent, LeaveCode.EARNED, 2027).entitled == 1.25
    assert balance(db, world.emp, LeaveCode.EARNED, 2026).entitled == 1.25      # 2026 row untouched


def test_yearly_reset_creates_balances_and_carries_earned_forward_up_to_30(client, world, db):
    earned = leave_repo.get_type_by_code(db, LeaveCode.EARNED)
    db.add(LeaveBalance(employee_id=world.emp.id, leave_type_id=earned.id, year=2026, entitled=40, used=4, pending=1))
    db.add(LeaveBalance(employee_id=world.emp2.id, leave_type_id=earned.id, year=2026, entitled=10, used=2, pending=0))
    db.commit()
    created = tasks.reset_yearly_balances(db, 2027)
    assert created == 6 * 4
    assert balance(db, world.emp, LeaveCode.EARNED, 2027).entitled == 30        # 35 unused, capped at 30
    assert balance(db, world.emp2, LeaveCode.EARNED, 2027).entitled == 8        # 8 unused
    assert balance(db, world.emp, LeaveCode.CASUAL, 2027).entitled == 12        # no carry forward
    assert balance(db, world.emp, LeaveCode.SICK, 2027).entitled == 10
    assert tasks.reset_yearly_balances(db, 2027) == 0                           # idempotent
