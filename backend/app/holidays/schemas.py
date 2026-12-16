from datetime import date

from pydantic import BaseModel, ConfigDict, Field

from app.enums import HolidayType


class HolidayCreate(BaseModel):
    holiday_date: date
    name: str = Field(min_length=1, max_length=100)
    type: HolidayType


class HolidayUpdate(BaseModel):
    holiday_date: date | None = None
    name: str | None = Field(default=None, min_length=1, max_length=100)
    type: HolidayType | None = None


class HolidayOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: int
    holiday_date: date
    name: str
    type: HolidayType
