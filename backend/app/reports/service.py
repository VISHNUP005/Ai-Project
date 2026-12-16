"""Reports (HR and above). Absent days are computed here, never stored (ATT-14)."""
import calendar
from collections import defaultdict
from datetime import date

from sqlalchemy.orm import Session

from app import clock
from app.attendance import repository as attendance_repo
from app.dates import daterange, working_days
from app.employees import repository as employee_repo
from app.enums import AttendanceStatus
from app.holidays import repository as holiday_repo
from app.leave import repository as leave_repo
from app.leave import service as leave_service
from app.reports.schemas import AttendanceSummaryRow, LeaveBalanceRow


def attendance_summary(db: Session, month: str, department_id: int | None) -> list[AttendanceSummaryRow]:
    year, mon = int(month[:4]), int(month[5:7])
    start = date(year, mon, 1)
    end = date(year, mon, calendar.monthrange(year, mon)[1])
    last = min(end, clock.today_local())          # future days are not counted as absent

    employees = employee_repo.active_employees(db, department_id)
    ids = [e.id for e in employees]
    holidays = holiday_repo.public_dates_between(db, start, end)
    records_by_emp = defaultdict(dict)
    for record in attendance_repo.between_for_employees(db, ids, start, last):
        records_by_emp[record.employee_id][record.work_date] = record
    leave_days_by_emp = defaultdict(set)
    for leave in leave_repo.approved_between(db, ids, start, last):
        leave_days_by_emp[leave.employee_id].update(
            daterange(max(start, leave.start_date), min(last, leave.end_date)))

    rows = []
    for emp in employees:
        window_start = max(start, emp.date_of_joining)
        days = working_days(window_start, last, holidays) if window_start <= last else []
        present = half = absent = incomplete = leave_days = 0
        records = records_by_emp[emp.id]
        for day in days:
            record = records.get(day)
            if record is not None:
                if record.status == AttendanceStatus.PRESENT:
                    present += 1
                elif record.status == AttendanceStatus.HALF_DAY:
                    half += 1
                elif record.status == AttendanceStatus.ABSENT:
                    absent += 1
                elif record.status == AttendanceStatus.INCOMPLETE:
                    incomplete += 1
            elif day in leave_days_by_emp[emp.id]:
                leave_days += 1
            else:
                absent += 1                                                         # ATT-14
        rows.append(AttendanceSummaryRow(
            employee_id=emp.id, employee_code=emp.employee_code, name=f"{emp.first_name} {emp.last_name}",
            department_id=emp.department_id, working_days=len(days), present=present, half_day=half,
            absent=absent, incomplete=incomplete, late=sum(1 for r in records.values() if r.is_late),
            leave_days=leave_days))
    return rows


def leave_balances(db: Session, year: int | None) -> list[LeaveBalanceRow]:
    year = year or clock.today_local().year
    rows = []
    for emp in employee_repo.active_employees(db):
        for balance in leave_service.balances_view(db, emp.id, year):
            rows.append(LeaveBalanceRow(employee_id=emp.id, employee_code=emp.employee_code,
                                        name=f"{emp.first_name} {emp.last_name}", **balance.model_dump()))
    return rows
