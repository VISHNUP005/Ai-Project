from datetime import date, datetime

from sqlalchemy import Boolean, Date, Enum, Float, ForeignKey, String, UniqueConstraint
from sqlalchemy.orm import Mapped, mapped_column

from app.database import Base, TimestampMixin, UTCDateTime
from app.enums import AttendanceStatus, RegularizationStatus, WorkMode


class AttendanceRecord(TimestampMixin, Base):
    __tablename__ = "attendance_records"
    __table_args__ = (UniqueConstraint("employee_id", "work_date"),)     # ATT-01

    id: Mapped[int] = mapped_column(primary_key=True)
    employee_id: Mapped[int] = mapped_column(ForeignKey("employees.id"))
    work_date: Mapped[date] = mapped_column(Date)
    check_in_at: Mapped[datetime] = mapped_column(UTCDateTime)
    check_out_at: Mapped[datetime | None] = mapped_column(UTCDateTime)
    check_in_lat: Mapped[float | None] = mapped_column(Float)
    check_in_lng: Mapped[float | None] = mapped_column(Float)
    check_out_lat: Mapped[float | None] = mapped_column(Float)
    check_out_lng: Mapped[float | None] = mapped_column(Float)
    work_mode: Mapped[WorkMode] = mapped_column(Enum(WorkMode, native_enum=False, length=20),
                                                default=WorkMode.OFFICE)  # ATT-06
    worked_minutes: Mapped[int | None] = mapped_column()                 # ATT-10
    # NULL while the day is still open (checked in, not yet checked out)
    status: Mapped[AttendanceStatus | None] = mapped_column(
        Enum(AttendanceStatus, native_enum=False, length=20))            # ATT-11
    is_late: Mapped[bool] = mapped_column(Boolean, default=False)        # ATT-08
    is_early_leave: Mapped[bool] = mapped_column(Boolean, default=False) # ATT-09
    is_regularized: Mapped[bool] = mapped_column(Boolean, default=False)
    flag: Mapped[str | None] = mapped_column(String(30))                 # ATT-13


class RegularizationRequest(TimestampMixin, Base):
    """Employee request to correct a day's attendance (REG-01 .. REG-08)."""
    __tablename__ = "regularization_requests"

    id: Mapped[int] = mapped_column(primary_key=True)
    employee_id: Mapped[int] = mapped_column(ForeignKey("employees.id"))
    work_date: Mapped[date] = mapped_column(Date)
    requested_check_in: Mapped[datetime] = mapped_column(UTCDateTime)    # REG-02
    requested_check_out: Mapped[datetime] = mapped_column(UTCDateTime)   # REG-02
    reason: Mapped[str] = mapped_column(String(500))                     # REG-01
    status: Mapped[RegularizationStatus] = mapped_column(
        Enum(RegularizationStatus, native_enum=False, length=20), default=RegularizationStatus.PENDING)
    approver_id: Mapped[int | None] = mapped_column(ForeignKey("employees.id"))   # REG-04
    decision_remark: Mapped[str | None] = mapped_column(String(255))     # REG-08
    decided_at: Mapped[datetime | None] = mapped_column(UTCDateTime)
