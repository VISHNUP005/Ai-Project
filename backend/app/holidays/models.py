from datetime import date

from sqlalchemy import Date, Enum, String
from sqlalchemy.orm import Mapped, mapped_column

from app.database import Base, TimestampMixin
from app.enums import HolidayType


class Holiday(TimestampMixin, Base):
    __tablename__ = "holidays"

    id: Mapped[int] = mapped_column(primary_key=True)
    holiday_date: Mapped[date] = mapped_column(Date, unique=True)        # HOL-03
    name: Mapped[str] = mapped_column(String(100))
    type: Mapped[HolidayType] = mapped_column(Enum(HolidayType, native_enum=False, length=20))
