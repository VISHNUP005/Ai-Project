from datetime import date, datetime
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field

from app.enums import AttendanceStatus, RegularizationStatus, WorkMode


class CheckInRequest(BaseModel):
    # extra="forbid": the client can never send its own times (ATT-15)
    model_config = ConfigDict(extra="forbid")

    work_mode: WorkMode = WorkMode.OFFICE                              # ATT-06
    latitude: float | None = Field(default=None, ge=-90, le=90)
    longitude: float | None = Field(default=None, ge=-180, le=180)


class CheckOutRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    latitude: float | None = Field(default=None, ge=-90, le=90)
    longitude: float | None = Field(default=None, ge=-180, le=180)


class CheckInResponse(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: int
    work_date: date
    check_in_at: datetime
    work_mode: WorkMode
    is_late: bool


class CheckOutResponse(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: int
    work_date: date
    check_in_at: datetime
    check_out_at: datetime
    worked_minutes: int
    status: AttendanceStatus
    is_early_leave: bool


class AttendanceOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: int | None
    employee_id: int
    work_date: date
    check_in_at: datetime | None = None
    check_out_at: datetime | None = None
    check_in_lat: float | None = None
    check_in_lng: float | None = None
    check_out_lat: float | None = None
    check_out_lng: float | None = None
    work_mode: WorkMode | None = None
    worked_minutes: int | None = None
    status: AttendanceStatus | None = None          # null while the day is open (checked in only)
    is_late: bool = False
    is_early_leave: bool = False
    is_regularized: bool = False
    flag: str | None = None


class NotCheckedIn(BaseModel):
    status: Literal["NOT_CHECKED_IN"] = "NOT_CHECKED_IN"


class RegularizationCreate(BaseModel):
    model_config = ConfigDict(extra="forbid")

    work_date: date
    requested_check_in: datetime
    requested_check_out: datetime
    reason: str = Field(min_length=10, max_length=500)               # REG-01


class RegularizationApprove(BaseModel):
    model_config = ConfigDict(extra="forbid")

    remark: str | None = Field(default=None, max_length=255)


class RegularizationReject(BaseModel):
    model_config = ConfigDict(extra="forbid")

    remark: str = Field(min_length=1, max_length=255)                # REG-08


class RegularizationOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: int
    employee_id: int
    work_date: date
    requested_check_in: datetime
    requested_check_out: datetime
    reason: str
    status: RegularizationStatus
    approver_id: int | None
    decision_remark: str | None
    decided_at: datetime | None
