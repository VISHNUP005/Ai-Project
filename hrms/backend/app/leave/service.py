"""Leave management (LEAVE-01 .. LEAVE-16)."""
from datetime import timedelta

from sqlalchemy.orm import Session

from app import clock
from app.audit import service as audit
from app.dates import add_months, working_days
from app.deps import CurrentUser
from app.employees import repository as employee_repo
from app.employees.models import Employee
from app.enums import LeaveCode, LeaveStatus, Role
from app.errors import AppError
from app.holidays import repository as holiday_repo
from app.leave import repository as repo
from app.leave.models import LeaveBalance, LeaveRequest, LeaveType
from app.leave.schemas import BalanceOut, LeaveRequestCreate
from app.roles import at_least

# (code, name, annual_entitlement, max_consecutive_days, carry_forward_limit)
DEFAULT_TYPES = [
    (LeaveCode.CASUAL, "Casual Leave", 12.0, 3, 0.0),
    (LeaveCode.SICK, "Sick Leave", 10.0, None, 0.0),
    (LeaveCode.EARNED, "Earned Leave", 15.0, None, 30.0),     # accrues 1.25 days / month
    (LeaveCode.UNPAID, "Unpaid Leave", 0.0, None, 0.0),
]
EARNED_MONTHLY_ACCRUAL = 1.25
MIN_SERVICE_MONTHS_FOR_EARNED = 6                              # LEAVE-16
SICK_CERTIFICATE_THRESHOLD_DAYS = 2                            # LEAVE-06
PAST_DAYS_ALLOWED = 7                                          # LEAVE-09
FUTURE_DAYS_ALLOWED = 90                                       # LEAVE-09
ESCALATION_AFTER_DAYS = 7                                      # LEAVE-15


def ensure_leave_types(db: Session) -> None:
    for code, name, entitlement, max_days, carry in DEFAULT_TYPES:
        if repo.get_type_by_code(db, code) is None:
            repo.add_type(db, LeaveType(code=code, name=name, annual_entitlement=entitlement,
                                        max_consecutive_days=max_days, carry_forward_limit=carry))
    db.commit()


def initial_entitled(leave_type: LeaveType) -> float:
    """EARNED starts at 0 and grows through monthly accrual; other types get the yearly entitlement."""
    return 0.0 if leave_type.code == LeaveCode.EARNED else leave_type.annual_entitlement


def get_or_create_balance(db: Session, employee_id: int, leave_type: LeaveType, year: int) -> LeaveBalance:
    balance = repo.get_balance(db, employee_id, leave_type.id, year)
    if balance is None:
        balance = repo.add_balance(db, LeaveBalance(employee_id=employee_id, leave_type_id=leave_type.id,
                                                    year=year, entitled=initial_entitled(leave_type),
                                                    used=0.0, pending=0.0))
    return balance


def balances_view(db: Session, employee_id: int, year: int) -> list[BalanceOut]:
    """Read-only view (LEAVE-01): missing rows are shown with their default values, nothing is created."""
    existing = {b.leave_type_id: b for b in repo.list_balances(db, employee_id, year)}
    out = []
    for leave_type in repo.list_types(db):
        b = existing.get(leave_type.id)
        entitled, used, pending = (b.entitled, b.used, b.pending) if b else (initial_entitled(leave_type), 0.0, 0.0)
        out.append(BalanceOut(leave_type=leave_type.code, year=year, entitled=entitled, used=used,
                              pending=pending, available=entitled - used - pending))
    return out


def count_days(db: Session, start, end) -> float:
    return float(len(working_days(start, end, holiday_repo.public_dates_between(db, start, end))))


# ---------------- apply ----------------
def apply(db: Session, actor: CurrentUser, data: LeaveRequestCreate) -> LeaveRequest:
    employee = actor.employee
    today = clock.today_local()

    if data.start_date > data.end_date:                                              # LEAVE-02
        raise AppError(422, "VALIDATION_ERROR", "start_date must be on or before end_date")
    if data.start_date < employee.date_of_joining:                                   # LEAVE-02
        raise AppError(422, "VALIDATION_ERROR", "Leave cannot start before date_of_joining")
    if data.start_date.year != data.end_date.year:
        raise AppError(422, "VALIDATION_ERROR", "A leave request cannot span two calendar years")
    if (data.start_date < today - timedelta(days=PAST_DAYS_ALLOWED)
            or data.end_date > today + timedelta(days=FUTURE_DAYS_ALLOWED)):        # LEAVE-09
        raise AppError(422, "LIMIT_EXCEEDED", "Leave can be at most 7 days in the past and 90 days ahead")

    leave_type = repo.get_type_by_code(db, data.leave_type)
    if leave_type is None:
        raise AppError(422, "VALIDATION_ERROR", "Unknown leave type")

    total_days = count_days(db, data.start_date, data.end_date)                      # LEAVE-05
    if total_days == 0:
        raise AppError(422, "VALIDATION_ERROR", "The selected range contains no working days")

    if repo.overlapping(db, employee.id, data.start_date, data.end_date):            # LEAVE-03
        raise AppError(409, "LEAVE_OVERLAP", "Overlaps with another pending or approved leave")

    if leave_type.max_consecutive_days and total_days > leave_type.max_consecutive_days:   # LEAVE-04
        raise AppError(422, "LIMIT_EXCEEDED",
                       f"{leave_type.code.value} leave cannot exceed {leave_type.max_consecutive_days} "
                       "consecutive working days")

    if (leave_type.code == LeaveCode.SICK and total_days > SICK_CERTIFICATE_THRESHOLD_DAYS
            and not data.has_medical_certificate):                                   # LEAVE-06
        raise AppError(422, "VALIDATION_ERROR", "Sick leave over 2 working days needs a medical certificate")

    if (leave_type.code == LeaveCode.EARNED
            and data.start_date < add_months(employee.date_of_joining, MIN_SERVICE_MONTHS_FOR_EARNED)):  # LEAVE-16
        raise AppError(422, "VALIDATION_ERROR", "Earned leave needs 6 months of service")

    balance = get_or_create_balance(db, employee.id, leave_type, data.start_date.year)
    if leave_type.code != LeaveCode.UNPAID and total_days > balance.entitled - balance.used - balance.pending:  # LEAVE-08
        raise AppError(422, "INSUFFICIENT_BALANCE", "Not enough leave balance",
                       {"available": balance.entitled - balance.used - balance.pending, "requested": total_days})

    request = repo.add_request(db, LeaveRequest(
        employee_id=employee.id, leave_type_id=leave_type.id, start_date=data.start_date,
        end_date=data.end_date, total_days=total_days, reason=data.reason,
        has_medical_certificate=data.has_medical_certificate, status=LeaveStatus.PENDING))
    balance.pending += total_days                                                    # LEAVE-13: days reserved
    audit.log(db, actor.user.id, "LEAVE_APPLIED", "leave_request", request.id,
              {"leave_type": leave_type.code.value, "total_days": total_days})
    db.commit()
    db.refresh(request)
    return request


# ---------------- decisions ----------------
def can_decide(actor: CurrentUser, requester: Employee, request: LeaveRequest) -> bool:
    """LEAVE-11: direct manager decides; HR/ADMIN when there is no manager or the request is escalated.
    Nobody decides their own request."""
    if actor.employee.id == requester.id:
        return False
    if requester.manager_id == actor.employee.id:
        return True
    return at_least(actor.role, Role.HR) and (requester.manager_id is None or request.is_escalated)


def _pending_request_for_decision(db: Session, actor: CurrentUser, request_id: int):
    request = repo.get_request(db, request_id)
    if request is None:
        raise AppError(404, "NOT_FOUND", "Leave request not found")
    requester = employee_repo.get(db, request.employee_id)
    if not can_decide(actor, requester, request):
        raise AppError(403, "FORBIDDEN", "You are not the approver for this request")
    if request.status != LeaveStatus.PENDING:                                        # LEAVE-10
        raise AppError(409, "INVALID_STATE", f"Request is already {request.status.value}")
    return request


def decide(db: Session, actor: CurrentUser, request_id: int, approve: bool, remark: str | None) -> LeaveRequest:
    request = _pending_request_for_decision(db, actor, request_id)
    balance = get_or_create_balance(db, request.employee_id, request.type, request.start_date.year)
    balance.pending -= request.total_days
    if approve:
        balance.used += request.total_days                                           # LEAVE-13
        request.status = LeaveStatus.APPROVED
    else:
        request.status = LeaveStatus.REJECTED                                        # days released
    request.approver_id = actor.employee.id
    request.decision_remark = remark
    request.decided_at = clock.now_utc()
    audit.log(db, actor.user.id, "LEAVE_APPROVED" if approve else "LEAVE_REJECTED", "leave_request",
              request.id, {"remark": remark})
    db.commit()
    return request


def cancel(db: Session, actor: CurrentUser, request_id: int) -> LeaveRequest:
    request = repo.get_request(db, request_id)
    if request is None or request.employee_id != actor.employee.id:
        raise AppError(404, "NOT_FOUND", "Leave request not found")
    if request.status not in (LeaveStatus.PENDING, LeaveStatus.APPROVED):            # LEAVE-10
        raise AppError(409, "INVALID_STATE", f"A {request.status.value} request cannot be cancelled")
    if request.status == LeaveStatus.APPROVED and request.start_date <= clock.today_local():
        raise AppError(409, "INVALID_STATE", "Approved leave can only be cancelled before it starts")
    balance = get_or_create_balance(db, request.employee_id, request.type, request.start_date.year)
    if request.status == LeaveStatus.PENDING:
        balance.pending -= request.total_days
    else:
        balance.used -= request.total_days                                           # LEAVE-13: release
    request.status = LeaveStatus.CANCELLED
    audit.log(db, actor.user.id, "LEAVE_CANCELLED", "leave_request", request.id)
    db.commit()
    return request


# ---------------- queries ----------------
def my_requests(db: Session, actor: CurrentUser, status: LeaveStatus | None, year: int | None):
    return repo.mine(db, actor.employee.id, status, year)


def team_requests(db: Session, actor: CurrentUser, status: LeaveStatus | None):
    return repo.for_approver(db, actor.employee.id, at_least(actor.role, Role.HR), status)
