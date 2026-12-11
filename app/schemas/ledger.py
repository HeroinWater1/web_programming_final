import re
from datetime import date
from decimal import Decimal
from typing import Annotated, Self

from pydantic import (
    AfterValidator,
    BaseModel,
    BeforeValidator,
    ConfigDict,
    Field,
    StringConstraints,
    field_validator,
    model_validator,
)


def _require_calendar_date(value: object) -> object:
    if type(value) is date or (
        isinstance(value, str) and re.fullmatch(r"[0-9]{4}-[0-9]{2}-[0-9]{2}", value)
    ):
        return value
    raise ValueError("Введите дату в формате ГГГГ-ММ-ДД.")


def _in_cents(value: Decimal) -> Decimal:
    return value.quantize(Decimal("0.01"))


CalendarDate = Annotated[date, BeforeValidator(_require_calendar_date)]
Name = Annotated[
    str,
    StringConstraints(strip_whitespace=True, min_length=1, max_length=100, pattern=r"^[^\x00]+$"),
]
Category = Annotated[
    str,
    StringConstraints(strip_whitespace=True, min_length=1, max_length=60, pattern=r"^[^\x00]+$"),
]
Cost = Annotated[
    Decimal,
    Field(gt=0, max_digits=12, decimal_places=2, allow_inf_nan=False),
    AfterValidator(_in_cents),
]


class LedgerInput(BaseModel):
    model_config = ConfigDict(extra="forbid")

    @field_validator("*", mode="before")
    @classmethod
    def require_value(cls, value: object) -> object:
        if value is None:
            raise ValueError("Поле не может быть пустым.")
        return value


class SubscriptionCreate(LedgerInput):
    name: Name
    category: Category
    monthly_cost: Cost
    next_payment_date: CalendarDate


class SubscriptionUpdate(LedgerInput):
    name: Name | None = None
    category: Category | None = None
    monthly_cost: Cost | None = None
    next_payment_date: CalendarDate | None = None

    @model_validator(mode="after")
    def require_change(self) -> Self:
        if not self.model_fields_set:
            raise ValueError("Укажите хотя бы одно поле для изменения.")
        return self


class SubscriptionRead(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: int
    name: str
    category: str
    monthly_cost: Decimal
    next_payment_date: date
    billing_day: int


class PaymentCreate(LedgerInput):
    scheduled_for: CalendarDate
    expected_amount: Cost | None = None


class PaymentRead(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: int
    subscription_id: int
    subscription_name: str
    category: str
    scheduled_for: date
    paid_on: date
    amount: Decimal


class MonthlySummary(BaseModel):
    as_of: date
    paid_this_month: Decimal
    upcoming_this_month: Decimal
