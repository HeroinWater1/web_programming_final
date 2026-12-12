from datetime import date
from decimal import Decimal

from sqlalchemy import (
    Boolean,
    CheckConstraint,
    Date,
    ForeignKey,
    Index,
    Numeric,
    String,
    UniqueConstraint,
    and_,
    case,
    false,
    select,
    text,
)
from sqlalchemy.orm import Mapped, column_property, mapped_column

from app.brands import recognize_brand
from app.db import Base


class User(Base):
    __tablename__ = "users"
    __table_args__ = (UniqueConstraint("email", name="uq_users_email"),)

    id: Mapped[int] = mapped_column(primary_key=True)
    email: Mapped[str] = mapped_column(String(254))
    password_hash: Mapped[str] = mapped_column(String(255))


class Subscription(Base):
    __tablename__ = "subscriptions"
    __table_args__ = (
        CheckConstraint("monthly_cost > 0", name="ck_subscriptions_positive_cost"),
        CheckConstraint("billing_day BETWEEN 1 AND 31", name="ck_subscriptions_billing_day"),
        CheckConstraint(
            "personal_share BETWEEN 0 AND monthly_cost", name="ck_subscriptions_personal_share"
        ),
        CheckConstraint("review_days BETWEEN 1 AND 365", name="ck_subscriptions_review_days"),
        CheckConstraint(
            "(brand_mode = 'manual' AND brand_key IS NOT NULL) OR "
            "(brand_mode IN ('auto', 'none') AND brand_key IS NULL)",
            name="ck_subscriptions_brand",
        ),
        Index("ix_subscriptions_owner_date", "user_id", "archived", "next_payment_date"),
    )

    id: Mapped[int] = mapped_column(primary_key=True)
    user_id: Mapped[int] = mapped_column(ForeignKey("users.id"))
    name: Mapped[str] = mapped_column(String(100))
    category: Mapped[str] = mapped_column(String(60))
    monthly_cost: Mapped[Decimal] = mapped_column(Numeric(12, 2))
    personal_share: Mapped[Decimal | None] = mapped_column(Numeric(12, 2))
    review_days: Mapped[int | None]
    next_payment_date: Mapped[date] = mapped_column(Date)
    billing_day: Mapped[int]
    archived: Mapped[bool] = mapped_column(Boolean, default=False, server_default=false())
    payment_source: Mapped[str | None] = mapped_column(String(60))
    is_trial: Mapped[bool] = mapped_column(server_default=false())
    brand_mode: Mapped[str] = mapped_column(String(6), server_default="auto")
    manual_brand_key: Mapped[str | None] = mapped_column("brand_key", String(64))
    schedule_revision: Mapped[int] = mapped_column(server_default="0")

    @property
    def brand_key(self) -> str | None:
        return recognize_brand(self.name) if self.brand_mode == "auto" else self.manual_brand_key


class Payment(Base):
    __tablename__ = "payments"
    __table_args__ = (
        CheckConstraint("amount > 0", name="ck_payments_positive_amount"),
        Index(
            "uq_payments_active_period", "subscription_id", "scheduled_for",
            unique=True, postgresql_where=text("voided_on IS NULL"),
        ),
        Index("ix_payments_subscription_paid_on", "subscription_id", "paid_on"),
    )

    id: Mapped[int] = mapped_column(primary_key=True)
    subscription_id: Mapped[int] = mapped_column(ForeignKey("subscriptions.id"))
    subscription_name: Mapped[str] = mapped_column(String(100))
    category: Mapped[str] = mapped_column(String(60))
    scheduled_for: Mapped[date] = mapped_column(Date)
    paid_on: Mapped[date] = mapped_column(Date)
    amount: Mapped[Decimal] = mapped_column(Numeric(12, 2))
    voided_on: Mapped[date | None]
    schedule_revision: Mapped[int | None]
    billing_day: Mapped[int | None]
    next_date_after: Mapped[date | None]
    was_trial: Mapped[bool | None]
    brand_snapshot: Mapped[str | None] = mapped_column("brand_key", String(64))

    @property
    def brand_key(self) -> str | None:
        # Legacy receipts lack a snapshot. A new receipt can intentionally have no logo.
        if self.schedule_revision is None:
            return recognize_brand(self.subscription_name)
        return self.brand_snapshot


# Evaluate eligibility on the latest active period only. A mismatched or legacy
# receipt must never cause us to offer an earlier payment for correction.
Subscription.voidable_payment_id = column_property(
    select(case((and_(
        Subscription.archived.is_(False),
        Subscription.schedule_revision == Payment.schedule_revision,
        Subscription.billing_day == Payment.billing_day,
        Subscription.next_payment_date == Payment.next_date_after,
        Payment.was_trial.is_not(None),
    ), Payment.id)))
    .where(Payment.subscription_id == Subscription.id, Payment.voided_on.is_(None))
    .order_by(Payment.scheduled_for.desc())
    .limit(1)
    .correlate_except(Payment)
    .scalar_subquery()
)


class SubscriptionPeriod(Base):
    __tablename__ = "subscription_periods"
    __table_args__ = (
        CheckConstraint(
            "usage_count IS NULL OR (usage_count >= 0 AND EXTRACT(DAY FROM period_date) = 1)",
            name="ck_subscription_periods_usage",
        ),
        CheckConstraint(
            "(decision IS NULL AND decided_on IS NULL AND review_on IS NULL AND note IS NULL)"
            " OR (decision IS NOT NULL AND decided_on IS NOT NULL AND note IS NOT NULL AND"
            " ((decision = 'keep' AND review_on IS NULL) OR"
            " (decision = 'later' AND review_on IS NOT NULL AND review_on > decided_on)))",
            name="ck_subscription_periods_renewal",
        ),
    )

    subscription_id: Mapped[int] = mapped_column(
        ForeignKey("subscriptions.id", ondelete="CASCADE"), primary_key=True
    )
    period_date: Mapped[date] = mapped_column(Date, primary_key=True)
    usage_count: Mapped[int | None]
    decision: Mapped[str | None] = mapped_column(String(5))
    decided_on: Mapped[date | None] = mapped_column(Date)
    review_on: Mapped[date | None] = mapped_column(Date)
    note: Mapped[str | None] = mapped_column(String(500))


class MonthlyLimit(Base):
    __tablename__ = "monthly_limits"
    __table_args__ = (
        CheckConstraint("EXTRACT(DAY FROM month) = 1", name="ck_monthly_limits_month_start"),
        CheckConstraint("amount >= 0", name="ck_monthly_limits_amount"),
    )

    user_id: Mapped[int] = mapped_column(ForeignKey("users.id", ondelete="CASCADE"), primary_key=True)
    month: Mapped[date] = mapped_column(Date, primary_key=True)
    amount: Mapped[Decimal] = mapped_column(Numeric(12, 2))
