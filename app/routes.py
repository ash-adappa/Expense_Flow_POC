"""Route handlers for the expenses API."""

from datetime import datetime
from decimal import Decimal

from fastapi import APIRouter, Depends, HTTPException, status
from sqlalchemy import select, update
from sqlalchemy.orm import Session

from app.db import get_db
from app.insights import generate_insight
from app.models import Expense, ExpenseStatus
from app.schemas import ExpenseCreate, ExpenseOut

router = APIRouter(prefix="/expenses", tags=["expenses"])
reports_router = APIRouter(prefix="/reports", tags=["reports"])


@router.post("", response_model=ExpenseOut, status_code=status.HTTP_201_CREATED)
def create_expense(payload: ExpenseCreate, db: Session = Depends(get_db)) -> Expense:
    """Submit a new expense in its original currency, normalised to base (INR) on write."""
    # TODO: call app.fx.fetch_fx_rate(payload.original_currency, "INR") and use the
    # real rate here instead of assuming parity.
    fx_rate = Decimal("1")
    base_amount_minor = payload.original_amount_minor

    expense = Expense(
        description=payload.description,
        category=payload.category,
        submitted_by=payload.submitted_by,
        original_amount_minor=payload.original_amount_minor,
        original_currency=payload.original_currency,
        base_amount_minor=base_amount_minor,
        fx_rate=fx_rate,
        status=ExpenseStatus.PENDING,
    )
    db.add(expense)
    db.commit()
    db.refresh(expense)
    return expense


@router.get("", response_model=list[ExpenseOut])
def list_expenses(
    status: ExpenseStatus | None = None,
    category: str | None = None,
    db: Session = Depends(get_db),
) -> list[Expense]:
    """List expenses, optionally filtered by status and/or category."""
    query = select(Expense)
    if status is not None:
        query = query.where(Expense.status == status)
    if category is not None:
        query = query.where(Expense.category == category)
    return list(db.execute(query).scalars().all())


@router.get("/{expense_id}", response_model=ExpenseOut)
def get_expense(expense_id: int, db: Session = Depends(get_db)) -> Expense:
    """Fetch a single expense by id, or 404 if it doesn't exist."""
    expense = db.get(Expense, expense_id)
    if expense is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Expense not found")
    return expense


def _decide(
    expense_id: int, new_status: ExpenseStatus, db: Session
) -> Expense:
    """Transition an expense from PENDING to a terminal status, race-safe."""
    result = db.execute(
        update(Expense)
        .where(Expense.id == expense_id, Expense.status == ExpenseStatus.PENDING)
        .values(status=new_status, decided_at=datetime.now())
    )
    db.commit()

    if result.rowcount == 0:
        expense = db.get(Expense, expense_id)
        if expense is None:
            raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Expense not found")
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail=f"Expense already {expense.status.value.lower()}",
        )

    return db.get(Expense, expense_id)


@router.post("/{expense_id}/approve", response_model=ExpenseOut)
def approve_expense(expense_id: int, db: Session = Depends(get_db)) -> Expense:
    """Approve a pending expense. 404 if missing, 409 if already decided."""
    return _decide(expense_id, ExpenseStatus.APPROVED, db)


@router.post("/{expense_id}/reject", response_model=ExpenseOut)
def reject_expense(expense_id: int, db: Session = Depends(get_db)) -> Expense:
    """Reject a pending expense. 404 if missing, 409 if already decided."""
    return _decide(expense_id, ExpenseStatus.REJECTED, db)


@reports_router.get("/insights")
def get_insights(db: Session = Depends(get_db)) -> dict[str, dict]:
    """Generate natural-language spending insights across all expenses."""
    expenses = list(db.execute(select(Expense)).scalars().all())
    expense_dicts = [
        {
            "amount_base_minor": e.base_amount_minor,
            "category": e.category,
            "status": e.status.value,
        }
        for e in expenses
    ]
    return {"insight": generate_insight(expense_dicts)}
