"""Background job bodies. Each takes a session and explicit dates so they are easy to test (section 6)."""
from datetime import date, datetime, timedelta

from sqlalchemy.orm import Session

from app.attendance import repository as attendance_repo
from app.audit import service as audit
from app.dates import add_months
from app.employees import repository as employee_repo
from app.enums import AttendanceStatus, LeaveCode
from app.leave import repository as leave_repo
from app.leave import service as leave_service
from app.leave.models import LeaveBalance


def close_open_attendance(db: Session, day: date) -> int:
    """ATT-13: checked in but never checked out -> INCOMPLETE + MISSING_CHECKOUT."""
    records = attendance_repo.open_records_up_to(db, day)
    for record in records:
        record.status = AttendanceStatus.INCOMPLETE
        record.flag = "MISSING_CHECKOUT"
        audit.log(db, None, "ATTENDANCE_AUTO_CLOSED", "attendance", record.id,
                  {"work_date": record.work_date.isoformat()})
    db.commit()
    return len(records)


def accrue_earned_leave(db: Session, on_date: date) -> int:
    """Monthly: +1.25 EARNED for employees with 6+ months of service (LEAVE-16)."""
    earned = leave_repo.get_type_by_code(db, LeaveCode.EARNED)
    count = 0
    for employee in employee_repo.active_employees(db):
        if add_months(employee.date_of_joining, leave_service.MIN_SERVICE_MONTHS_FOR_EARNED) <= on_date:
            balance = leave_service.get_or_create_balance(db, employee.id, earned, on_date.year)
            balance.entitled += leave_service.EARNED_MONTHLY_ACCRUAL
            count += 1
    db.commit()
    return count


def reset_yearly_balances(db: Session, year: int) -> int:
    """Create balances for `year`; EARNED carries forward up to its limit. Idempotent."""
    created = 0
    for employee in employee_repo.active_employees(db):
        for leave_type in leave_repo.list_types(db):
            if leave_repo.get_balance(db, employee.id, leave_type.id, year):
                continue
            carry = 0.0
            previous = leave_repo.get_balance(db, employee.id, leave_type.id, year - 1)
            if previous and leave_type.carry_forward_limit > 0:
                carry = min(max(previous.entitled - previous.used - previous.pending, 0.0),
                            leave_type.carry_forward_limit)
            leave_repo.add_balance(db, LeaveBalance(
                employee_id=employee.id, leave_type_id=leave_type.id, year=year,
                entitled=leave_service.initial_entitled(leave_type) + carry, used=0.0, pending=0.0))
            created += 1
    db.commit()
    return created


def escalate_pending_leaves(db: Session, now: datetime) -> int:
    """LEAVE-15: pending for more than 7 days -> flagged for HR."""
    cutoff = now - timedelta(days=leave_service.ESCALATION_AFTER_DAYS)
    requests = leave_repo.pending_created_before(db, cutoff)
    for request in requests:
        request.is_escalated = True
        audit.log(db, None, "LEAVE_ESCALATED", "leave_request", request.id)
    db.commit()
    return len(requests)
