# HRMS (sample application)

A small Human Resource Management System used as the test application for the Development Context
Intelligence Platform. Specification: `REQUIREMENTS.md` (business rules have stable IDs such as `ATT-08`).

## Backend (FastAPI, SQLite)
```
cd backend
uv sync
uv run alembic upgrade head          # create the database (hrms.db)
uv run python seed.py                # demo data (17 employees, holidays, balances)
uv run uvicorn app.main:app --reload # API on http://localhost:8000, docs at /docs
uv run pytest                        # tests (in-memory DB, frozen clock)
```
Demo logins use the password `Passw0rd!` (override with `HRMS_SEED_PASSWORD`), e.g.
`asha.menon@example.com` (ADMIN), `hari.krishnan@example.com` (HR), `meera.nair@example.com` (MANAGER),
`arjun.das@example.com` (EMPLOYEE). Demo data only.

Set `HRMS_JWT_SECRET` for stable tokens across restarts (a random secret is generated otherwise) and
`HRMS_ENABLE_SCHEDULER=1` to run the background jobs.

## Layout
Each module under `backend/app/<module>/` has `router.py -> service.py -> repository.py -> models.py` plus `schemas.py`.
