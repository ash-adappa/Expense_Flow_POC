"""Pydantic request/response models for the expenses API."""

from datetime import datetime
from decimal import Decimal

from pydantic import BaseModel, ConfigDict, Field, field_validator

from app.models import ExpenseStatus


class ExpenseCreate(BaseModel):
    """Payload for submitting a new expense, in its original currency."""

    description: str = Field(min_length=1, max_length=255)
    category: str = Field(min_length=1, max_length=100)
    submitted_by: str = Field(min_length=1, max_length=255)
    original_amount_minor: int = Field(gt=0)
    original_currency: str = Field(min_length=3, max_length=3)

    @field_validator("original_currency")
    @classmethod
    def uppercase_currency(cls, value: str) -> str:
        """Normalise the currency code to uppercase and reject non-letter codes."""
        value = value.upper()
        if not value.isalpha():
            raise ValueError("currency must be a 3-letter alphabetic code")
        return value


class ExpenseOut(BaseModel):
    """Full representation of an expense, including its base-currency amount."""

    model_config = ConfigDict(from_attributes=True)

    id: int
    description: str
    category: str
    submitted_by: str
    original_amount_minor: int
    original_currency: str
    base_amount_minor: int
    fx_rate: Decimal
    status: ExpenseStatus
    submitted_at: datetime
    decided_at: datetime | None
