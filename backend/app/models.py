"""Imports every model so SQLAlchemy mappers and Alembic see all tables."""
from app.attendance.models import AttendanceRecord, RegularizationRequest  # noqa: F401
from app.audit.models import AuditLog  # noqa: F401
from app.auth.models import User  # noqa: F401
from app.employees.models import Department, Employee  # noqa: F401
from app.holidays.models import Holiday  # noqa: F401
from app.leave.models import LeaveBalance, LeaveRequest, LeaveType  # noqa: F401
from app.payroll.models import SalaryStructure  # noqa: F401
