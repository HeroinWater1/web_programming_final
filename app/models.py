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
    false,
)
from sqlalchemy.orm import Mapped, mapped_column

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
        Index("ix_subscriptions_owner_date", "user_id", "archived", "next_payment_date"),
    )

    id: Mapped[int] = mapped_column(primary_key=True)
    user_id: Mapped[int] = mapped_column(ForeignKey("users.id"))
    name: Mapped[str] = mapped_column(String(100))
    category: Mapped[str] = mapped_column(String(60))
    monthly_cost: Mapped[Decimal] = mapped_column(Numeric(12, 2))
    next_payment_date: Mapped[date] = mapped_column(Date)
    billing_day: Mapped[int]
    archived: Mapped[bool] = mapped_column(Boolean, default=False, server_default=false())


class Payment(Base):
    __tablename__ = "payments"
    __table_args__ = (
        CheckConstraint("amount > 0", name="ck_payments_positive_amount"),
        UniqueConstraint(
            "subscription_id", "scheduled_for", name="uq_payments_subscription_scheduled_for"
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
