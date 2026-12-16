from datetime import date, datetime

from sqlalchemy import Boolean, Date, Enum, Float, ForeignKey, String, UniqueConstraint
from sqlalchemy.orm import Mapped, mapped_column, relationship

from app.database import Base, TimestampMixin, UTCDateTime
from app.enums import LeaveCode, LeaveDuration, LeaveStatus


class LeaveType(TimestampMixin, Base):
    __tablename__ = "leave_types"

    id: Mapped[int] = mapped_column(primary_key=True)
    code: Mapped[LeaveCode] = mapped_column(Enum(LeaveCode, native_enum=False, length=20), unique=True)
    name: Mapped[str] = mapped_column(String(50))
    annual_entitlement: Mapped[float] = mapped_column(Float)
    max_consecutive_days: Mapped[int | None] = mapped_column()           # LEAVE-04
    carry_forward_limit: Mapped[float] = mapped_column(Float, default=0)


class LeaveBalance(TimestampMixin, Base):
    """available = entitled - used - pending (LEAVE-01)."""
    __tablename__ = "leave_balances"
    __table_args__ = (UniqueConstraint("employee_id", "leave_type_id", "year"),)

    id: Mapped[int] = mapped_column(primary_key=True)
    employee_id: Mapped[int] = mapped_column(ForeignKey("employees.id"))
    leave_type_id: Mapped[int] = mapped_column(ForeignKey("leave_types.id"))
    year: Mapped[int] = mapped_column()
    entitled: Mapped[float] = mapped_column(Float, default=0)
    used: Mapped[float] = mapped_column(Float, default=0)
    pending: Mapped[float] = mapped_column(Float, default=0)


class LeaveRequest(TimestampMixin, Base):
    __tablename__ = "leave_requests"

    id: Mapped[int] = mapped_column(primary_key=True)
    employee_id: Mapped[int] = mapped_column(ForeignKey("employees.id"))
    leave_type_id: Mapped[int] = mapped_column(ForeignKey("leave_types.id"))
    start_date: Mapped[date] = mapped_column(Date)
    end_date: Mapped[date] = mapped_column(Date)
    duration_type: Mapped[LeaveDuration] = mapped_column(
        Enum(LeaveDuration, native_enum=False, length=20), default=LeaveDuration.FULL_DAY,
        server_default=LeaveDuration.FULL_DAY.value)                     # LEAVE-07
    total_days: Mapped[float] = mapped_column(Float)                     # LEAVE-05
    reason: Mapped[str] = mapped_column(String(500))
    has_medical_certificate: Mapped[bool] = mapped_column(Boolean, default=False)  # LEAVE-06
    status: Mapped[LeaveStatus] = mapped_column(
        Enum(LeaveStatus, native_enum=False, length=20), default=LeaveStatus.PENDING)  # LEAVE-10
    is_escalated: Mapped[bool] = mapped_column(Boolean, default=False)   # LEAVE-15
    approver_id: Mapped[int | None] = mapped_column(ForeignKey("employees.id"))
    decision_remark: Mapped[str | None] = mapped_column(String(255))     # LEAVE-12
    decided_at: Mapped[datetime | None] = mapped_column(UTCDateTime)

    type = relationship("LeaveType", lazy="joined")

    @property
    def leave_type(self) -> LeaveCode:
        return self.type.code
