from fastapi import APIRouter, Query

from app.deps import DB, HRUp
from app.reports import service
from app.reports.schemas import AttendanceSummaryRow, LeaveBalanceRow

router = APIRouter(prefix="/reports", tags=["reports"])


@router.get("/attendance-summary", response_model=list[AttendanceSummaryRow])
def attendance_summary(db: DB, _: HRUp, month: str = Query(pattern=r"^\d{4}-(0[1-9]|1[0-2])$"),
                       department_id: int | None = None):
    return service.attendance_summary(db, month, department_id)


@router.get("/leave-balances", response_model=list[LeaveBalanceRow])
def leave_balances(db: DB, _: HRUp, year: int | None = None):
    return service.leave_balances(db, year)
