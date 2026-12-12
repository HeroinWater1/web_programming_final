import re
from datetime import date
from decimal import Decimal
from typing import Annotated, Literal, Self

from pydantic import AliasChoices, BaseModel, ConfigDict, Field, StringConstraints, model_validator

from app.schemas.ledger import (
    CalendarDate,
    LedgerInput,
    MonthlySummary,
    NonNegativeMoney,
    PaymentRead,
    SubscriptionRead,
)


CalendarMonth = Annotated[
    str, StringConstraints(pattern=r"^[0-9]{4}-(0[1-9]|1[0-2])$")
]


def parse_month(month: str) -> date:
    if re.fullmatch(r"[0-9]{4}-(0[1-9]|1[0-2])", month) is None:
        raise ValueError("Введите месяц в формате ГГГГ-ММ.")
    return date.fromisoformat(f"{month}-01")


class UsageWrite(LedgerInput):
    count: Annotated[int, Field(strict=True, ge=0, le=2_147_483_647)]
    month: CalendarMonth | None = None

    @model_validator(mode="after")
    def valid_month(self) -> Self:
        if self.month is not None:
            parse_month(self.month)
        return self


class UsageRead(BaseModel):
    month: str
    count: int
    cost_per_use: Decimal | None


class RenewalWrite(LedgerInput):
    nullable_fields = frozenset({"review_on"})

    scheduled_for: CalendarDate
    decision: Literal["keep", "later"]
    review_on: CalendarDate | None = None
    note: Annotated[
        str, StringConstraints(strip_whitespace=True, max_length=500, pattern=r"^[^\x00]*$")
    ] = ""

    @model_validator(mode="after")
    def require_review_date_for_later(self) -> Self:
        if (self.decision == "later") != (self.review_on is not None):
            raise ValueError("Укажите дату проверки только для решения «Проверить позже».")
        return self


class RenewalRead(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    scheduled_for: date = Field(validation_alias=AliasChoices("scheduled_for", "period_date"))
    decision: Literal["keep", "later"]
    decided_on: date
    review_on: date | None
    note: str


class SubscriptionDetails(BaseModel):
    subscription_id: int
    usage_count: int
    cost_per_use: Decimal | None
    review_due_on: date | None
    renewal: RenewalRead | None
    overdue_count: int


class BudgetRead(BaseModel):
    month: str
    limit: Decimal | None
    paid: Decimal
    upcoming: Decimal
    remaining: Decimal | None


class BudgetWrite(LedgerInput):
    amount: NonNegativeMoney


class OverdueRead(BaseModel):
    count: int
    dates: list[date]
    offset: int


class DetailedMonthlySummary(MonthlySummary):
    paid_rows: list[PaymentRead]
    upcoming_rows: list[SubscriptionRead]
    subscription_details: list[SubscriptionDetails]
    budget: BudgetRead
