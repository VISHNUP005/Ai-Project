from fastapi import APIRouter, Response

from app.deps import DB, AdminOnly, AnyUser, HRUp, ManagerUp
from app.employees import repository as repo
from app.employees import service
from app.employees.schemas import (DepartmentCreate, DepartmentOut, DepartmentUpdate, EmployeeCreate,
                                   EmployeeOut, EmployeeUpdate, RoleChange)
from app.enums import EmployeeStatus
from app.pagination import Page, Pagination

departments_router = APIRouter(prefix="/departments", tags=["departments"])
router = APIRouter(prefix="/employees", tags=["employees"])


@departments_router.get("", response_model=list[DepartmentOut])
def list_departments(db: DB, _: AnyUser):
    return repo.list_departments(db)


@departments_router.post("", response_model=DepartmentOut, status_code=201)
def create_department(data: DepartmentCreate, db: DB, actor: HRUp):
    return service.create_department(db, actor, data)


@departments_router.put("/{department_id}", response_model=DepartmentOut)
def update_department(department_id: int, data: DepartmentUpdate, db: DB, actor: HRUp):
    return service.update_department(db, actor, department_id, data)


@departments_router.delete("/{department_id}", status_code=204)
def delete_department(department_id: int, db: DB, actor: HRUp):
    service.delete_department(db, actor, department_id)
    return Response(status_code=204)


@router.get("", response_model=Page[EmployeeOut])
def list_employees(db: DB, actor: ManagerUp, params: Pagination, department_id: int | None = None,
                   status: EmployeeStatus | None = None, q: str | None = None):
    items, total = service.list_employees(db, actor, params, department_id, status, q)
    return Page[EmployeeOut](items=items, total=total, page=params.page, page_size=params.page_size)


@router.post("", response_model=EmployeeOut, status_code=201)
def create_employee(data: EmployeeCreate, db: DB, actor: HRUp):
    return service.create_employee(db, actor, data)


@router.get("/{employee_id}", response_model=EmployeeOut)
def get_employee(employee_id: int, db: DB, actor: AnyUser):
    return service.get_employee(db, actor, employee_id)


@router.put("/{employee_id}", response_model=EmployeeOut)
def update_employee(employee_id: int, data: EmployeeUpdate, db: DB, actor: HRUp):
    return service.update_employee(db, actor, employee_id, data)


@router.post("/{employee_id}/terminate", response_model=EmployeeOut)
def terminate_employee(employee_id: int, db: DB, actor: HRUp):
    return service.terminate_employee(db, actor, employee_id)


@router.post("/{employee_id}/role", response_model=EmployeeOut)
def change_role(employee_id: int, data: RoleChange, db: DB, actor: AdminOnly):
    return service.change_role(db, actor, employee_id, data.role)


@router.get("/{employee_id}/reports", response_model=list[EmployeeOut])
def direct_reports(employee_id: int, db: DB, actor: ManagerUp):
    return service.direct_reports(db, actor, employee_id)
