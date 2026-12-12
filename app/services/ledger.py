from calendar import monthrange
from datetime import date
from decimal import Decimal

from fastapi import HTTPException, status
from sqlalchemy import Select, func, select
from sqlalchemy.orm import Session

from app.models import Payment, Subscription
from app.schemas.ledger import MonthlySummary, SubscriptionCreate, SubscriptionUpdate


def get_subscription(
    db: Session, owner_id: int, subscription_id: int, *, lock: bool = False, archived: bool = False
) -> Subscription:
    missing = HTTPException(status.HTTP_404_NOT_FOUND, "Подписка не найдена.")
    if not 1 <= subscription_id <= 2_147_483_647:
        raise missing
    query = select(Subscription).where(
        Subscription.user_id == owner_id,
        Subscription.id == subscription_id,
        Subscription.archived.is_(archived),
    )
    if lock:
        query = query.with_for_update().execution_options(populate_existing=True)
    subscription = db.scalar(query)
    if subscription is None:
        raise missing
    return subscription


def list_subscriptions(db: Session, owner_id: int, *, archived: bool = False) -> list[Subscription]:
    query = (
        select(Subscription)
        .where(Subscription.user_id == owner_id, Subscription.archived.is_(archived))
        .order_by(Subscription.next_payment_date, Subscription.id)
    )
    return list(db.scalars(query))


def _validate_personal_share(monthly_cost: Decimal, personal_share: Decimal | None) -> None:
    if personal_share is not None and personal_share > monthly_cost:
        raise HTTPException(
            status.HTTP_422_UNPROCESSABLE_CONTENT,
            "Личная доля не может быть больше полной стоимости.",
        )


def create_subscription(
    db: Session, owner_id: int, data: SubscriptionCreate
) -> Subscription:
    _validate_personal_share(data.monthly_cost, data.personal_share)
    subscription = Subscription(
        **data.model_dump(exclude={"brand_key"}), manual_brand_key=data.brand_key,
        user_id=owner_id, billing_day=data.next_payment_date.day,
    )
    db.add(subscription)
    db.commit()
    return subscription


def _last_period(db: Session, subscription_id: int) -> date | None:
    return db.scalar(select(func.max(Payment.scheduled_for)).where(
        Payment.subscription_id == subscription_id, Payment.voided_on.is_(None)
    ))


def _reschedule(db: Session, subscription: Subscription, due: date, *, restoring: bool) -> None:
    last = _last_period(db, subscription.id)
    if last is not None and due <= last:
        raise HTTPException(
            status.HTTP_409_CONFLICT, "Выберите дату позже последнего оплаченного периода."
        )
    if due == subscription.next_payment_date:
        return
    # A restored 31st may be shown as the 28th/29th in February.
    clamped = min(subscription.billing_day, monthrange(due.year, due.month)[1])
    if not restoring or due.day != clamped:
        subscription.billing_day = due.day
    subscription.schedule_revision += 1
    subscription.next_payment_date = due


def update_subscription(
    db: Session, owner_id: int, subscription_id: int, data: SubscriptionUpdate
) -> Subscription:
    subscription = get_subscription(db, owner_id, subscription_id, lock=True)
    changes = data.model_dump(exclude_unset=True, exclude={"brand_key", "next_payment_date"})
    _validate_personal_share(
        changes.get("monthly_cost", subscription.monthly_cost),
        changes.get("personal_share", subscription.personal_share),
    )
    if data.is_trial and _last_period(db, subscription.id) is not None:
        raise HTTPException(
            status.HTTP_409_CONFLICT, "Пробный период доступен только до первой оплаты."
        )
    if data.next_payment_date is not None and data.next_payment_date != subscription.next_payment_date:
        _reschedule(db, subscription, data.next_payment_date, restoring=False)
    if "brand_mode" in changes:
        subscription.manual_brand_key = data.brand_key
    for field, value in changes.items():
        setattr(subscription, field, value)
    db.commit()
    return subscription


def archive_subscription(db: Session, owner_id: int, subscription_id: int) -> None:
    subscription = get_subscription(db, owner_id, subscription_id, lock=True)
    subscription.archived = True
    db.commit()


def restore_subscription(
    db: Session, owner_id: int, subscription_id: int, due: date
) -> Subscription:
    subscription = get_subscription(db, owner_id, subscription_id, lock=True, archived=True)
    _reschedule(db, subscription, due, restoring=True)
    subscription.archived = False
    db.commit()
    return subscription


def monthly_date(scheduled_for: date, billing_day: int, months_ahead: int) -> date:
    if months_ahead == 0:
        return scheduled_for
    year, month_index = divmod(scheduled_for.year * 12 + scheduled_for.month - 1 + months_ahead, 12)
    if year > date.max.year:
        raise HTTPException(
            status.HTTP_409_CONFLICT, "Дата следующего платежа выходит за пределы календаря."
        )
    month = month_index + 1
    return date(year, month, min(billing_day, monthrange(year, month)[1]))


def next_monthly_date(scheduled_for: date, billing_day: int) -> date:
    return monthly_date(scheduled_for, billing_day, 1)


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
            Payment.subscription_id == subscription.id, Payment.scheduled_for == scheduled_for,
            Payment.voided_on.is_(None),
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
        brand_snapshot=subscription.brand_key,
        schedule_revision=subscription.schedule_revision,
        billing_day=subscription.billing_day,
        next_date_after=subscription.next_payment_date,
        was_trial=subscription.is_trial,
    )
    subscription.is_trial = False
    db.add(payment)
    db.commit()
    return payment, True


def void_payment(db: Session, owner_id: int, payment_id: int) -> Payment:
    missing = HTTPException(status.HTTP_404_NOT_FOUND, "Квитанция не найдена.")
    if not 1 <= payment_id <= 2_147_483_647:
        raise missing
    subscription = db.scalar(
        select(Subscription)
        .join(Payment, Payment.subscription_id == Subscription.id)
        .where(Payment.id == payment_id, Subscription.user_id == owner_id)
        .with_for_update(of=Subscription)
    )
    if subscription is None:
        raise missing
    # A writer may have committed while the lock was pending. Re-evaluate
    # the latest active period in a fresh READ COMMITTED snapshot.
    db.refresh(subscription, ["voidable_payment_id"])
    if subscription.voidable_payment_id != payment_id:
        raise HTTPException(
            status.HTTP_409_CONFLICT,
            "Нельзя аннулировать эту оплату. Проверьте последнюю квитанцию и расписание.",
        )
    payment = db.get(Payment, payment_id)
    payment.voided_on = date.today()
    subscription.next_payment_date = payment.scheduled_for
    subscription.billing_day = payment.billing_day
    subscription.is_trial = payment.was_trial
    db.commit()
    return payment


def owned_payments(owner_id: int) -> Select[tuple[Payment]]:
    return (
        select(Payment)
        .join(Subscription, Subscription.id == Payment.subscription_id)
        .where(Subscription.user_id == owner_id)
        .order_by(Payment.paid_on.desc(), Payment.id.desc())
    )


def list_payments(db: Session, owner_id: int) -> list[Payment]:
    return list(db.scalars(owned_payments(owner_id)))


def monthly_summary(db: Session, owner_id: int) -> MonthlySummary:
    today = date.today()
    month_start = today.replace(day=1)
    month_end = today.replace(day=monthrange(today.year, today.month)[1])
    paid = (
        select(func.sum(Payment.amount))
        .join(Subscription, Subscription.id == Payment.subscription_id)
        .where(
            Subscription.user_id == owner_id, Payment.voided_on.is_(None),
            Payment.paid_on.between(month_start, month_end),
        )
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
