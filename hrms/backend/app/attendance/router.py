from datetime import date

from fastapi import APIRouter, Query

from app.attendance import service
from app.attendance.schemas import (AttendanceOut, CheckInRequest, CheckInResponse, CheckOutRequest,
                                    CheckOutResponse, NotCheckedIn)
from app.deps import DB, AnyUser, HRUp, ManagerUp
from app.enums import AttendanceStatus
from app.pagination import Page, Pagination

router = APIRouter(prefix="/attendance", tags=["attendance"])


@router.post("/check-in", response_model=CheckInResponse, status_code=201)
def check_in(data: CheckInRequest, db: DB, actor: AnyUser):
    return service.check_in(db, actor, data)


@router.post("/check-out", response_model=CheckOutResponse)
def check_out(data: CheckOutRequest, db: DB, actor: AnyUser):
    return service.check_out(db, actor, data)


@router.get("/today", response_model=AttendanceOut | NotCheckedIn)
def today(db: DB, actor: AnyUser):
    record = service.today(db, actor)
    return AttendanceOut.model_validate(record) if record else NotCheckedIn()


@router.get("/me", response_model=list[AttendanceOut])
def my_attendance(db: DB, actor: AnyUser, from_: date | None = Query(None, alias="from"),
                  to: date | None = None):
    return service.my_attendance(db, actor, from_, to)


@router.get("/team", response_model=list[AttendanceOut])
def team_attendance(db: DB, actor: ManagerUp, day: date | None = Query(None, alias="date")):
    return service.team_attendance(db, actor, day)


@router.get("", response_model=Page[AttendanceOut])
def list_attendance(db: DB, actor: HRUp, params: Pagination, employee_id: int | None = None,
                    from_: date | None = Query(None, alias="from"), to: date | None = None,
                    status: AttendanceStatus | None = None):
    items, total = service.list_attendance(db, params, employee_id, from_, to, status)
    return Page[AttendanceOut](items=[AttendanceOut.model_validate(i) for i in items], total=total,
                               page=params.page, page_size=params.page_size)
