from pydantic import BaseModel

from app.enums import LeaveCode


class AttendanceSummaryRow(BaseModel):
    employee_id: int
    employee_code: str
    name: str
    department_id: int
    working_days: int
    present: int
    half_day: int
    absent: int
    incomplete: int
    late: int
    leave_days: int


class LeaveBalanceRow(BaseModel):
    employee_id: int
    employee_code: str
    name: str
    leave_type: LeaveCode
    year: int
    entitled: float
    used: float
    pending: float
    available: float
