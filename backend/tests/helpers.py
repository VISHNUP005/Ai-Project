from datetime import date, datetime, time
from zoneinfo import ZoneInfo

from app import clock, security
from app.attendance.models import AttendanceRecord
from app.auth.models import User
from app.employees.models import Department, Employee
from app.enums import AttendanceStatus, EmployeeStatus, HolidayType, LeaveStatus, Role
from app.holidays.models import Holiday
from app.leave.models import LeaveRequest, LeaveType

PASSWORD = "Passw0rd!"
OFFICE = {"latitude": 12.9716, "longitude": 77.5946}      # the configured office location (ATT-07)
IST = ZoneInfo("Asia/Kolkata")


def at(day: str, hhmm: str = "09:30") -> None:
    """Freeze the server clock at a local (IST) date and time."""
    hour, minute = map(int, hhmm.split(":"))
    local = datetime.combine(date.fromisoformat(day), time(hour, minute), tzinfo=IST)
    clock.set_now(local.astimezone(ZoneInfo("UTC")))


def make_department(db, name="Engineering") -> Department:
    department = Department(name=name)
    db.add(department)
    db.commit()
    return department


def make_employee(db, email, role=Role.EMPLOYEE, dept=None, manager=None,
                  joining=date(2024, 1, 1)) -> Employee:
    count = db.query(Employee).count() + 1
    employee = Employee(employee_code=f"EMP{count:04d}", first_name=email.split("@")[0].title(),
                        last_name="Tester", email=email, department_id=dept.id,
                        manager_id=manager.id if manager else None, designation="Staff",
                        date_of_joining=joining, status=EmployeeStatus.ACTIVE, is_active=True)
    db.add(employee)
    db.flush()
    db.add(User(employee_id=employee.id, email=email, password_hash=security.hash_password(PASSWORD), role=role))
    db.commit()
    return employee


def auth(client, employee) -> dict:
    response = client.post("/api/v1/auth/login", json={"email": employee.email, "password": PASSWORD})
    assert response.status_code == 200, response.text
    return {"Authorization": f"Bearer {response.json()['access_token']}"}


def add_holiday(db, day: str, kind=HolidayType.PUBLIC, name="Holiday") -> Holiday:
    holiday = Holiday(holiday_date=date.fromisoformat(day), name=name, type=kind)
    db.add(holiday)
    db.commit()
    return holiday


def add_record(db, employee, day: str, status, late=False, minutes=None) -> AttendanceRecord:
    d = date.fromisoformat(day)
    start = datetime.combine(d, time(9, 30), tzinfo=IST).astimezone(ZoneInfo("UTC"))
    record = AttendanceRecord(employee_id=employee.id, work_date=d, check_in_at=start, status=status,
                              is_late=late, worked_minutes=minutes)
    db.add(record)
    db.commit()
    return record


def add_leave(db, employee, start: str, end: str, status=LeaveStatus.APPROVED, code=None, days=1.0):
    from app.enums import LeaveCode
    leave_type = db.query(LeaveType).filter_by(code=code or LeaveCode.CASUAL).one()
    request = LeaveRequest(employee_id=employee.id, leave_type_id=leave_type.id,
                           start_date=date.fromisoformat(start), end_date=date.fromisoformat(end),
                           total_days=days, reason="test", status=status)
    db.add(request)
    db.commit()
    return request


def apply_leave(client, headers, start, end, leave_type="CASUAL", **extra):
    body = {"leave_type": leave_type, "start_date": start, "end_date": end, "reason": "personal", **extra}
    return client.post("/api/v1/leave/requests", json=body, headers=headers)
