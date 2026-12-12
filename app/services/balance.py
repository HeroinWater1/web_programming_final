from calendar import monthrange
from datetime import date
from decimal import ROUND_HALF_UP, Decimal

from fastapi import HTTPException, status
from sqlalchemy import func, or_, select, text
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.orm import Session

from app.models import MonthlyLimit, Payment, Subscription, SubscriptionPeriod
from app.schemas.balance import (
    BudgetRead,
    DetailedMonthlySummary,
    OverdueRead,
    RenewalRead,
    RenewalWrite,
    SubscriptionDetails,
    UsageRead,
    UsageWrite,
)
from app.schemas.ledger import PaymentRead, SubscriptionRead
from app.services import ledger


ZERO_MONEY = Decimal("0.00")
ONE_CENT = Decimal("0.01")


def month_end(month: date) -> date:
    return month.replace(day=monthrange(month.year, month.month)[1])


def month_label(month: date) -> str:
    return month.isoformat()[:7]


def cost_per_use(monthly_cost: Decimal, count: int) -> Decimal | None:
    if count == 0:
        return None
    return (monthly_cost / count).quantize(ONE_CENT, rounding=ROUND_HALF_UP)


def overdue_count(subscription: Subscription, today: date) -> int:
    first = subscription.next_payment_date
    if first >= today:
        return 0
    month_offset = (today.year - first.year) * 12 + today.month - first.month
    last = ledger.monthly_date(first, subscription.billing_day, month_offset)
    return month_offset + int(last < today)


def _limit_amount(owner_id: int, month: date):
    return select(MonthlyLimit.amount).where(
        MonthlyLimit.user_id == owner_id, MonthlyLimit.month == month
    )


def _budget(
    month: date, paid: Decimal, upcoming: Decimal, amount: Decimal | None
) -> BudgetRead:
    return BudgetRead(
        month=month_label(month),
        limit=amount,
        paid=paid,
        upcoming=upcoming,
        remaining=None if amount is None else amount - paid - upcoming,
    )


def monthly_budget(db: Session, owner_id: int, month: date) -> BudgetRead:
    today = ledger.date.today()
    last = month_end(month)
    paid_total = (
        select(func.sum(Payment.amount))
        .join(Subscription, Subscription.id == Payment.subscription_id)
        .where(
            Subscription.user_id == owner_id, Payment.voided_on.is_(None),
            Payment.paid_on.between(month, last),
        )
        .scalar_subquery()
    )
    upcoming_total = (
        select(func.sum(Subscription.monthly_cost))
        .where(
            Subscription.user_id == owner_id,
            Subscription.archived.is_(False),
            Subscription.next_payment_date.between(max(month, today), last),
        )
        .scalar_subquery()
    )
    paid, upcoming, amount = db.execute(
        select(paid_total, upcoming_total, _limit_amount(owner_id, month).scalar_subquery())
    ).one()
    return _budget(month, paid or ZERO_MONEY, upcoming or ZERO_MONEY, amount)


def save_budget(db: Session, owner_id: int, month: date, amount: Decimal) -> BudgetRead:
    update = insert(MonthlyLimit).values(user_id=owner_id, month=month, amount=amount)
    db.execute(update.on_conflict_do_update(
        index_elements=[MonthlyLimit.user_id, MonthlyLimit.month],
        set_={"amount": update.excluded.amount},
    ))
    budget = monthly_budget(db, owner_id, month)
    db.commit()
    return budget


def _save_period(
    db: Session, subscription_id: int, period_date: date, **changes: int | str | date | None
) -> None:
    update = insert(SubscriptionPeriod).values(
        subscription_id=subscription_id, period_date=period_date, **changes
    )
    db.execute(update.on_conflict_do_update(
        index_elements=[SubscriptionPeriod.subscription_id, SubscriptionPeriod.period_date],
        set_=changes,
    ))
    db.commit()


def save_usage(db: Session, owner_id: int, subscription_id: int, data: UsageWrite) -> UsageRead:
    subscription = ledger.get_subscription(db, owner_id, subscription_id, lock=True)
    month = ledger.date.today().replace(day=1)
    label = month_label(month)
    if data.month is not None and data.month != label:
        raise HTTPException(status.HTTP_409_CONFLICT, "Месяц изменился. Обновите список подписок.")
    _save_period(db, subscription.id, month, usage_count=data.count)
    return UsageRead(month=label, count=data.count, cost_per_use=cost_per_use(subscription.monthly_cost, data.count))


def save_renewal(db: Session, owner_id: int, subscription_id: int, data: RenewalWrite) -> RenewalRead:
    subscription = ledger.get_subscription(db, owner_id, subscription_id, lock=True)
    if data.scheduled_for != subscription.next_payment_date:
        raise HTTPException(status.HTTP_409_CONFLICT, "Плановая дата изменилась. Обновите список подписок.")
    today = ledger.date.today()
    if data.review_on is not None and data.review_on <= today:
        raise HTTPException(status.HTTP_422_UNPROCESSABLE_CONTENT, "Укажите будущую дату проверки.")
    decision = RenewalRead(decided_on=today, **data.model_dump())
    _save_period(db, subscription.id, data.scheduled_for, **decision.model_dump(exclude={"scheduled_for"}))
    return decision


def list_overdue(
    db: Session, owner_id: int, subscription_id: int, offset: int, limit: int
) -> OverdueRead:
    subscription = ledger.get_subscription(db, owner_id, subscription_id)
    count = overdue_count(subscription, ledger.date.today())
    dates = [
        ledger.monthly_date(subscription.next_payment_date, subscription.billing_day, index)
        for index in range(offset, min(count, offset + limit))
    ]
    return OverdueRead(count=count, dates=dates, offset=offset)


def _subscription_details(
    subscription: Subscription,
    periods: dict[tuple[int, date], SubscriptionPeriod],
    today: date,
    month: date,
) -> SubscriptionDetails:
    scheduled_for = subscription.next_payment_date
    usage = periods.get((subscription.id, month))
    count = 0 if usage is None or usage.usage_count is None else usage.usage_count
    renewal = periods.get((subscription.id, scheduled_for))
    review_due_on = None
    if subscription.review_days is not None:
        due_day = scheduled_for.toordinal() - subscription.review_days
        review_due_on = date.fromordinal(max(date.min.toordinal(), due_day))
    recorded = None
    if renewal is not None and renewal.decision is not None:
        recorded = RenewalRead.model_validate(renewal)
    return SubscriptionDetails(
        subscription_id=subscription.id,
        usage_count=count,
        cost_per_use=cost_per_use(subscription.monthly_cost, count),
        review_due_on=review_due_on,
        renewal=recorded,
        overdue_count=overdue_count(subscription, today),
    )


def detailed_summary(db: Session, owner_id: int) -> DetailedMonthlySummary:
    today = ledger.date.today()
    month = today.replace(day=1)
    last = month_end(today)

    # Authentication just read the user in the shared session. Release that transaction
    # before taking a read-only snapshot so the whole dashboard uses one connection.
    db.rollback()
    db.connection(execution_options={"isolation_level": "REPEATABLE READ"})
    db.execute(text("SET TRANSACTION READ ONLY"))
    subscriptions = ledger.list_subscriptions(db, owner_id)
    payments = list(db.scalars(
        ledger.owned_payments(owner_id).where(
            Payment.voided_on.is_(None), Payment.paid_on.between(month, last)
        )
    ))
    period_rows = db.scalars(
        select(SubscriptionPeriod)
        .join(Subscription, Subscription.id == SubscriptionPeriod.subscription_id)
        .where(
            Subscription.user_id == owner_id,
            Subscription.archived.is_(False),
            or_(
                SubscriptionPeriod.period_date == month,
                SubscriptionPeriod.period_date == Subscription.next_payment_date,
            ),
        )
    )
    periods = {(row.subscription_id, row.period_date): row for row in period_rows}
    upcoming = [item for item in subscriptions if today <= item.next_payment_date <= last]
    paid_total = sum((row.amount for row in payments), ZERO_MONEY)
    upcoming_total = sum((row.monthly_cost for row in upcoming), ZERO_MONEY)
    return DetailedMonthlySummary(
        as_of=today,
        paid_this_month=paid_total,
        upcoming_this_month=upcoming_total,
        paid_rows=[PaymentRead.model_validate(row) for row in payments],
        upcoming_rows=[SubscriptionRead.model_validate(row) for row in upcoming],
        subscription_details=[_subscription_details(row, periods, today, month) for row in subscriptions],
        budget=_budget(month, paid_total, upcoming_total, db.scalar(_limit_amount(owner_id, month))),
    )
