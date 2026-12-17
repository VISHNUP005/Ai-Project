"""FastAPI dependencies: DB session, authenticated user, role guards (AUTH-04, AUTH-05, AUTH-06)."""
from dataclasses import dataclass
from typing import Annotated

import jwt
from fastapi import Depends
from fastapi.security import HTTPAuthorizationCredentials, HTTPBearer
from sqlalchemy.orm import Session

from app import clock, security
from app.auth.models import User
from app.database import get_db
from app.employees.models import Employee
from app.enums import Role
from app.errors import AppError
from app.roles import at_least

_bearer = HTTPBearer(auto_error=False)

DB = Annotated[Session, Depends(get_db)]


@dataclass
class CurrentUser:
    user: User
    employee: Employee

    @property
    def role(self) -> Role:
        return self.user.role


def get_current_user(db: DB, creds: HTTPAuthorizationCredentials | None = Depends(_bearer)) -> CurrentUser:
    if creds is None:
        raise AppError(401, "UNAUTHENTICATED", "Missing bearer token")
    try:
        payload = security.decode_token(creds.credentials, clock.now_utc())
        user_id = int(payload["sub"])
    except (jwt.PyJWTError, KeyError, ValueError):
        raise AppError(401, "UNAUTHENTICATED", "Invalid or expired token")
    user = db.get(User, user_id)
    employee = db.get(Employee, user.employee_id) if user else None
    if user is None or not user.is_active or employee is None or not employee.is_active:  # AUTH-06
        raise AppError(401, "UNAUTHENTICATED", "Account is not active")
    return CurrentUser(user=user, employee=employee)


def require_role(minimum: Role):
    def _check(current: CurrentUser = Depends(get_current_user)) -> CurrentUser:
        if not at_least(current.role, minimum):
            raise AppError(403, "FORBIDDEN", f"Requires role {minimum.value} or higher")
        return current
    return _check


AnyUser = Annotated[CurrentUser, Depends(get_current_user)]
ManagerUp = Annotated[CurrentUser, Depends(require_role(Role.MANAGER))]
HRUp = Annotated[CurrentUser, Depends(require_role(Role.HR))]
AdminOnly = Annotated[CurrentUser, Depends(require_role(Role.ADMIN))]
