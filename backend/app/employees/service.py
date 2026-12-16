"""Departments and employees (EMP-01 .. EMP-07), plus role changes."""
from sqlalchemy.orm import Session

from app import clock, security
from app.audit import service as audit
from app.auth import repository as user_repo
from app.auth.models import User
from app.deps import CurrentUser
from app.employees import repository as repo
from app.employees.models import Department, Employee
from app.employees.schemas import (DepartmentCreate, DepartmentUpdate, EmployeeCreate, EmployeeUpdate)
from app.enums import EmployeeStatus, Role
from app.errors import AppError
from app.pagination import PageParams, paginate
from app.roles import at_least


# ---------------- departments ----------------
def create_department(db: Session, actor: CurrentUser, data: DepartmentCreate) -> Department:
    if repo.get_department_by_name(db, data.name):
        raise AppError(409, "DUPLICATE", "Department name already exists")
    department = repo.add_department(db, Department(name=data.name, description=data.description))
    audit.log(db, actor.user.id, "DEPARTMENT_CREATED", "department", department.id, {"name": data.name})
    db.commit()
    return department


def _department_or_404(db: Session, department_id: int) -> Department:
    department = repo.get_department(db, department_id)
    if department is None:
        raise AppError(404, "NOT_FOUND", "Department not found")
    return department


def update_department(db: Session, actor: CurrentUser, department_id: int, data: DepartmentUpdate) -> Department:
    department = _department_or_404(db, department_id)
    changes = data.model_dump(exclude_unset=True)
    new_name = changes.get("name")
    if new_name and new_name.lower() != department.name.lower() and repo.get_department_by_name(db, new_name):
        raise AppError(409, "DUPLICATE", "Department name already exists")
    for key, value in changes.items():
        setattr(department, key, value)
    audit.log(db, actor.user.id, "DEPARTMENT_UPDATED", "department", department.id, changes)
    db.commit()
    return department


def delete_department(db: Session, actor: CurrentUser, department_id: int) -> None:
    department = _department_or_404(db, department_id)
    if repo.count_active_in_department(db, department_id) > 0:   # EMP-07
        raise AppError(409, "INVALID_STATE", "Department still has active employees")
    audit.log(db, actor.user.id, "DEPARTMENT_DELETED", "department", department.id, {"name": department.name})
    repo.delete_department(db, department)
    db.commit()


# ---------------- employees ----------------
def _employee_or_404(db: Session, employee_id: int) -> Employee:
    employee = repo.get(db, employee_id)
    if employee is None:
        raise AppError(404, "NOT_FOUND", "Employee not found")
    return employee


def _assert_manager_valid(db: Session, manager_id: int, employee_id: int | None) -> None:
    """EMP-03/EMP-04: manager exists, is active, is not the employee, and creates no cycle."""
    if employee_id is not None and manager_id == employee_id:
        raise AppError(422, "VALIDATION_ERROR", "An employee cannot be their own manager")
    manager = repo.get(db, manager_id)
    if manager is None or not manager.is_active:
        raise AppError(422, "VALIDATION_ERROR", "Manager does not exist or is not active")
    if employee_id is not None:
        seen, cursor = set(), manager
        while cursor is not None and cursor.id not in seen:
            if cursor.id == employee_id:
                raise AppError(422, "VALIDATION_ERROR", "Manager chain would contain a cycle")
            seen.add(cursor.id)
            cursor = repo.get(db, cursor.manager_id) if cursor.manager_id else None


def create_employee(db: Session, actor: CurrentUser, data: EmployeeCreate) -> Employee:
    if data.role in (Role.HR, Role.ADMIN) and actor.role != Role.ADMIN:
        raise AppError(403, "FORBIDDEN", "Only ADMIN can create HR or ADMIN users")
    email = data.email.lower()
    if repo.get_by_email(db, email) or user_repo.get_by_email(db, email):   # EMP-02
        raise AppError(409, "DUPLICATE", "Email already in use")
    if repo.get_department(db, data.department_id) is None:
        raise AppError(422, "VALIDATION_ERROR", "Department does not exist")
    if data.manager_id is not None:
        _assert_manager_valid(db, data.manager_id, None)
    if data.date_of_joining > clock.today_local():                          # EMP-05
        raise AppError(422, "VALIDATION_ERROR", "date_of_joining cannot be in the future")

    employee = repo.add(db, Employee(
        employee_code=repo.next_employee_code(db),                          # EMP-01
        first_name=data.first_name, last_name=data.last_name, email=email, phone=data.phone,
        department_id=data.department_id, manager_id=data.manager_id, designation=data.designation,
        date_of_joining=data.date_of_joining, status=EmployeeStatus.ACTIVE, is_active=True))
    user_repo.add(db, User(employee_id=employee.id, email=email,
                           password_hash=security.hash_password(data.initial_password), role=data.role))
    audit.log(db, actor.user.id, "EMPLOYEE_CREATED", "employee", employee.id,
              {"employee_code": employee.employee_code, "role": data.role.value})
    db.commit()
    db.refresh(employee)
    return employee


def can_view(actor: CurrentUser, target: Employee) -> bool:
    return (at_least(actor.role, Role.HR) or target.id == actor.employee.id
            or target.manager_id == actor.employee.id)


def get_employee(db: Session, actor: CurrentUser, employee_id: int) -> Employee:
    employee = _employee_or_404(db, employee_id)
    if not can_view(actor, employee):
        raise AppError(403, "FORBIDDEN", "You cannot view this employee")
    return employee


def list_employees(db: Session, actor: CurrentUser, params: PageParams, department_id=None, status=None, q=None):
    manager_filter = None if at_least(actor.role, Role.HR) else actor.employee.id   # managers see their team
    stmt = repo.filtered(department_id=department_id, status=status, q=q, manager_id=manager_filter)
    return paginate(db, stmt, params)


def update_employee(db: Session, actor: CurrentUser, employee_id: int, data: EmployeeUpdate) -> Employee:
    employee = _employee_or_404(db, employee_id)
    changes = data.model_dump(exclude_unset=True)

    if changes.get("email"):
        email = changes["email"].lower()
        existing = repo.get_by_email(db, email)
        existing_user = user_repo.get_by_email(db, email)
        if (existing and existing.id != employee.id) or (existing_user and existing_user.employee_id != employee.id):
            raise AppError(409, "DUPLICATE", "Email already in use")                 # EMP-02
        changes["email"] = email
    if "department_id" in changes:
        if changes["department_id"] is None or repo.get_department(db, changes["department_id"]) is None:
            raise AppError(422, "VALIDATION_ERROR", "Department does not exist")
    if changes.get("manager_id") is not None:
        _assert_manager_valid(db, changes["manager_id"], employee.id)
    if changes.get("date_of_joining") and changes["date_of_joining"] > clock.today_local():  # EMP-05
        raise AppError(422, "VALIDATION_ERROR", "date_of_joining cannot be in the future")
    if changes.get("status") == EmployeeStatus.TERMINATED:                              # EMP-06
        raise AppError(422, "VALIDATION_ERROR", "Use the terminate endpoint to terminate an employee")
    for required in ("first_name", "last_name", "designation", "date_of_joining", "status"):
        if required in changes and changes[required] is None:
            raise AppError(422, "VALIDATION_ERROR", f"{required} cannot be null")

    for key, value in changes.items():
        setattr(employee, key, value)
    if "email" in changes and employee.user:
        employee.user.email = changes["email"]
    audit.log(db, actor.user.id, "EMPLOYEE_UPDATED", "employee", employee.id,
              {k: (v.isoformat() if hasattr(v, "isoformat") else getattr(v, "value", v)) for k, v in changes.items()})
    db.commit()
    return employee


def terminate_employee(db: Session, actor: CurrentUser, employee_id: int) -> Employee:
    """EMP-06: never hard-delete; mark TERMINATED and deactivate the login (AUTH-06)."""
    employee = _employee_or_404(db, employee_id)
    if employee.status == EmployeeStatus.TERMINATED:
        raise AppError(409, "INVALID_STATE", "Employee is already terminated")
    employee.status = EmployeeStatus.TERMINATED
    employee.is_active = False
    if employee.user:
        employee.user.is_active = False
    audit.log(db, actor.user.id, "EMPLOYEE_TERMINATED", "employee", employee.id)
    db.commit()
    return employee


def change_role(db: Session, actor: CurrentUser, employee_id: int, role: Role) -> Employee:
    employee = _employee_or_404(db, employee_id)
    if employee.id == actor.employee.id:
        raise AppError(409, "INVALID_STATE", "You cannot change your own role")
    if employee.user is None:
        raise AppError(409, "INVALID_STATE", "Employee has no user account")
    previous = employee.user.role
    employee.user.role = role
    audit.log(db, actor.user.id, "ROLE_CHANGED", "employee", employee.id,
              {"from": previous.value, "to": role.value})
    db.commit()
    return employee


def direct_reports(db: Session, actor: CurrentUser, employee_id: int) -> list[Employee]:
    _employee_or_404(db, employee_id)
    if not at_least(actor.role, Role.HR) and employee_id != actor.employee.id:
        raise AppError(403, "FORBIDDEN", "You can only list your own direct reports")
    return repo.direct_reports(db, employee_id)
