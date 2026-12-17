"""Holiday calendar (HOL-01 .. HOL-04). HR manages it; everyone can read it."""
from sqlalchemy.orm import Session

from app import clock
from app.audit import service as audit
from app.deps import CurrentUser
from app.errors import AppError
from app.holidays import repository as repo
from app.holidays.models import Holiday
from app.holidays.schemas import HolidayCreate, HolidayUpdate


def list_holidays(db: Session, year: int | None) -> list[Holiday]:
    return repo.list_by_year(db, year or clock.today_local().year)


def _get_or_404(db: Session, holiday_id: int) -> Holiday:
    holiday = repo.get(db, holiday_id)
    if holiday is None:
        raise AppError(404, "NOT_FOUND", "Holiday not found")
    return holiday


def _assert_editable(holiday: Holiday) -> None:
    # HOL-04: past holidays cannot be edited or deleted
    if holiday.holiday_date < clock.today_local():
        raise AppError(409, "INVALID_STATE", "Past holidays cannot be modified")


def create_holiday(db: Session, actor: CurrentUser, data: HolidayCreate) -> Holiday:
    if repo.get_by_date(db, data.holiday_date):  # HOL-03
        raise AppError(409, "DUPLICATE", "A holiday already exists on this date")
    holiday = repo.add(db, Holiday(**data.model_dump()))
    audit.log(db, actor.user.id, "HOLIDAY_CREATED", "holiday", holiday.id, data.model_dump(mode="json"))
    db.commit()
    return holiday


def update_holiday(db: Session, actor: CurrentUser, holiday_id: int, data: HolidayUpdate) -> Holiday:
    holiday = _get_or_404(db, holiday_id)
    _assert_editable(holiday)
    changes = data.model_dump(exclude_unset=True)
    new_date = changes.get("holiday_date")
    if new_date and new_date != holiday.holiday_date and repo.get_by_date(db, new_date):  # HOL-03
        raise AppError(409, "DUPLICATE", "A holiday already exists on this date")
    for key, value in changes.items():
        setattr(holiday, key, value)
    audit.log(db, actor.user.id, "HOLIDAY_UPDATED", "holiday", holiday.id, data.model_dump(mode="json", exclude_unset=True))
    db.commit()
    return holiday


def delete_holiday(db: Session, actor: CurrentUser, holiday_id: int) -> None:
    holiday = _get_or_404(db, holiday_id)
    _assert_editable(holiday)
    audit.log(db, actor.user.id, "HOLIDAY_DELETED", "holiday", holiday.id,
              {"holiday_date": holiday.holiday_date.isoformat(), "name": holiday.name})
    repo.delete(db, holiday)
    db.commit()
