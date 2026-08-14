"""SQLAlchemy ORM model for the expenses table."""

import enum
from datetime import datetime
from decimal import Decimal

from sqlalchemy import CheckConstraint, Enum, Numeric, String, func, text
from sqlalchemy.orm import Mapped, mapped_column

from app.db import Base


class ExpenseStatus(str, enum.Enum):
    """Allowed states in the expense approval lifecycle."""

    PENDING = "PENDING"
    APPROVED = "APPROVED"
    REJECTED = "REJECTED"


class Expense(Base):
    """An expense submission, normalised to base currency (INR) at write time."""

    __tablename__ = "expenses"
    __table_args__ = (
        CheckConstraint(
            "original_amount_minor > 0", name="ck_expenses_amount_positive"
        ),
    )

    id: Mapped[int] = mapped_column(primary_key=True, autoincrement=True)
    description: Mapped[str] = mapped_column(String(255), nullable=False)
    category: Mapped[str] = mapped_column(String(100), nullable=False)
    submitted_by: Mapped[str] = mapped_column(String(255), nullable=False)
    original_amount_minor: Mapped[int] = mapped_column(nullable=False)
    original_currency: Mapped[str] = mapped_column(String(3), nullable=False)
    base_amount_minor: Mapped[int] = mapped_column(nullable=False)
    fx_rate: Mapped[Decimal] = mapped_column(Numeric(18, 8), nullable=False)
    # native_enum=False + create_constraint=True makes SQLAlchemy emit a CHECK
    # constraint restricting this column to the enum's values, since SQLite has
    # no native enum type (create_constraint defaults to False as of SQLAlchemy 1.4+).
    status: Mapped[ExpenseStatus] = mapped_column(
        Enum(
            ExpenseStatus,
            native_enum=False,
            create_constraint=True,
            name="ck_expenses_status_valid",
        ),
        nullable=False,
        default=ExpenseStatus.PENDING,
        server_default=text(f"'{ExpenseStatus.PENDING.value}'"),
    )
    submitted_at: Mapped[datetime] = mapped_column(
        server_default=func.now(), nullable=False
    )
    decided_at: Mapped[datetime | None] = mapped_column(default=None, nullable=True)
