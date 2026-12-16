"""Payroll STUB (requirements section 9): the contract exists, the implementation does not.

Intended future rule (documented only): payable days = present days + half days x 0.5 + paid leave days
+ holidays/weekly offs; each late mark beyond 3 per month deducts half a day.
"""
from fastapi import APIRouter, Query

from app.deps import AnyUser
from app.errors import AppError

router = APIRouter(prefix="/payroll", tags=["payroll"])


@router.get("/payslips/{employee_id}", responses={501: {"description": "Not implemented"}})
def get_payslip(employee_id: int, _: AnyUser, month: str = Query(pattern=r"^\d{4}-(0[1-9]|1[0-2])$")):
    raise AppError(501, "NOT_IMPLEMENTED", "Payslip generation is not implemented yet")
