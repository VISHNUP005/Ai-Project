"""Application settings. Values come from environment variables; no secrets live in the repo."""
import os
import secrets
from dataclasses import dataclass, field
from datetime import date, time
from zoneinfo import ZoneInfo


def _env(name: str, default: str) -> str:
    return os.environ.get(name, default)


@dataclass
class Settings:
    database_url: str = field(default_factory=lambda: _env("HRMS_DATABASE_URL", "sqlite:///./hrms.db"))
    # If HRMS_JWT_SECRET is not set a random secret is generated per process (tokens die on restart).
    jwt_secret: str = field(default_factory=lambda: _env("HRMS_JWT_SECRET", "") or secrets.token_hex(32))
    jwt_algorithm: str = "HS256"
    token_minutes: int = 60                 # AUTH-02
    max_failed_attempts: int = 5            # AUTH-03
    lock_minutes: int = 15                  # AUTH-03
    bcrypt_rounds: int = field(default_factory=lambda: int(_env("HRMS_BCRYPT_ROUNDS", "12")))

    # Working policy (requirements section 3.3)
    timezone_name: str = "Asia/Kolkata"
    shift_start: time = time(9, 30)
    shift_end: time = time(18, 30)
    grace_minutes: int = 15
    full_day_minutes: int = 480
    half_day_minutes: int = 240
    weekly_off: tuple[int, ...] = (5, 6)    # Monday=0 ... Saturday=5, Sunday=6
    # Office geofence for OFFICE check-ins (ATT-07). Defaults are a sample location.
    office_latitude: float = field(default_factory=lambda: float(_env("HRMS_OFFICE_LAT", "12.9716")))
    office_longitude: float = field(default_factory=lambda: float(_env("HRMS_OFFICE_LNG", "77.5946")))
    geofence_radius_meters: float = 200.0
    # Dates HR has approved as working days despite being a holiday / weekly off (ATT-04)
    approved_working_days: set[date] = field(default_factory=set)

    enable_scheduler: bool = field(default_factory=lambda: _env("HRMS_ENABLE_SCHEDULER", "0") == "1")

    @property
    def tz(self) -> ZoneInfo:
        return ZoneInfo(self.timezone_name)


settings = Settings()
