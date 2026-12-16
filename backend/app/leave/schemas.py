from datetime import date, datetime

from pydantic import BaseModel, ConfigDict, Field

from app.enums import LeaveCode, LeaveDuration, LeaveStatus


class LeaveRequestCreate(BaseModel):
    model_config = ConfigDict(extra="forbid")

    leave_type: LeaveCode
    start_date: date
    end_date: date
    duration_type: LeaveDuration = LeaveDuration.FULL_DAY
    reason: str = Field(min_length=1, max_length=500)
    has_medical_certificate: bool = False


class DecisionIn(BaseModel):
    model_config = ConfigDict(extra="forbid")

    remark: str | None = Field(default=None, max_length=255)


class RejectIn(BaseModel):
    model_config = ConfigDict(extra="forbid")

    remark: str = Field(min_length=1, max_length=255)          # LEAVE-12


class LeaveRequestOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: int
    employee_id: int
    leave_type: LeaveCode
    start_date: date
    end_date: date
    duration_type: LeaveDuration
    total_days: float
    reason: str
    has_medical_certificate: bool
    status: LeaveStatus
    is_escalated: bool
    approver_id: int | None
    decision_remark: str | None
    decided_at: datetime | None
    created_at: datetime


class LeaveTypeOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    code: LeaveCode
    name: str
    annual_entitlement: float
    max_consecutive_days: int | None
    carry_forward_limit: float


class BalanceOut(BaseModel):
    leave_type: LeaveCode
    year: int
    entitled: float
    used: float
    pending: float
    available: float
