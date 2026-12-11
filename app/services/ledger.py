from calendar import monthrange
from datetime import date
from decimal import Decimal

from fastapi import HTTPException, status
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.models import Payment, Subscription
from app.schemas.ledger import MonthlySummary, SubscriptionCreate, SubscriptionUpdate


def get_subscription(
    db: Session, owner_id: int, subscription_id: int, *, lock: bool = False
) -> Subscription:
    missing = HTTPException(status.HTTP_404_NOT_FOUND, "Подписка не найдена.")
    if not 1 <= subscription_id <= 2_147_483_647:
        raise missing
    query = select(Subscription).where(
        Subscription.user_id == owner_id,
        Subscription.id == subscription_id,
        Subscription.archived.is_(False),
    )
    if lock:
        query = query.with_for_update().execution_options(populate_existing=True)
    subscription = db.scalar(query)
    if subscription is None:
        raise missing
    return subscription


def list_subscriptions(db: Session, owner_id: int) -> list[Subscription]:
    query = (
        select(Subscription)
        .where(Subscription.user_id == owner_id, Subscription.archived.is_(False))
        .order_by(Subscription.next_payment_date, Subscription.id)
    )
    return list(db.scalars(query))


def create_subscription(
    db: Session, owner_id: int, data: SubscriptionCreate
) -> Subscription:
    subscription = Subscription(
        **data.model_dump(), user_id=owner_id, billing_day=data.next_payment_date.day
    )
    db.add(subscription)
    db.commit()
    return subscription


def update_subscription(
    db: Session, owner_id: int, subscription_id: int, data: SubscriptionUpdate
) -> Subscription:
    subscription = get_subscription(db, owner_id, subscription_id, lock=True)
    if data.next_payment_date is not None and data.next_payment_date != subscription.next_payment_date:
        last_period = db.scalar(
            select(func.max(Payment.scheduled_for)).where(Payment.subscription_id == subscription.id)
        )
        if last_period is not None and data.next_payment_date <= last_period:
            raise HTTPException(
                status.HTTP_409_CONFLICT,
                "Выберите дату позже последнего оплаченного периода.",
            )
        subscription.billing_day = data.next_payment_date.day
    for field, value in data.model_dump(exclude_unset=True).items():
        setattr(subscription, field, value)
    db.commit()
    return subscription


def archive_subscription(db: Session, owner_id: int, subscription_id: int) -> None:
    subscription = get_subscription(db, owner_id, subscription_id, lock=True)
    subscription.archived = True
    db.commit()


def next_monthly_date(scheduled_for: date, billing_day: int) -> date:
    year, month = scheduled_for.year, scheduled_for.month + 1
    if month == 13:
        year, month = year + 1, 1
    if year > date.max.year:
        raise HTTPException(
            status.HTTP_409_CONFLICT, "Дата следующего платежа выходит за пределы календаря."
        )
    return date(year, month, min(billing_day, monthrange(year, month)[1]))


def record_payment(
    db: Session,
    owner_id: int,
    subscription_id: int,
    scheduled_for: date,
    expected_amount: Decimal | None = None,
) -> tuple[Payment, bool]:
    # Writers acquire the same row lock before checking the period or changing the schedule.
    subscription = get_subscription(db, owner_id, subscription_id, lock=True)
    previous = db.scalar(
        select(Payment).where(
            Payment.subscription_id == subscription.id, Payment.scheduled_for == scheduled_for
        )
    )
    if previous is not None:
        return previous, False
    if scheduled_for != subscription.next_payment_date:
        raise HTTPException(
            status.HTTP_409_CONFLICT,
            "Плановая дата изменилась. Обновите список подписок.",
        )
    if expected_amount is not None and subscription.monthly_cost != expected_amount:
        raise HTTPException(
            status.HTTP_409_CONFLICT,
            "Стоимость подписки изменилась. Проверьте новую сумму и подтвердите платёж ещё раз.",
        )

    subscription.next_payment_date = next_monthly_date(scheduled_for, subscription.billing_day)
    payment = Payment(
        subscription_id=subscription.id,
        subscription_name=subscription.name,
        category=subscription.category,
        scheduled_for=scheduled_for,
        paid_on=date.today(),
        amount=subscription.monthly_cost,
    )
    db.add(payment)
    db.commit()
    return payment, True


def list_payments(db: Session, owner_id: int) -> list[Payment]:
    query = (
        select(Payment)
        .join(Subscription, Subscription.id == Payment.subscription_id)
        .where(Subscription.user_id == owner_id)
        .order_by(Payment.paid_on.desc(), Payment.id.desc())
    )
    return list(db.scalars(query))


def monthly_summary(db: Session, owner_id: int) -> MonthlySummary:
    today = date.today()
    month_start = today.replace(day=1)
    month_end = today.replace(day=monthrange(today.year, today.month)[1])
    paid = (
        select(func.sum(Payment.amount))
        .join(Subscription, Subscription.id == Payment.subscription_id)
        .where(Subscription.user_id == owner_id, Payment.paid_on.between(month_start, month_end))
        .scalar_subquery()
    )
    upcoming = (
        select(func.sum(Subscription.monthly_cost))
        .where(
            Subscription.user_id == owner_id,
            Subscription.archived.is_(False),
            Subscription.next_payment_date.between(today, month_end),
        )
        .scalar_subquery()
    )
    # Read both totals from one PostgreSQL snapshot, even if a payment is recorded concurrently.
    paid_amount, upcoming_amount = db.execute(select(paid, upcoming)).one()
    return MonthlySummary(
        as_of=today,
        paid_this_month=paid_amount or Decimal("0.00"),
        upcoming_this_month=upcoming_amount or Decimal("0.00"),
    )
