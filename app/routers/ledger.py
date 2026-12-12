from datetime import date
from typing import Annotated

from fastapi import APIRouter, Depends, Header, HTTPException, Query, Response, status
from sqlalchemy.orm import Session

from app.db import get_db
from app.models import Payment, Subscription, User
from app.schemas.balance import (
    BudgetRead,
    BudgetWrite,
    DetailedMonthlySummary,
    OverdueRead,
    RenewalRead,
    RenewalWrite,
    UsageRead,
    UsageWrite,
    parse_month,
)
from app.schemas.ledger import (
    MonthlySummary,
    PaymentCreate,
    PaymentRead,
    SubscriptionCreate,
    SubscriptionRead,
    SubscriptionRestore,
    SubscriptionUpdate,
)
from app.security import get_current_user
from app.services import balance, ledger

router = APIRouter(prefix="/api", tags=["Подписки и платежи"])
Database = Annotated[Session, Depends(get_db)]
CurrentUser = Annotated[User, Depends(get_current_user)]


@router.get("/subscriptions", response_model=list[SubscriptionRead])
def list_subscriptions(db: Database, user: CurrentUser, archived: bool = False) -> list[Subscription]:
    return ledger.list_subscriptions(db, user.id, archived=archived)


@router.post("/subscriptions", response_model=SubscriptionRead, status_code=status.HTTP_201_CREATED)
def create_subscription(data: SubscriptionCreate, db: Database, user: CurrentUser) -> Subscription:
    return ledger.create_subscription(db, user.id, data)


@router.get("/subscriptions/{subscription_id}", response_model=SubscriptionRead)
def get_subscription(subscription_id: int, db: Database, user: CurrentUser) -> Subscription:
    return ledger.get_subscription(db, user.id, subscription_id)


@router.patch("/subscriptions/{subscription_id}", response_model=SubscriptionRead)
def update_subscription(
    subscription_id: int, data: SubscriptionUpdate, db: Database, user: CurrentUser
) -> Subscription:
    return ledger.update_subscription(db, user.id, subscription_id, data)


@router.delete("/subscriptions/{subscription_id}", status_code=status.HTTP_204_NO_CONTENT)
def delete_subscription(subscription_id: int, db: Database, user: CurrentUser) -> Response:
    ledger.archive_subscription(db, user.id, subscription_id)
    return Response(status_code=status.HTTP_204_NO_CONTENT)


@router.post("/subscriptions/{subscription_id}/restore", response_model=SubscriptionRead)
def restore_subscription(
    subscription_id: int, data: SubscriptionRestore, db: Database, user: CurrentUser
) -> Subscription:
    return ledger.restore_subscription(db, user.id, subscription_id, data.next_payment_date)


@router.post(
    "/subscriptions/{subscription_id}/payments",
    response_model=PaymentRead,
    status_code=status.HTTP_201_CREATED,
    responses={200: {"model": PaymentRead, "description": "Платёж уже был записан"}},
)
def record_payment(
    subscription_id: int,
    data: PaymentCreate,
    response: Response,
    db: Database,
    user: CurrentUser,
) -> Payment:
    payment, created = ledger.record_payment(
        db, user.id, subscription_id, data.scheduled_for, expected_amount=data.expected_amount
    )
    if not created:
        response.status_code = status.HTTP_200_OK
    return payment


@router.get("/payments", response_model=list[PaymentRead])
def list_payments(db: Database, user: CurrentUser) -> list[Payment]:
    return ledger.list_payments(db, user.id)


@router.post("/payments/{payment_id}/void", response_model=PaymentRead)
def void_payment(payment_id: int, db: Database, user: CurrentUser) -> Payment:
    return ledger.void_payment(db, user.id, payment_id)


@router.get("/summary", response_model=DetailedMonthlySummary | MonthlySummary)
def get_summary(
    db: Database,
    user: CurrentUser,
    response: Response,
    details: Annotated[str | None, Header(alias="X-Balance-Details")] = None,
) -> MonthlySummary:
    response.headers["Vary"] = "X-Balance-Details"
    if details == "1":
        return balance.detailed_summary(db, user.id)
    return ledger.monthly_summary(db, user.id)


@router.put("/subscriptions/{subscription_id}/usage", response_model=UsageRead)
def save_usage(
    subscription_id: int, data: UsageWrite, db: Database, user: CurrentUser
) -> UsageRead:
    return balance.save_usage(db, user.id, subscription_id, data)


@router.put("/subscriptions/{subscription_id}/renewal", response_model=RenewalRead)
def save_renewal(
    subscription_id: int, data: RenewalWrite, db: Database, user: CurrentUser
) -> RenewalRead:
    return balance.save_renewal(db, user.id, subscription_id, data)


@router.get("/subscriptions/{subscription_id}/overdue", response_model=OverdueRead)
def list_overdue(
    subscription_id: int,
    db: Database,
    user: CurrentUser,
    offset: Annotated[int, Query(ge=0)] = 0,
    limit: Annotated[int, Query(ge=1, le=120)] = 12,
) -> OverdueRead:
    return balance.list_overdue(db, user.id, subscription_id, offset, limit)


def _limit_month(month: str) -> date:
    try:
        return parse_month(month)
    except ValueError:
        raise HTTPException(
            status.HTTP_422_UNPROCESSABLE_CONTENT, "Введите месяц в формате ГГГГ-ММ."
        ) from None


@router.get("/limits/{month}", response_model=BudgetRead)
def get_monthly_limit(month: str, db: Database, user: CurrentUser) -> BudgetRead:
    return balance.monthly_budget(db, user.id, _limit_month(month))


@router.put("/limits/{month}", response_model=BudgetRead)
def save_monthly_limit(month: str, data: BudgetWrite, db: Database, user: CurrentUser) -> BudgetRead:
    return balance.save_budget(db, user.id, _limit_month(month), data.amount)
