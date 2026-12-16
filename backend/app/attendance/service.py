"""Attendance: check-in / check-out (ATT-01 .. ATT-15)."""
from datetime import date, datetime, timedelta

from sqlalchemy.orm import Session

from app import clock
from app.attendance import geo
from app.attendance import repository as repo
from app.attendance.models import AttendanceRecord
from app.attendance.schemas import AttendanceOut, CheckInRequest, CheckOutRequest
from app.audit import service as audit
from app.config import settings
from app.dates import daterange, is_weekly_off
from app.deps import CurrentUser
from app.employees import repository as employee_repo
from app.enums import AttendanceStatus, WorkMode
from app.errors import AppError
from app.holidays import repository as holiday_repo
from app.leave import repository as leave_repo
from app.pagination import PageParams, paginate

MAX_RANGE_DAYS = 366


def classify(worked_minutes: int) -> AttendanceStatus:
    """ATT-11: >=480 PRESENT, 240..479 HALF_DAY, <240 ABSENT."""
    if worked_minutes >= settings.full_day_minutes:
        return AttendanceStatus.PRESENT
    if worked_minutes >= settings.half_day_minutes:
        return AttendanceStatus.HALF_DAY
    return AttendanceStatus.ABSENT


def _assert_inside_geofence(latitude: float | None, longitude: float | None) -> None:
    """ATT-07: OFFICE check-in needs coordinates within 200 m of the configured office."""
    if latitude is None or longitude is None:
        raise AppError(422, "OUTSIDE_GEOFENCE", "Location is required for OFFICE check-in")
    distance = geo.haversine_meters(latitude, longitude, settings.office_latitude, settings.office_longitude)
    if distance > settings.geofence_radius_meters:
        raise AppError(422, "OUTSIDE_GEOFENCE", "You are outside the office geofence",
                       {"distance_meters": round(distance), "allowed_meters": settings.geofence_radius_meters})


def check_in(db: Session, actor: CurrentUser, data: CheckInRequest) -> AttendanceRecord:
    employee = actor.employee
    now = clock.now_utc()                                      # ATT-15: server clock only
    local_now = clock.to_local(now)
    work_date = local_now.date()

    if repo.get_for_day(db, employee.id, work_date):           # ATT-01
        raise AppError(409, "ALREADY_CHECKED_IN", "You have already checked in today")

    non_working = holiday_repo.get_public_by_date(db, work_date) is not None or is_weekly_off(work_date)
    if non_working and work_date not in settings.approved_working_days:   # ATT-04
        raise AppError(422, "NON_WORKING_DAY", "Check-in is not allowed on a holiday or weekly off")

    if leave_repo.approved_covering(db, employee.id, work_date):          # ATT-05
        raise AppError(409, "INVALID_STATE", "You are on approved leave today")

    if data.work_mode == WorkMode.OFFICE:                                 # ATT-07
        _assert_inside_geofence(data.latitude, data.longitude)

    limit = datetime.combine(work_date, settings.shift_start, tzinfo=settings.tz) \
        + timedelta(minutes=settings.grace_minutes)
    is_late = local_now > limit                                           # ATT-08

    record = repo.add(db, AttendanceRecord(
        employee_id=employee.id, work_date=work_date, check_in_at=now,
        check_in_lat=data.latitude, check_in_lng=data.longitude,
        work_mode=data.work_mode, is_late=is_late))                       # ATT-06
    audit.log(db, actor.user.id, "ATTENDANCE_CHECK_IN", "attendance", record.id,
              {"work_date": work_date.isoformat(), "work_mode": data.work_mode.value, "is_late": is_late})
    db.commit()
    return record


def check_out(db: Session, actor: CurrentUser, data: CheckOutRequest) -> AttendanceRecord:
    now = clock.now_utc()
    local_now = clock.to_local(now)
    record = repo.get_for_day(db, actor.employee.id, local_now.date())

    if record is None:                                                    # ATT-02
        raise AppError(409, "NOT_CHECKED_IN", "You have not checked in today")
    if record.check_out_at is not None or record.status is not None:
        raise AppError(409, "INVALID_STATE", "Today's attendance is already closed")
    if now <= record.check_in_at:                                         # ATT-03
        raise AppError(422, "VALIDATION_ERROR", "Check-out must be later than check-in")

    record.check_out_at = now
    record.check_out_lat, record.check_out_lng = data.latitude, data.longitude
    record.worked_minutes = int((now - record.check_in_at).total_seconds() // 60)   # ATT-10
    record.status = classify(record.worked_minutes)                       # ATT-11
    record.is_early_leave = local_now.time() < settings.shift_end         # ATT-09
    audit.log(db, actor.user.id, "ATTENDANCE_CHECK_OUT", "attendance", record.id,
              {"worked_minutes": record.worked_minutes, "status": record.status.value})
    db.commit()
    return record


def today(db: Session, actor: CurrentUser) -> AttendanceRecord | None:
    return repo.get_for_day(db, actor.employee.id, clock.today_local())


def _validate_range(start: date, end: date) -> None:
    if start > end:
        raise AppError(422, "VALIDATION_ERROR", "'from' must be on or before 'to'")
    if (end - start).days + 1 > MAX_RANGE_DAYS:
        raise AppError(422, "LIMIT_EXCEEDED", "Date range cannot exceed 366 days")


def my_attendance(db: Session, actor: CurrentUser, start: date | None, end: date | None) -> list[AttendanceOut]:
    end = end or clock.today_local()
    start = start or end - timedelta(days=29)
    _validate_range(start, end)
    employee_id = actor.employee.id
    records = {r.work_date: AttendanceOut.model_validate(r) for r in repo.between(db, employee_id, start, end)}
    # LEAVE-14: approved leave shows up as ON_LEAVE on working days that have no record
    holidays = holiday_repo.public_dates_between(db, start, end)
    for leave in leave_repo.approved_between(db, [employee_id], start, end):
        for day in daterange(max(start, leave.start_date), min(end, leave.end_date)):
            if day not in records and not is_weekly_off(day) and day not in holidays:
                records[day] = AttendanceOut(id=None, employee_id=employee_id, work_date=day,
                                             status=AttendanceStatus.ON_LEAVE)
    return [records[d] for d in sorted(records)]


def team_attendance(db: Session, actor: CurrentUser, day: date | None) -> list[AttendanceRecord]:
    reports = employee_repo.direct_reports(db, actor.employee.id)
    return repo.for_employees_on(db, [e.id for e in reports], day or clock.today_local())


def list_attendance(db: Session, params: PageParams, employee_id, start, end, status):
    return paginate(db, repo.filtered(employee_id, start, end, status), params)
