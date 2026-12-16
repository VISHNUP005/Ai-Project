from sqlalchemy import Select, func, or_, select
from sqlalchemy.orm import Session

from app.employees.models import Department, Employee
from app.enums import EmployeeStatus


# ---- departments ----
def get_department(db: Session, department_id: int) -> Department | None:
    return db.get(Department, department_id)


def get_department_by_name(db: Session, name: str) -> Department | None:
    return db.scalar(select(Department).where(func.lower(Department.name) == name.lower()))


def list_departments(db: Session) -> list[Department]:
    return list(db.scalars(select(Department).order_by(Department.name)))


def add_department(db: Session, department: Department) -> Department:
    db.add(department)
    db.flush()
    return department


def delete_department(db: Session, department: Department) -> None:
    db.delete(department)


def count_active_in_department(db: Session, department_id: int) -> int:
    return db.scalar(select(func.count()).select_from(Employee).where(
        Employee.department_id == department_id, Employee.is_active.is_(True))) or 0


# ---- employees ----
def get(db: Session, employee_id: int) -> Employee | None:
    return db.get(Employee, employee_id)


def get_by_email(db: Session, email: str) -> Employee | None:
    return db.scalar(select(Employee).where(func.lower(Employee.email) == email.lower()))


def next_employee_code(db: Session) -> str:
    """EMP-01: EMP + 4 digits, sequential."""
    last = db.scalar(select(func.max(Employee.employee_code)))
    number = int(last[3:]) + 1 if last else 1
    return f"EMP{number:04d}"


def add(db: Session, employee: Employee) -> Employee:
    db.add(employee)
    db.flush()
    return employee


def filtered(department_id: int | None = None, status: EmployeeStatus | None = None,
             q: str | None = None, manager_id: int | None = None) -> Select:
    stmt = select(Employee).order_by(Employee.employee_code)
    if department_id is not None:
        stmt = stmt.where(Employee.department_id == department_id)
    if status is not None:
        stmt = stmt.where(Employee.status == status)
    if manager_id is not None:
        stmt = stmt.where(Employee.manager_id == manager_id)
    if q:
        like = f"%{q.lower()}%"
        stmt = stmt.where(or_(func.lower(Employee.first_name).like(like),
                              func.lower(Employee.last_name).like(like),
                              func.lower(Employee.email).like(like),
                              func.lower(Employee.employee_code).like(like)))
    return stmt


def direct_reports(db: Session, manager_id: int, active_only: bool = True) -> list[Employee]:
    stmt = select(Employee).where(Employee.manager_id == manager_id).order_by(Employee.employee_code)
    if active_only:
        stmt = stmt.where(Employee.is_active.is_(True))
    return list(db.scalars(stmt))


def active_employees(db: Session, department_id: int | None = None) -> list[Employee]:
    stmt = select(Employee).where(Employee.is_active.is_(True)).order_by(Employee.employee_code)
    if department_id is not None:
        stmt = stmt.where(Employee.department_id == department_id)
    return list(db.scalars(stmt))
