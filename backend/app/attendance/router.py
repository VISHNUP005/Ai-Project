from datetime import date

from fastapi import APIRouter, Query

from app.attendance import service
from app.attendance.schemas import (AttendanceOut, CheckInRequest, CheckInResponse, CheckOutRequest,
                                    CheckOutResponse, NotCheckedIn, RegularizationApprove,
                                    RegularizationCreate, RegularizationOut, RegularizationReject)
from app.deps import DB, AnyUser, HRUp, ManagerUp
from app.enums import AttendanceStatus, RegularizationStatus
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


@router.post("/regularizations", response_model=RegularizationOut, status_code=201)
def create_regularization(data: RegularizationCreate, db: DB, actor: AnyUser):
    return service.create_regularization(db, actor, data)


@router.get("/regularizations", response_model=list[RegularizationOut])
def list_regularizations(db: DB, actor: AnyUser, status: RegularizationStatus | None = None):
    return service.list_regularizations(db, actor, status)


@router.post("/regularizations/{request_id}/approve", response_model=RegularizationOut)
def approve_regularization(request_id: int, db: DB, actor: ManagerUp, data: RegularizationApprove | None = None):
    return service.decide_regularization(db, actor, request_id, True, data.remark if data else None)


@router.post("/regularizations/{request_id}/reject", response_model=RegularizationOut)
def reject_regularization(request_id: int, data: RegularizationReject, db: DB, actor: ManagerUp):
    return service.decide_regularization(db, actor, request_id, False, data.remark)
