# HRMS — Requirements Specification (v1.0)

Purpose: a small but realistic Human Resource Management System used as the test application for the Development Context Intelligence Platform. It must be simple enough to build quickly and rich enough to have real business rules, layered code, cross-module similarity and deliberately partial features.

Status: DRAFT for approval. No code exists yet. Backend: Python 3.12, FastAPI, SQLAlchemy, SQLite. Client (later phase): Flutter.

## 1. Scope

| In scope (v1) | Out of scope (v1) |
|---|---|
| Authentication and roles | Recruitment / onboarding |
| Departments and employees | Performance reviews |
| **Attendance: check-in / check-out**, regularization | Biometric device integration |
| Leave management (types, balances, apply, approve) | Real payroll computation and tax |
| Holiday calendar | Email / SMS / push delivery |
| Basic reports | Multi-company / multi-tenant |
| Audit log | Mobile offline mode |
| Payroll **stub** only (see section 9) | File uploads (documents, photos) |

## 2. Users and roles

| Role | Description | Can do |
|---|---|---|
| `EMPLOYEE` | Regular staff | Own check-in/out, own attendance, apply/cancel own leave, view own balances and payslip stub |
| `MANAGER` | Has direct reports | Everything an employee can, plus approve/reject leave and regularization of direct reports, view team attendance |
| `HR` | HR staff | Manage employees, departments, holidays, leave policies; view all attendance and leave; run reports |
| `ADMIN` | System admin | Everything HR can, plus manage users and roles, view audit log |

A person has exactly one role. A manager is an employee whose `employee_id` appears as `manager_id` of at least one other employee.

## 3. Business rules

Each rule has a stable ID. Code and tests should reference the ID in comments/docstrings.

### 3.1 Authentication and access
| ID | Rule |
|---|---|
| AUTH-01 | Login uses `email` + `password`. Passwords are stored hashed (bcrypt). Never returned by any API. |
| AUTH-02 | Successful login returns a JWT access token valid for 60 minutes. |
| AUTH-03 | After 5 consecutive failed logins an account is locked for 15 minutes. |
| AUTH-04 | Every endpoint except `POST /auth/login` and `GET /health` requires a valid token. |
| AUTH-05 | Role checks are enforced server-side. A user may only access another employee's data if the role rules in section 2 allow it, otherwise `403`. |
| AUTH-06 | A deactivated user (`is_active=false`) cannot log in, and existing tokens are rejected. |

### 3.2 Employees and departments
| ID | Rule |
|---|---|
| EMP-01 | `employee_code` is unique, format `EMP` + 4 digits (e.g. `EMP0001`), generated sequentially. |
| EMP-02 | `email` is unique across employees. |
| EMP-03 | An employee belongs to exactly one department and has at most one manager. |
| EMP-04 | An employee cannot be their own manager and manager chains must not contain cycles. |
| EMP-05 | `date_of_joining` cannot be in the future. |
| EMP-06 | Employees are never hard-deleted. Termination sets `status = TERMINATED` and `is_active = false`. |
| EMP-07 | A department cannot be deleted while it has active employees. |

### 3.3 Attendance (check-in / check-out)
Working policy (configurable constants, defaults below):

| Constant | Default |
|---|---|
| Shift start | 09:30 |
| Shift end | 18:30 |
| Grace period | 15 minutes |
| Full-day minimum worked time | 8 hours (480 min) |
| Half-day minimum worked time | 4 hours (240 min) |
| Weekly off | Saturday, Sunday |
| Timezone for rules | Asia/Kolkata (timestamps stored in UTC) |
| Auto-close time for missing check-out | 23:59 local |

| ID | Rule |
|---|---|
| ATT-01 | An employee can check in once per calendar day. A second check-in the same day is rejected (`409`). |
| ATT-02 | Check-out requires an existing check-in for that day with no check-out. Otherwise `409`. |
| ATT-03 | Check-out time must be later than check-in time. |
| ATT-04 | Check-in is not allowed on a public holiday or weekly off unless `work_mode` is provided and the day is marked as an approved working day by HR. Otherwise `422`. |
| ATT-05 | Check-in is not allowed while the employee has an approved full-day leave covering that date (`409`). |
| ATT-06 | `work_mode` is one of `OFFICE`, `WFH`, `FIELD`. Default `OFFICE`. |
| ATT-07 | For `OFFICE`, latitude and longitude are required and must be within 200 meters of the configured office location. Otherwise `422` with code `OUTSIDE_GEOFENCE`. For `WFH` and `FIELD` location is optional and stored if given. |
| ATT-08 | Check-in later than shift start + grace period sets `is_late = true`. |
| ATT-09 | Check-out earlier than shift end sets `is_early_leave = true`. |
| ATT-10 | `worked_minutes` = check-out minus check-in, in whole minutes. |
| ATT-11 | Final day status on check-out: worked_minutes >= 480 -> `PRESENT`; 240 <= worked_minutes < 480 -> `HALF_DAY`; < 240 -> `ABSENT`. |
| ATT-12 | If a half-day leave (see LEAVE-07) covers the day, the full-day minimum becomes 240 minutes for that day and the status becomes `PRESENT` when met. |
| ATT-13 | If an employee checked in but did not check out by 23:59, a nightly job sets `status = INCOMPLETE`, `flag = MISSING_CHECKOUT`. The employee must regularize. |
| ATT-14 | Days with no record, not a holiday/weekly off/leave, are shown as `ABSENT` by the reports (not stored). |
| ATT-15 | Check-in/out times are taken from the server clock. The client cannot send them. |

### 3.4 Attendance regularization
| ID | Rule |
|---|---|
| REG-01 | An employee may request regularization for a date within the last 7 calendar days (`reason` required, 10 to 500 characters). |
| REG-02 | A request contains `requested_check_in`, `requested_check_out` (both required) and `reason`. |
| REG-03 | A request for a date that already has a `PRESENT` status is rejected (`409`). |
| REG-04 | The direct manager approves or rejects. If the employee has no manager, HR does. |
| REG-05 | A manager cannot approve their own request. It goes to HR. |
| REG-06 | On approval, the attendance record is created or updated with the requested times, ATT-08 to ATT-11 are recalculated, and `is_regularized = true`. |
| REG-07 | Maximum 3 regularization requests per employee per calendar month. |
| REG-08 | Rejected requests require a `decision_remark`. |

### 3.5 Leave
Leave types and yearly entitlement (calendar year):

| Type | Code | Entitlement | Carry forward | Notes |
|---|---|---|---|---|
| Casual | `CASUAL` | 12 days | No | Max 3 consecutive days (LEAVE-04) |
| Sick | `SICK` | 10 days | No | Document needed above 2 consecutive days (LEAVE-06) |
| Earned | `EARNED` | accrues 1.25 days/month | Up to 30 days | Not usable during first 6 months |
| Unpaid | `UNPAID` | unlimited | n/a | No balance check |

| ID | Rule |
|---|---|
| LEAVE-01 | Leave balance per employee, type and year = entitlement/accrued minus approved and pending days. |
| LEAVE-02 | `start_date` must be on or before `end_date`. Neither may be before `date_of_joining`. |
| LEAVE-03 | Leave cannot overlap another pending or approved leave of the same employee (`409`). |
| LEAVE-04 | `CASUAL` leave cannot exceed 3 consecutive working days in one request. |
| LEAVE-05 | Days are counted in working days: weekly offs and public holidays inside the range are not counted. |
| LEAVE-06 | `SICK` leave over 2 consecutive working days requires `has_medical_certificate = true`. |
| LEAVE-07 | `duration_type` is `FULL_DAY`, `FIRST_HALF` or `SECOND_HALF`. Half-day values count 0.5 day and require `start_date == end_date`. |
| LEAVE-08 | A request with insufficient balance is rejected (`422`, code `INSUFFICIENT_BALANCE`), except `UNPAID`. |
| LEAVE-09 | Past-dated leave is allowed up to 7 days back. Future-dated up to 90 days ahead. |
| LEAVE-10 | Leave status flow: `PENDING` -> `APPROVED` or `REJECTED`; `PENDING` or `APPROVED` (future-dated only) -> `CANCELLED` by the employee. No other transitions. |
| LEAVE-11 | The direct manager approves. If none, HR approves. A manager cannot approve their own leave. It goes to HR. |
| LEAVE-12 | Rejection requires a `decision_remark`. |
| LEAVE-13 | Balance is deducted when status becomes `APPROVED` (while `PENDING`, days are reserved). Cancelling or rejecting releases the days. |
| LEAVE-14 | Approved leave appears in attendance as `ON_LEAVE` for the covered dates. |
| LEAVE-15 | Leave requests that stay `PENDING` for more than 7 days are flagged `ESCALATED` to HR. |
| LEAVE-16 | Earned leave is unavailable until the employee has completed 6 months of service. |

### 3.6 Holidays
| ID | Rule |
|---|---|
| HOL-01 | HR manages the yearly holiday calendar. Each holiday has `date`, `name`, `type` (`PUBLIC`, `OPTIONAL`). |
| HOL-02 | Only `PUBLIC` holidays affect attendance and leave day counting. Optional holidays are informational. |
| HOL-03 | Holidays cannot be duplicated for the same date. |
| HOL-04 | Editing or deleting a past holiday is not allowed. |

### 3.7 Audit and general
| ID | Rule |
|---|---|
| AUD-01 | Create, update, status changes (leave, regularization), login failures and role changes are written to an audit log with `actor_id`, `action`, `entity`, `entity_id`, `timestamp` and a JSON summary. |
| AUD-02 | Audit entries cannot be modified or deleted through the API. |
| GEN-01 | All dates use ISO 8601. All timestamps are stored in UTC. |
| GEN-02 | Errors use one format: `{"code": "<ERROR_CODE>", "message": "<text>", "details": {...}}`. |
| GEN-03 | List endpoints support `page` (default 1) and `page_size` (default 20, max 100). |

## 4. Data model

Types: `int` PK autoincrement unless stated; `str(n)` max length n; all tables have `created_at`, `updated_at` (UTC).

### departments
| Column | Type | Constraints |
|---|---|---|
| id | int | PK |
| name | str(100) | unique, required |
| description | str(255) | optional |

### employees
| Column | Type | Constraints |
|---|---|---|
| id | int | PK |
| employee_code | str(10) | unique, EMP-01 |
| first_name, last_name | str(60) | required |
| email | str(150) | unique, required |
| phone | str(20) | optional |
| department_id | int | FK departments.id, required |
| manager_id | int | FK employees.id, nullable |
| designation | str(100) | required |
| date_of_joining | date | required |
| status | enum | `ACTIVE`, `ON_NOTICE`, `TERMINATED` |
| is_active | bool | default true |

### users
| Column | Type | Constraints |
|---|---|---|
| id | int | PK |
| employee_id | int | FK employees.id, unique |
| email | str(150) | unique |
| password_hash | str(255) | required |
| role | enum | `EMPLOYEE`, `MANAGER`, `HR`, `ADMIN` |
| failed_attempts | int | default 0 |
| locked_until | datetime | nullable |
| is_active | bool | default true |

### attendance_records
| Column | Type | Constraints |
|---|---|---|
| id | int | PK |
| employee_id | int | FK employees.id |
| work_date | date | unique with employee_id |
| check_in_at, check_out_at | datetime (UTC) | check_out nullable |
| check_in_lat, check_in_lng, check_out_lat, check_out_lng | float | nullable |
| work_mode | enum | `OFFICE`, `WFH`, `FIELD` |
| worked_minutes | int | nullable until check-out |
| status | enum | `PRESENT`, `HALF_DAY`, `ABSENT`, `INCOMPLETE`, `ON_LEAVE` |
| is_late, is_early_leave, is_regularized | bool | default false |
| flag | str(30) | nullable (e.g. `MISSING_CHECKOUT`) |

### regularization_requests
| Column | Type | Constraints |
|---|---|---|
| id | int | PK |
| employee_id | int | FK |
| work_date | date | required |
| requested_check_in, requested_check_out | datetime | required |
| reason | str(500) | 10 to 500 chars |
| status | enum | `PENDING`, `APPROVED`, `REJECTED` |
| approver_id | int | FK employees.id, nullable |
| decision_remark | str(255) | nullable |
| decided_at | datetime | nullable |

### leave_types
| Column | Type | Constraints |
|---|---|---|
| id | int | PK |
| code | enum | `CASUAL`, `SICK`, `EARNED`, `UNPAID` |
| name | str(50) | |
| annual_entitlement | float | |
| max_consecutive_days | int | nullable |
| carry_forward_limit | float | default 0 |

### leave_balances
| Column | Type | Constraints |
|---|---|---|
| id | int | PK |
| employee_id | int | FK |
| leave_type_id | int | FK |
| year | int | unique with employee_id, leave_type_id |
| entitled, used, pending | float | default 0 (available = entitled - used - pending) |

### leave_requests
| Column | Type | Constraints |
|---|---|---|
| id | int | PK |
| employee_id | int | FK |
| leave_type_id | int | FK |
| start_date, end_date | date | required |
| duration_type | enum | `FULL_DAY`, `FIRST_HALF`, `SECOND_HALF`, default `FULL_DAY` |
| total_days | float | computed (LEAVE-05, LEAVE-07) |
| reason | str(500) | required |
| has_medical_certificate | bool | default false |
| status | enum | `PENDING`, `APPROVED`, `REJECTED`, `CANCELLED` |
| is_escalated | bool | default false |
| approver_id | int | FK employees.id, nullable |
| decision_remark | str(255) | nullable |
| decided_at | datetime | nullable |

### holidays
| Column | Type | Constraints |
|---|---|---|
| id | int | PK |
| holiday_date | date | unique |
| name | str(100) | required |
| type | enum | `PUBLIC`, `OPTIONAL` |

### audit_logs
| Column | Type | Constraints |
|---|---|---|
| id | int | PK |
| actor_id | int | FK users.id, nullable (failed logins) |
| action | str(50) | e.g. `LEAVE_APPROVED` |
| entity, entity_id | str / int | |
| summary | JSON | |
| created_at | datetime | |

### salary_structures (payroll stub only, see section 9)
| Column | Type | Constraints |
|---|---|---|
| id | int | PK |
| employee_id | int | FK, unique |
| basic, hra, allowances | float | |
| effective_from | date | |

## 5. API specification (base path `/api/v1`)

Roles: E = employee, M = manager, H = HR, A = admin (each includes the roles above it where noted by "+").

### Auth
| Method | Path | Role | Request body | Success response |
|---|---|---|---|---|
| POST | `/auth/login` | public | `{"email": str, "password": str}` | `200 {"access_token": str, "token_type": "bearer", "expires_in": 3600, "role": enum, "employee_id": int}` |
| GET | `/auth/me` | any | none | `200` user + employee summary |
| POST | `/auth/change-password` | any | `{"old_password": str, "new_password": str}` | `204` |

### Departments and employees
| Method | Path | Role | Notes |
|---|---|---|---|
| GET | `/departments` | any | list |
| POST | `/departments` | H+ | `{"name","description"}` |
| PUT | `/departments/{id}` | H+ | |
| DELETE | `/departments/{id}` | H+ | EMP-07 |
| GET | `/employees` | M (team) / H+ (all) | filters: `department_id`, `status`, `q`; paginated |
| POST | `/employees` | H+ | creates employee and user; returns `201` |
| GET | `/employees/{id}` | self, manager of, H+ | |
| PUT | `/employees/{id}` | H+ | |
| POST | `/employees/{id}/terminate` | H+ | EMP-06 |
| GET | `/employees/{id}/reports` | M, H+ | direct reports |

### Attendance
| Method | Path | Role | Request | Response |
|---|---|---|---|---|
| POST | `/attendance/check-in` | E+ | `{"work_mode": "OFFICE"\|"WFH"\|"FIELD", "latitude": float?, "longitude": float?}` | `201 {"id","work_date","check_in_at","work_mode","is_late"}` |
| POST | `/attendance/check-out` | E+ | `{"latitude": float?, "longitude": float?}` | `200 {"id","work_date","check_in_at","check_out_at","worked_minutes","status","is_early_leave"}` |
| GET | `/attendance/today` | E+ | none | today's record or `{"status": "NOT_CHECKED_IN"}` |
| GET | `/attendance/me` | E+ | query `from`, `to` (dates) | list of records |
| GET | `/attendance/team` | M+ | query `date` | team records |
| GET | `/attendance` | H+ | filters `employee_id`, `from`, `to`, `status` | paginated list |
| POST | `/attendance/regularizations` | E+ | `{"work_date","requested_check_in","requested_check_out","reason"}` | `201` request |
| GET | `/attendance/regularizations` | E (own), M (team), H+ (all) | filter `status` | list |
| POST | `/attendance/regularizations/{id}/approve` | M+ | `{"remark"?: str}` | `200` |
| POST | `/attendance/regularizations/{id}/reject` | M+ | `{"remark": str}` | `200` |

### Leave
| Method | Path | Role | Request | Response |
|---|---|---|---|---|
| GET | `/leave/types` | any | none | list of leave types |
| GET | `/leave/balances/me` | E+ | query `year` | balances per type |
| POST | `/leave/requests` | E+ | `{"leave_type": enum, "start_date": date, "end_date": date, "duration_type": enum, "reason": str, "has_medical_certificate": bool}` | `201` request with computed `total_days` |
| GET | `/leave/requests/me` | E+ | filter `status`, `year` | list |
| GET | `/leave/requests/team` | M+ | filter `status` | pending and past team requests |
| POST | `/leave/requests/{id}/approve` | M+ | `{"remark"?: str}` | `200` |
| POST | `/leave/requests/{id}/reject` | M+ | `{"remark": str}` | `200` |
| POST | `/leave/requests/{id}/cancel` | E+ | none | `200` |

### Holidays, reports, audit
| Method | Path | Role | Notes |
|---|---|---|---|
| GET | `/holidays` | any | query `year` |
| POST / PUT / DELETE | `/holidays`, `/holidays/{id}` | H+ | HOL-01 to HOL-04 |
| GET | `/reports/attendance-summary` | H+ | query `month` (`YYYY-MM`), `department_id?` -> per employee: present, half_day, absent, late, leave days |
| GET | `/reports/leave-balances` | H+ | all employees' balances |
| GET | `/audit-logs` | A | filters `actor_id`, `action`, `from`, `to`; paginated |
| GET | `/health` | public | `{"status": "ok"}` |

### Standard errors
| HTTP | `code` | When |
|---|---|---|
| 400 | `BAD_REQUEST` | Malformed input |
| 401 | `UNAUTHENTICATED` / `ACCOUNT_LOCKED` | Missing/invalid token, locked account |
| 403 | `FORBIDDEN` | Role rule violated |
| 404 | `NOT_FOUND` | Missing entity |
| 409 | `ALREADY_CHECKED_IN`, `NOT_CHECKED_IN`, `LEAVE_OVERLAP`, `INVALID_STATE` | State conflicts |
| 422 | `VALIDATION_ERROR`, `OUTSIDE_GEOFENCE`, `INSUFFICIENT_BALANCE`, `LIMIT_EXCEEDED` | Rule violations |

## 6. Background jobs
| Job | Schedule | Behaviour |
|---|---|---|
| Close open attendance | Daily 23:59 local | ATT-13 |
| Monthly earned-leave accrual | 1st of month 00:10 | +1.25 `EARNED` for employees with 6+ months service (LEAVE-16) |
| Yearly balance reset | 1 Jan 00:05 | New balances per entitlement, carry forward per policy |
| Leave escalation | Daily 08:00 | LEAVE-15 |

## 7. Non-functional requirements
| Area | Requirement |
|---|---|
| Performance | Check-in/out responds in under 300 ms locally |
| Security | Hashed passwords, JWT, role checks on every endpoint, no secrets in the repo, config through environment variables |
| Data | SQLite for development, schema through Alembic migrations |
| Documentation | OpenAPI auto-generated at `/docs` and kept accurate |
| Testing | pytest unit tests for every business rule ID, plus API tests for each endpoint's success and main failure case |
| Code structure | Layered per module: `router.py` -> `service.py` -> `repository.py` -> `models.py`, plus `schemas.py` for request/response models |
| Seed data | Script creating 1 admin, 1 HR, 3 managers, 12 employees, 3 departments, holidays for the year, leave types and balances |

## 8. Planned backend layout
```
hrms/backend/
  app/
    main.py, config.py, database.py, security.py, errors.py
    auth/          router.py service.py repository.py models.py schemas.py
    employees/     (same five files, includes departments)
    attendance/    (same five files, includes regularization)
    leave/         (same five files)
    holidays/      (same five files)
    reports/       router.py service.py
    audit/         router.py service.py models.py
    payroll/       router.py (stub)
    jobs/          scheduler.py
  alembic/ , tests/ , seed.py , requirements via pyproject
```

## 9. Payroll stub (deliberately incomplete)
The `payroll` module exists only as a stub so the platform can be tested on features with "implementation status unknown":
- Table `salary_structures` exists (section 4).
- `GET /payroll/payslips/{employee_id}?month=YYYY-MM` is defined in the OpenAPI spec and returns `501 NOT_IMPLEMENTED`.
- Intended future rule (documented only, not implemented): payable days = present days + half days x 0.5 + paid leave days + holidays/weekly offs; deduction for each late mark beyond 3 per month equals half a day.

## 10. Test-bed scenarios for the platform (not product requirements)
These are intentional states in the sample repo so the platform can be tested against reality.

| Branch | State | What it tests |
|---|---|---|
| `main` | Everything in sections 3 to 8 except half-day leave and regularization | Baseline |
| `feature/half-day-leave` | Model + schema contain `duration_type`; service logic (LEAVE-07, ATT-12) not written | "Field exists but rule not implemented" |
| `feature/regularization-api` | Endpoints and OpenAPI contract present, service raises `NotImplementedError` | "Contract found, backend not implemented" |
| `feature/geofence` | Fully implemented, not merged to `main` | "Backend implemented, committed, not merged" |
| `main` (payroll) | Endpoint returns 501 | "Status unknown / not implemented" |

Example feature prompts to benchmark retrieval:
1. "Add a half-day option to leave application."
2. "Employees should be able to regularize a missed check-out."
3. "Block check-in when the employee is outside the office."
4. "Show late-mark count in the monthly attendance report."
5. "Generate payslip for an employee."
6. "Allow HR to add optional holidays that employees can pick."

## 11. Flutter client (later phase)
Screens: Login; Home (today's status with Check-in / Check-out button); My Attendance (month calendar); Regularization request; Apply Leave (with half-day option); My Leaves and balances; Team approvals (manager); Holidays. Pattern: Screen -> BLoC -> Repository -> ApiService -> HTTP, matching the real app's conventions.

## 12. Acceptance criteria for v1 (backend)
1. All endpoints in section 5 exist, except payroll which returns 501.
2. Every rule ID in section 3 is implemented (except those marked in section 10 for the test branches) and has at least one passing test.
3. `/docs` shows accurate request/response models.
4. The seed script creates a working demo dataset and a check-in/check-out day works end to end for an employee.
5. A repeated check-in, check-out without check-in, overlapping leave and insufficient balance each return the documented error code.

## 13. Open points to confirm
| # | Question | Default |
|---|---|---|
| 1 | Office geofence radius and test coordinates | 200 m, a fixed sample location |
| 2 | Shift times and thresholds in 3.3 | As listed |
| 3 | Include optional holiday selection (HOL-02 allows it, no booking flow in v1) | Not in v1 |
| 4 | Keep payroll as a stub? | Yes |
| 5 | Flutter client after the backend and platform core | Yes |
