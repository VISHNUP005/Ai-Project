from datetime import date

from sqlalchemy import Select, select
from sqlalchemy.orm import Session

from app.attendance.models import AttendanceRecord
from app.enums import AttendanceStatus


def get_for_day(db: Session, employee_id: int, day: date) -> AttendanceRecord | None:
    return db.scalar(select(AttendanceRecord).where(
        AttendanceRecord.employee_id == employee_id, AttendanceRecord.work_date == day))


def add(db: Session, record: AttendanceRecord) -> AttendanceRecord:
    db.add(record)
    db.flush()
    return record


def between(db: Session, employee_id: int, start: date, end: date) -> list[AttendanceRecord]:
    return list(db.scalars(select(AttendanceRecord).where(
        AttendanceRecord.employee_id == employee_id, AttendanceRecord.work_date >= start,
        AttendanceRecord.work_date <= end).order_by(AttendanceRecord.work_date)))


def between_for_employees(db: Session, employee_ids: list[int], start: date, end: date) -> list[AttendanceRecord]:
    if not employee_ids:
        return []
    return list(db.scalars(select(AttendanceRecord).where(
        AttendanceRecord.employee_id.in_(employee_ids), AttendanceRecord.work_date >= start,
        AttendanceRecord.work_date <= end)))


def for_employees_on(db: Session, employee_ids: list[int], day: date) -> list[AttendanceRecord]:
    return between_for_employees(db, employee_ids, day, day)


def filtered(employee_id: int | None, start: date | None, end: date | None,
             status: AttendanceStatus | None) -> Select:
    stmt = select(AttendanceRecord).order_by(AttendanceRecord.work_date.desc(), AttendanceRecord.id.desc())
    if employee_id is not None:
        stmt = stmt.where(AttendanceRecord.employee_id == employee_id)
    if start:
        stmt = stmt.where(AttendanceRecord.work_date >= start)
    if end:
        stmt = stmt.where(AttendanceRecord.work_date <= end)
    if status:
        stmt = stmt.where(AttendanceRecord.status == status)
    return stmt


def open_records_up_to(db: Session, day: date) -> list[AttendanceRecord]:
    """Records with a check-in but no check-out and no final status, on or before `day` (ATT-13)."""
    return list(db.scalars(select(AttendanceRecord).where(
        AttendanceRecord.work_date <= day, AttendanceRecord.check_out_at.is_(None),
        AttendanceRecord.status.is_(None))))
