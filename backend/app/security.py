"""Password hashing and JWT helpers (AUTH-01, AUTH-02)."""
from datetime import datetime, timedelta

import bcrypt
import jwt

from app.config import settings


def hash_password(password: str) -> str:
    return bcrypt.hashpw(password.encode(), bcrypt.gensalt(rounds=settings.bcrypt_rounds)).decode()


def verify_password(password: str, hashed: str) -> bool:
    try:
        return bcrypt.checkpw(password.encode(), hashed.encode())
    except ValueError:
        return False


def create_access_token(user_id: int, role: str, employee_id: int, now: datetime) -> str:
    exp = now + timedelta(minutes=settings.token_minutes)
    payload = {"sub": str(user_id), "role": role, "emp": employee_id,
               "iat": int(now.timestamp()), "exp": int(exp.timestamp())}
    return jwt.encode(payload, settings.jwt_secret, algorithm=settings.jwt_algorithm)


def decode_token(token: str, now: datetime) -> dict:
    """Raises jwt.PyJWTError when invalid or expired. Time claims are checked against our own
    clock (app.clock), not the system clock, so behaviour is consistent and testable."""
    payload = jwt.decode(token, settings.jwt_secret, algorithms=[settings.jwt_algorithm],
                         options={"verify_exp": False, "verify_iat": False, "verify_nbf": False})
    if int(payload["exp"]) <= int(now.timestamp()):
        raise jwt.ExpiredSignatureError("token expired")
    return payload
