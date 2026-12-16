"""Single source of 'now'. Tests freeze time with set_now(). GEN-01 / ATT-15: server clock only."""
from datetime import date, datetime, timezone

from app.config import settings

_override: datetime | None = None


def now_utc() -> datetime:
    return _override if _override is not None else datetime.now(timezone.utc)


def set_now(value: datetime | None) -> None:
    global _override
    if value is not None and value.tzinfo is None:
        raise ValueError("set_now requires a timezone-aware datetime")
    _override = value


def to_local(value: datetime) -> datetime:
    return value.astimezone(settings.tz)


def today_local() -> date:
    return to_local(now_utc()).date()
