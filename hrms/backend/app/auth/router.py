from fastapi import APIRouter, Response

from app.auth import service
from app.auth.schemas import ChangePasswordRequest, LoginRequest, MeResponse, TokenResponse
from app.deps import DB, AnyUser

router = APIRouter(prefix="/auth", tags=["auth"])


@router.post("/login", response_model=TokenResponse)
def login(data: LoginRequest, db: DB):
    return service.login(db, data.email, data.password)


@router.get("/me", response_model=MeResponse)
def me(current: AnyUser):
    return service.me(current)


@router.post("/change-password", status_code=204)
def change_password(data: ChangePasswordRequest, db: DB, current: AnyUser):
    service.change_password(db, current, data.old_password, data.new_password)
    return Response(status_code=204)
