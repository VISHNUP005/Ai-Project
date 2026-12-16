"""Login, lockout and password change (AUTH-01 .. AUTH-03, AUTH-06)."""
from datetime import timedelta

from sqlalchemy.orm import Session

from app import clock, security
from app.audit import service as audit
from app.auth import repository as repo
from app.auth.schemas import MeResponse, TokenResponse
from app.config import settings
from app.deps import CurrentUser
from app.errors import AppError


def _fail_login(db: Session, user, email: str, reason: str) -> None:
    audit.log(db, user.id if user else None, "LOGIN_FAILED", "user", user.id if user else None,
              {"email": email, "reason": reason})
    db.commit()
    raise AppError(401, "UNAUTHENTICATED", "Invalid email or password")


def login(db: Session, email: str, password: str) -> TokenResponse:
    now = clock.now_utc()
    email = email.strip().lower()
    user = repo.get_by_email(db, email)

    if user is None or not user.is_active:                       # AUTH-06
        _fail_login(db, user, email, "unknown_or_inactive")

    if user.locked_until and user.locked_until > now:            # AUTH-03
        audit.log(db, user.id, "LOGIN_FAILED", "user", user.id, {"email": email, "reason": "locked"})
        db.commit()
        raise AppError(401, "ACCOUNT_LOCKED", "Account is locked. Try again later.",
                       {"locked_until": user.locked_until.isoformat()})

    if not security.verify_password(password, user.password_hash):   # AUTH-01
        user.failed_attempts += 1
        reason = f"bad_password_{user.failed_attempts}"
        if user.failed_attempts >= settings.max_failed_attempts:     # AUTH-03
            user.locked_until = now + timedelta(minutes=settings.lock_minutes)
            user.failed_attempts = 0
            reason = "bad_password_account_locked"
        _fail_login(db, user, email, reason)

    user.failed_attempts = 0
    user.locked_until = None
    token = security.create_access_token(user.id, user.role.value, user.employee_id, now)  # AUTH-02
    db.commit()
    return TokenResponse(access_token=token, expires_in=settings.token_minutes * 60,
                         role=user.role, employee_id=user.employee_id)


def me(current: CurrentUser) -> MeResponse:
    return MeResponse(user_id=current.user.id, email=current.user.email, role=current.role,
                      employee=current.employee)


def change_password(db: Session, current: CurrentUser, old_password: str, new_password: str) -> None:
    if not security.verify_password(old_password, current.user.password_hash):
        raise AppError(422, "VALIDATION_ERROR", "Old password is incorrect")
    if old_password == new_password:
        raise AppError(422, "VALIDATION_ERROR", "New password must differ from the old password")
    current.user.password_hash = security.hash_password(new_password)
    audit.log(db, current.user.id, "PASSWORD_CHANGED", "user", current.user.id)
    db.commit()
