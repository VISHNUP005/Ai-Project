"""APScheduler wiring (enabled with HRMS_ENABLE_SCHEDULER=1). Schedules follow requirements section 6."""
from apscheduler.schedulers.background import BackgroundScheduler

from app import clock
from app.config import settings
from app.database import SessionLocal
from app.jobs import tasks


def _run(fn, *args_factory):
    def wrapper():
        with SessionLocal() as db:
            fn(db, *[f() for f in args_factory])
    return wrapper


def build_scheduler() -> BackgroundScheduler:
    scheduler = BackgroundScheduler(timezone=settings.tz)
    scheduler.add_job(_run(tasks.close_open_attendance, clock.today_local),
                      "cron", hour=23, minute=59, id="close_open_attendance")
    scheduler.add_job(_run(tasks.accrue_earned_leave, clock.today_local),
                      "cron", day=1, hour=0, minute=10, id="accrue_earned_leave")
    scheduler.add_job(_run(tasks.reset_yearly_balances, lambda: clock.today_local().year),
                      "cron", month=1, day=1, hour=0, minute=5, id="reset_yearly_balances")
    scheduler.add_job(_run(tasks.escalate_pending_leaves, clock.now_utc),
                      "cron", hour=8, minute=0, id="escalate_pending_leaves")
    return scheduler
