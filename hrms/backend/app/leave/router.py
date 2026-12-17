from fastapi import APIRouter

from app import clock
from app.deps import DB, AnyUser, ManagerUp
from app.enums import LeaveStatus
from app.leave import repository as repo
from app.leave import service
from app.leave.schemas import (BalanceOut, DecisionIn, LeaveRequestCreate, LeaveRequestOut, LeaveTypeOut,
                               RejectIn)

router = APIRouter(prefix="/leave", tags=["leave"])


@router.get("/types", response_model=list[LeaveTypeOut])
def leave_types(db: DB, _: AnyUser):
    return repo.list_types(db)


@router.get("/balances/me", response_model=list[BalanceOut])
def my_balances(db: DB, actor: AnyUser, year: int | None = None):
    return service.balances_view(db, actor.employee.id, year or clock.today_local().year)


@router.post("/requests", response_model=LeaveRequestOut, status_code=201)
def apply_leave(data: LeaveRequestCreate, db: DB, actor: AnyUser):
    return service.apply(db, actor, data)


@router.get("/requests/me", response_model=list[LeaveRequestOut])
def my_requests(db: DB, actor: AnyUser, status: LeaveStatus | None = None, year: int | None = None):
    return service.my_requests(db, actor, status, year)


@router.get("/requests/team", response_model=list[LeaveRequestOut])
def team_requests(db: DB, actor: ManagerUp, status: LeaveStatus | None = None):
    return service.team_requests(db, actor, status)


@router.post("/requests/{request_id}/approve", response_model=LeaveRequestOut)
def approve(request_id: int, db: DB, actor: ManagerUp, data: DecisionIn | None = None):
    return service.decide(db, actor, request_id, True, data.remark if data else None)


@router.post("/requests/{request_id}/reject", response_model=LeaveRequestOut)
def reject(request_id: int, data: RejectIn, db: DB, actor: ManagerUp):
    return service.decide(db, actor, request_id, False, data.remark)


@router.post("/requests/{request_id}/cancel", response_model=LeaveRequestOut)
def cancel(request_id: int, db: DB, actor: AnyUser):
    return service.cancel(db, actor, request_id)
