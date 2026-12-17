"""HRMS backend entry point. Run: uv run alembic upgrade head && uv run uvicorn app.main:app --reload"""
from contextlib import asynccontextmanager

from fastapi import APIRouter, FastAPI

import app.models  # noqa: F401  (register all tables)
from app.attendance.router import router as attendance_router
from app.audit.router import router as audit_router
from app.auth.router import router as auth_router
from app.config import settings
from app.database import SessionLocal
from app.employees.router import departments_router
from app.employees.router import router as employees_router
from app.errors import install_handlers
from app.holidays.router import router as holidays_router
from app.leave import service as leave_service
from app.leave.router import router as leave_router
from app.payroll.router import router as payroll_router
from app.reports.router import router as reports_router


@asynccontextmanager
async def lifespan(_: FastAPI):
    with SessionLocal() as db:
        leave_service.ensure_leave_types(db)
    scheduler = None
    if settings.enable_scheduler:
        from app.jobs.scheduler import build_scheduler
        scheduler = build_scheduler()
        scheduler.start()
    yield
    if scheduler:
        scheduler.shutdown(wait=False)


def create_app() -> FastAPI:
    application = FastAPI(title="HRMS API", version="1.0.0", lifespan=lifespan)
    install_handlers(application)

    api = APIRouter(prefix="/api/v1")

    @api.get("/health", tags=["system"])
    def health():
        return {"status": "ok"}

    for router in (auth_router, departments_router, employees_router, attendance_router, leave_router,
                   holidays_router, reports_router, audit_router, payroll_router):
        api.include_router(router)
    application.include_router(api)
    return application


app = create_app()
