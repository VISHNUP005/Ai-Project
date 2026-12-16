from datetime import datetime

from sqlalchemy import Boolean, Enum, ForeignKey, String
from sqlalchemy.orm import Mapped, mapped_column, relationship

from app.database import Base, TimestampMixin, UTCDateTime
from app.enums import Role


class User(TimestampMixin, Base):
    __tablename__ = "users"

    id: Mapped[int] = mapped_column(primary_key=True)
    employee_id: Mapped[int] = mapped_column(ForeignKey("employees.id"), unique=True)
    email: Mapped[str] = mapped_column(String(150), unique=True)
    password_hash: Mapped[str] = mapped_column(String(255))              # AUTH-01
    role: Mapped[Role] = mapped_column(Enum(Role, native_enum=False, length=20), default=Role.EMPLOYEE)
    failed_attempts: Mapped[int] = mapped_column(default=0)              # AUTH-03
    locked_until: Mapped[datetime | None] = mapped_column(UTCDateTime)   # AUTH-03
    is_active: Mapped[bool] = mapped_column(Boolean, default=True)       # AUTH-06

    employee = relationship("Employee", back_populates="user")
