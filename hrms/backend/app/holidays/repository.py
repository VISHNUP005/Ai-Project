from datetime import date

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.enums import HolidayType
from app.holidays.models import Holiday


def get(db: Session, holiday_id: int) -> Holiday | None:
    return db.get(Holiday, holiday_id)


def get_by_date(db: Session, day: date) -> Holiday | None:
    return db.scalar(select(Holiday).where(Holiday.holiday_date == day))


def get_public_by_date(db: Session, day: date) -> Holiday | None:
    return db.scalar(select(Holiday).where(Holiday.holiday_date == day, Holiday.type == HolidayType.PUBLIC))


def list_by_year(db: Session, year: int) -> list[Holiday]:
    return list(db.scalars(select(Holiday).where(
        Holiday.holiday_date >= date(year, 1, 1), Holiday.holiday_date <= date(year, 12, 31)
    ).order_by(Holiday.holiday_date)))


def public_dates_between(db: Session, start: date, end: date) -> set[date]:
    """HOL-02: only PUBLIC holidays affect attendance and leave day counting."""
    rows = db.scalars(select(Holiday.holiday_date).where(
        Holiday.type == HolidayType.PUBLIC, Holiday.holiday_date >= start, Holiday.holiday_date <= end))
    return set(rows)


def add(db: Session, holiday: Holiday) -> Holiday:
    db.add(holiday)
    db.flush()
    return holiday


def delete(db: Session, holiday: Holiday) -> None:
    db.delete(holiday)
