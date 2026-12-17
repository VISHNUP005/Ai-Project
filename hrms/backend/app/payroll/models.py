from datetime import date

from sqlalchemy import Date, Float, ForeignKey
from sqlalchemy.orm import Mapped, mapped_column

from app.database import Base, TimestampMixin


class SalaryStructure(TimestampMixin, Base):
    """Payroll STUB: table exists, no business logic (requirements section 9)."""
    __tablename__ = "salary_structures"

    id: Mapped[int] = mapped_column(primary_key=True)
    employee_id: Mapped[int] = mapped_column(ForeignKey("employees.id"), unique=True)
    basic: Mapped[float] = mapped_column(Float)
    hra: Mapped[float] = mapped_column(Float, default=0)
    allowances: Mapped[float] = mapped_column(Float, default=0)
    effective_from: Mapped[date] = mapped_column(Date)
