import re
from datetime import date
from decimal import Decimal
from typing import Annotated, ClassVar, Literal, Self

from pydantic import (
    AfterValidator,
    BaseModel,
    BeforeValidator,
    ConfigDict,
    Field,
    StringConstraints,
    StrictBool,
    ValidationInfo,
    field_validator,
    model_validator,
)

from app.brands import BRAND_KEYS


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
# A monthly subscription above this is almost certainly a typo.
MAX_COST = Decimal("10000000")
Cost = Annotated[
    Decimal,
    Field(gt=0, le=MAX_COST, max_digits=12, decimal_places=2, allow_inf_nan=False),
    AfterValidator(_in_cents),
]
NonNegativeMoney = Annotated[
    Decimal,
    Field(ge=0, le=MAX_COST, max_digits=12, decimal_places=2, allow_inf_nan=False),
    AfterValidator(_in_cents),
]


class LedgerInput(BaseModel):
    model_config = ConfigDict(extra="forbid")
    nullable_fields: ClassVar[frozenset[str]] = frozenset()

    @field_validator("*", mode="before")
    @classmethod
    def require_value(cls, value: object, info: ValidationInfo) -> object:
        if value is None and info.field_name not in cls.nullable_fields:
            raise ValueError("Поле не может быть пустым.")
        return value


BrandMode = Literal["auto", "manual", "none"]


class SubscriptionSettings(LedgerInput):
    nullable_fields = frozenset({"personal_share", "review_days", "brand_key", "payment_source"})

    personal_share: NonNegativeMoney | None = None
    review_days: Annotated[int, Field(strict=True, ge=1, le=365)] | None = None
    payment_source: Category | None = None
    is_trial: StrictBool = False
    brand_mode: BrandMode = "auto"
    brand_key: str | None = Field(default=None, max_length=64)

    @model_validator(mode="after")
    def validate_brand(self) -> Self:
        if self.brand_mode == "manual":
            if self.brand_key not in BRAND_KEYS:
                raise ValueError("Выберите бренд из справочника.")
        elif self.brand_key is not None:
            raise ValueError("Ключ бренда доступен только при ручном выборе.")
        return self


class SubscriptionCreate(SubscriptionSettings):
    name: Name
    category: Category
    monthly_cost: Cost
    next_payment_date: CalendarDate


class SubscriptionUpdate(SubscriptionSettings):
    name: Name | None = None
    category: Category | None = None
    monthly_cost: Cost | None = None
    next_payment_date: CalendarDate | None = None

    @model_validator(mode="after")
    def require_change(self) -> Self:
        if not self.model_fields_set:
            raise ValueError("Укажите хотя бы одно поле для изменения.")
        if "brand_key" in self.model_fields_set and "brand_mode" not in self.model_fields_set:
            raise ValueError("Укажите режим выбора бренда.")
        return self


class SubscriptionRead(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: int
    name: str
    category: str
    monthly_cost: Decimal
    next_payment_date: date
    billing_day: int
    personal_share: Decimal | None = None
    review_days: int | None = None
    payment_source: str | None
    is_trial: bool
    brand_mode: BrandMode
    brand_key: str | None
    voidable_payment_id: int | None


class SubscriptionRestore(LedgerInput):
    next_payment_date: CalendarDate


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
    voided_on: date | None
    brand_key: str | None


class MonthlySummary(BaseModel):
    as_of: date
    paid_this_month: Decimal
    upcoming_this_month: Decimal
