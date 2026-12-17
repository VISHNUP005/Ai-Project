"""AUD-01: write audit entries. Callers commit; this only adds to the session."""
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.audit.models import AuditLog
from app.pagination import PageParams, paginate


def log(db: Session, actor_id: int | None, action: str, entity: str,
        entity_id: int | None = None, summary: dict | None = None) -> AuditLog:
    entry = AuditLog(actor_id=actor_id, action=action, entity=entity, entity_id=entity_id,
                     summary=summary or {})
    db.add(entry)
    return entry


def list_logs(db: Session, params: PageParams, actor_id=None, action=None, date_from=None, date_to=None):
    stmt = select(AuditLog).order_by(AuditLog.id.desc())
    if actor_id is not None:
        stmt = stmt.where(AuditLog.actor_id == actor_id)
    if action:
        stmt = stmt.where(AuditLog.action == action)
    if date_from:
        stmt = stmt.where(AuditLog.created_at >= date_from)
    if date_to:
        stmt = stmt.where(AuditLog.created_at < date_to)
    return paginate(db, stmt, params)
