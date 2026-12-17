from datetime import date

from pydantic import BaseModel, ConfigDict, EmailStr, Field

from app.enums import EmployeeStatus, Role


class DepartmentCreate(BaseModel):
    name: str = Field(min_length=1, max_length=100)
    description: str | None = Field(default=None, max_length=255)


class DepartmentUpdate(BaseModel):
    name: str | None = Field(default=None, min_length=1, max_length=100)
    description: str | None = Field(default=None, max_length=255)


class DepartmentOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: int
    name: str
    description: str | None


class EmployeeCreate(BaseModel):
    first_name: str = Field(min_length=1, max_length=60)
    last_name: str = Field(min_length=1, max_length=60)
    email: EmailStr
    phone: str | None = Field(default=None, max_length=20)
    department_id: int
    manager_id: int | None = None
    designation: str = Field(min_length=1, max_length=100)
    date_of_joining: date
    role: Role = Role.EMPLOYEE
    initial_password: str = Field(min_length=8, max_length=72)


class EmployeeUpdate(BaseModel):
    first_name: str | None = Field(default=None, min_length=1, max_length=60)
    last_name: str | None = Field(default=None, min_length=1, max_length=60)
    email: EmailStr | None = None
    phone: str | None = Field(default=None, max_length=20)
    department_id: int | None = None
    manager_id: int | None = None
    designation: str | None = Field(default=None, min_length=1, max_length=100)
    date_of_joining: date | None = None
    status: EmployeeStatus | None = None


class RoleChange(BaseModel):
    role: Role


class EmployeeOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: int
    employee_code: str
    first_name: str
    last_name: str
    email: str
    phone: str | None
    department_id: int
    manager_id: int | None
    designation: str
    date_of_joining: date
    status: EmployeeStatus
    is_active: bool
    role: Role | None
