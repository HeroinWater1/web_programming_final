from typing import Annotated

from fastapi import APIRouter, Depends, Response, status
from sqlalchemy.orm import Session

from app.db import get_db
from app.models import Payment, Subscription, User
from app.schemas.ledger import (
    MonthlySummary,
    PaymentCreate,
    PaymentRead,
    SubscriptionCreate,
    SubscriptionRead,
    SubscriptionUpdate,
)
from app.security import get_current_user
from app.services import ledger

router = APIRouter(prefix="/api", tags=["Подписки и платежи"])
Database = Annotated[Session, Depends(get_db)]
CurrentUser = Annotated[User, Depends(get_current_user)]


@router.get("/subscriptions", response_model=list[SubscriptionRead])
def list_subscriptions(db: Database, user: CurrentUser) -> list[Subscription]:
    return ledger.list_subscriptions(db, user.id)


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


@router.get("/summary", response_model=MonthlySummary)
def get_summary(db: Database, user: CurrentUser) -> MonthlySummary:
    return ledger.monthly_summary(db, user.id)
