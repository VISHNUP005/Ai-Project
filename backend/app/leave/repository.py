from datetime import date, datetime

from sqlalchemy import and_, or_, select
from sqlalchemy.orm import Session

from app.employees.models import Employee
from app.enums import LeaveCode, LeaveStatus
from app.leave.models import LeaveBalance, LeaveRequest, LeaveType

_ACTIVE = (LeaveStatus.PENDING, LeaveStatus.APPROVED)


# ---- types ----
def list_types(db: Session) -> list[LeaveType]:
    return list(db.scalars(select(LeaveType).order_by(LeaveType.id)))


def get_type(db: Session, type_id: int) -> LeaveType | None:
    return db.get(LeaveType, type_id)


def get_type_by_code(db: Session, code: LeaveCode) -> LeaveType | None:
    return db.scalar(select(LeaveType).where(LeaveType.code == code))


def add_type(db: Session, leave_type: LeaveType) -> LeaveType:
    db.add(leave_type)
    db.flush()
    return leave_type


# ---- balances ----
def get_balance(db: Session, employee_id: int, leave_type_id: int, year: int) -> LeaveBalance | None:
    return db.scalar(select(LeaveBalance).where(
        LeaveBalance.employee_id == employee_id, LeaveBalance.leave_type_id == leave_type_id,
        LeaveBalance.year == year))


def list_balances(db: Session, employee_id: int, year: int) -> list[LeaveBalance]:
    return list(db.scalars(select(LeaveBalance).where(
        LeaveBalance.employee_id == employee_id, LeaveBalance.year == year)))


def list_balances_for_year(db: Session, year: int) -> list[LeaveBalance]:
    return list(db.scalars(select(LeaveBalance).where(LeaveBalance.year == year)))


def add_balance(db: Session, balance: LeaveBalance) -> LeaveBalance:
    db.add(balance)
    db.flush()
    return balance


# ---- requests ----
def add_request(db: Session, request: LeaveRequest) -> LeaveRequest:
    db.add(request)
    db.flush()
    return request


def get_request(db: Session, request_id: int) -> LeaveRequest | None:
    return db.get(LeaveRequest, request_id)


def overlapping(db: Session, employee_id: int, start: date, end: date) -> LeaveRequest | None:
    """LEAVE-03: pending or approved leave of the same employee that intersects [start, end]."""
    return db.scalar(select(LeaveRequest).where(
        LeaveRequest.employee_id == employee_id, LeaveRequest.status.in_(_ACTIVE),
        LeaveRequest.start_date <= end, LeaveRequest.end_date >= start).limit(1))


def approved_covering(db: Session, employee_id: int, day: date) -> LeaveRequest | None:
    return db.scalar(select(LeaveRequest).where(
        LeaveRequest.employee_id == employee_id, LeaveRequest.status == LeaveStatus.APPROVED,
        LeaveRequest.start_date <= day, LeaveRequest.end_date >= day).limit(1))


def approved_between(db: Session, employee_ids: list[int], start: date, end: date) -> list[LeaveRequest]:
    if not employee_ids:
        return []
    return list(db.scalars(select(LeaveRequest).where(
        LeaveRequest.employee_id.in_(employee_ids), LeaveRequest.status == LeaveStatus.APPROVED,
        LeaveRequest.start_date <= end, LeaveRequest.end_date >= start)))


def mine(db: Session, employee_id: int, status: LeaveStatus | None, year: int | None) -> list[LeaveRequest]:
    stmt = select(LeaveRequest).where(LeaveRequest.employee_id == employee_id).order_by(LeaveRequest.id.desc())
    if status:
        stmt = stmt.where(LeaveRequest.status == status)
    if year:
        stmt = stmt.where(LeaveRequest.start_date >= date(year, 1, 1), LeaveRequest.start_date <= date(year, 12, 31))
    return list(db.scalars(stmt))


def for_approver(db: Session, approver_employee_id: int, hr_scope: bool,
                 status: LeaveStatus | None) -> list[LeaveRequest]:
    """LEAVE-11: direct reports; HR/ADMIN also see requests with no manager or escalated ones."""
    condition = Employee.manager_id == approver_employee_id
    if hr_scope:
        condition = or_(condition, and_(Employee.id != approver_employee_id,
                                        or_(Employee.manager_id.is_(None), LeaveRequest.is_escalated.is_(True))))
    stmt = (select(LeaveRequest).join(Employee, Employee.id == LeaveRequest.employee_id)
            .where(condition).order_by(LeaveRequest.id.desc()))
    if status:
        stmt = stmt.where(LeaveRequest.status == status)
    return list(db.scalars(stmt))


def pending_created_before(db: Session, cutoff: datetime) -> list[LeaveRequest]:
    return list(db.scalars(select(LeaveRequest).where(
        LeaveRequest.status == LeaveStatus.PENDING, LeaveRequest.is_escalated.is_(False),
        LeaveRequest.created_at < cutoff)))
