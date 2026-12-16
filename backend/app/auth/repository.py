from sqlalchemy import select
from sqlalchemy.orm import Session

from app.auth.models import User


def get_by_email(db: Session, email: str) -> User | None:
    return db.scalar(select(User).where(User.email == email))


def get_by_employee_id(db: Session, employee_id: int) -> User | None:
    return db.scalar(select(User).where(User.employee_id == employee_id))


def add(db: Session, user: User) -> User:
    db.add(user)
    db.flush()
    return user
