"""Date helpers shared by leave, attendance and reports."""
import calendar
from datetime import date, timedelta

from app.config import settings


def daterange(start: date, end: date):
    day = start
    while day <= end:
        yield day
        day += timedelta(days=1)


def is_weekly_off(day: date) -> bool:
    return day.weekday() in settings.weekly_off


def working_days(start: date, end: date, public_holidays: set[date]) -> list[date]:
    """LEAVE-05: weekly offs and public holidays are not working days."""
    return [d for d in daterange(start, end) if not is_weekly_off(d) and d not in public_holidays]


def add_months(day: date, months: int) -> date:
    index = day.year * 12 + (day.month - 1) + months
    year, month = divmod(index, 12)
    month += 1
    return date(year, month, min(day.day, calendar.monthrange(year, month)[1]))
