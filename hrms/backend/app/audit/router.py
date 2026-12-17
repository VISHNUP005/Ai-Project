from datetime import datetime
from typing import Any

from fastapi import APIRouter
from pydantic import BaseModel, ConfigDict

from app.audit import service
from app.deps import DB, AdminOnly
from app.pagination import Page, Pagination

router = APIRouter(prefix="/audit-logs", tags=["audit"])


class AuditLogOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: int
    actor_id: int | None
    action: str
    entity: str
    entity_id: int | None
    summary: dict[str, Any]
    created_at: datetime


@router.get("", response_model=Page[AuditLogOut])
def list_audit_logs(db: DB, _: AdminOnly, params: Pagination, actor_id: int | None = None,
                    action: str | None = None, date_from: datetime | None = None,
                    date_to: datetime | None = None):
    items, total = service.list_logs(db, params, actor_id, action, date_from, date_to)
    return Page[AuditLogOut](items=items, total=total, page=params.page, page_size=params.page_size)
