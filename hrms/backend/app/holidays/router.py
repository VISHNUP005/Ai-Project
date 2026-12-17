from fastapi import APIRouter, Response

from app.deps import DB, AnyUser, HRUp
from app.holidays import service
from app.holidays.schemas import HolidayCreate, HolidayOut, HolidayUpdate

router = APIRouter(prefix="/holidays", tags=["holidays"])


@router.get("", response_model=list[HolidayOut])
def list_holidays(db: DB, _: AnyUser, year: int | None = None):
    return service.list_holidays(db, year)


@router.post("", response_model=HolidayOut, status_code=201)
def create_holiday(data: HolidayCreate, db: DB, actor: HRUp):
    return service.create_holiday(db, actor, data)


@router.put("/{holiday_id}", response_model=HolidayOut)
def update_holiday(holiday_id: int, data: HolidayUpdate, db: DB, actor: HRUp):
    return service.update_holiday(db, actor, holiday_id, data)


@router.delete("/{holiday_id}", status_code=204)
def delete_holiday(holiday_id: int, db: DB, actor: HRUp):
    service.delete_holiday(db, actor, holiday_id)
    return Response(status_code=204)
