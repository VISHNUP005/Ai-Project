"""Demo data: 1 admin, 1 HR, 3 managers, 12 employees, 3 departments, holidays, leave types and balances.

Usage (after `uv run alembic upgrade head`):   uv run python seed.py
All demo users share one password: $HRMS_SEED_PASSWORD, or "Passw0rd!" when unset. DEMO DATA ONLY.
"""
import os
import sys
from datetime import date, timedelta

import app.models  # noqa: F401
from app import clock, security
from app.auth import repository as user_repo
from app.auth.models import User
from app.database import SessionLocal
from app.employees import repository as employee_repo
from app.employees.models import Department, Employee
from app.enums import HolidayType, Role
from app.holidays.models import Holiday
from app.jobs import tasks
from app.leave import service as leave_service

PASSWORD = os.environ.get("HRMS_SEED_PASSWORD", "Passw0rd!")

DEPARTMENTS = ["Engineering", "Human Resources", "Sales"]

# (first, last, designation, department, role, manager key, joined-days-ago or fixed date)
PEOPLE = {
    "admin":  ("Asha", "Menon", "System Administrator", "Human Resources", Role.ADMIN, None, date(2021, 4, 1)),
    "hr":     ("Hari", "Krishnan", "HR Executive", "Human Resources", Role.HR, None, date(2022, 6, 15)),
    "m_eng":  ("Meera", "Nair", "Engineering Manager", "Engineering", Role.MANAGER, "admin", date(2021, 9, 1)),
    "m_sal":  ("Rahul", "Verma", "Sales Manager", "Sales", Role.MANAGER, "admin", date(2022, 1, 10)),
    "m_hr":   ("Priya", "Iyer", "HR Manager", "Human Resources", Role.MANAGER, "admin", date(2022, 3, 7)),
    "e1":  ("Arjun", "Das", "Software Engineer", "Engineering", Role.EMPLOYEE, "m_eng", date(2023, 2, 1)),
    "e2":  ("Divya", "Pillai", "Software Engineer", "Engineering", Role.EMPLOYEE, "m_eng", date(2023, 8, 21)),
    "e3":  ("Karan", "Shah", "QA Engineer", "Engineering", Role.EMPLOYEE, "m_eng", date(2024, 1, 15)),
    "e4":  ("Neha", "Gupta", "Software Engineer", "Engineering", Role.EMPLOYEE, "m_eng", date(2024, 11, 4)),
    "e5":  ("Ravi", "Kumar", "Junior Engineer", "Engineering", Role.EMPLOYEE, "m_eng", "recent"),
    "e6":  ("Sneha", "Reddy", "Sales Executive", "Sales", Role.EMPLOYEE, "m_sal", date(2023, 5, 2)),
    "e7":  ("Vikram", "Singh", "Sales Executive", "Sales", Role.EMPLOYEE, "m_sal", date(2023, 10, 9)),
    "e8":  ("Anita", "Joseph", "Account Manager", "Sales", Role.EMPLOYEE, "m_sal", date(2024, 4, 22)),
    "e9":  ("Manoj", "Bhat", "Sales Trainee", "Sales", Role.EMPLOYEE, "m_sal", "recent"),
    "e10": ("Latha", "Mohan", "Recruiter", "Human Resources", Role.EMPLOYEE, "m_hr", date(2023, 3, 13)),
    "e11": ("Sanjay", "Pai", "Payroll Analyst", "Human Resources", Role.EMPLOYEE, "m_hr", date(2024, 7, 1)),
    "e12": ("Tara", "Fernandes", "HR Associate", "Human Resources", Role.EMPLOYEE, "m_hr", date(2025, 2, 17)),
}

HOLIDAYS = [(1, 1, "New Year's Day", HolidayType.PUBLIC), (1, 26, "Republic Day", HolidayType.PUBLIC),
            (5, 1, "Labour Day", HolidayType.PUBLIC), (8, 15, "Independence Day", HolidayType.PUBLIC),
            (10, 2, "Gandhi Jayanti", HolidayType.PUBLIC), (12, 25, "Christmas Day", HolidayType.PUBLIC),
            (3, 4, "Regional Festival (optional)", HolidayType.OPTIONAL),
            (11, 9, "Regional Festival (optional)", HolidayType.OPTIONAL)]


def main() -> int:
    today = clock.today_local()
    with SessionLocal() as db:
        if db.query(Employee).count():
            print("Database already has employees; refusing to seed twice.")
            return 1
        leave_service.ensure_leave_types(db)
        departments = {}
        for name in DEPARTMENTS:
            departments[name] = employee_repo.add_department(db, Department(name=name))
        created: dict[str, Employee] = {}
        for key, (first, last, title, dept, role, manager_key, joined) in PEOPLE.items():
            joined = today - timedelta(days=60) if joined == "recent" else joined
            email = f"{first}.{last}@example.com".lower()
            employee = employee_repo.add(db, Employee(
                employee_code=employee_repo.next_employee_code(db), first_name=first, last_name=last,
                email=email, department_id=departments[dept].id, designation=title, date_of_joining=joined,
                manager_id=created[manager_key].id if manager_key else None))
            user_repo.add(db, User(employee_id=employee.id, email=email, role=role,
                                   password_hash=security.hash_password(PASSWORD)))
            created[key] = employee
        for month, day, name, kind in HOLIDAYS:
            db.add(Holiday(holiday_date=date(today.year, month, day), name=name, type=kind))
        db.commit()
        tasks.reset_yearly_balances(db, today.year)
        print(f"Seeded {len(created)} employees, {len(DEPARTMENTS)} departments, {len(HOLIDAYS)} holidays.")
        print("Logins (password from HRMS_SEED_PASSWORD or the demo default):")
        for key in ("admin", "hr", "m_eng", "e1"):
            print(f"  {key:<6} {created[key].email}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
