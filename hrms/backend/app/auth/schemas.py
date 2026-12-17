from pydantic import BaseModel, ConfigDict, Field

from app.enums import Role


class LoginRequest(BaseModel):
    email: str
    password: str


class TokenResponse(BaseModel):
    access_token: str
    token_type: str = "bearer"
    expires_in: int
    role: Role
    employee_id: int


class EmployeeSummary(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: int
    employee_code: str
    first_name: str
    last_name: str
    department_id: int
    manager_id: int | None
    designation: str


class MeResponse(BaseModel):
    user_id: int
    email: str
    role: Role
    employee: EmployeeSummary


class ChangePasswordRequest(BaseModel):
    old_password: str
    new_password: str = Field(min_length=8, max_length=72)
