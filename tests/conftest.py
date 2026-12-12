import os
from datetime import date
from pathlib import Path
import secrets
from unittest.mock import patch
from uuid import uuid4

from alembic import command
from alembic.config import Config
from dotenv import load_dotenv
from fastapi.testclient import TestClient
import pytest
from sqlalchemy import create_engine, delete, select, text
from sqlalchemy.engine import make_url


ROOT = Path(__file__).resolve().parents[1]


@pytest.fixture(scope="session")
def client():
    load_dotenv(ROOT / ".env")
    application_url = os.getenv("DATABASE_URL")
    test_url = os.getenv("TEST_DATABASE_URL")
    if not application_url or not test_url:
        pytest.fail("Укажите DATABASE_URL и TEST_DATABASE_URL в .env.")
    target = make_url(test_url)
    if (target.drivername != "postgresql+psycopg" or not target.database
            or not target.database.endswith("_test") or target.database == make_url(application_url).database):
        pytest.fail("Тестам нужна отдельная база PostgreSQL с именем, оканчивающимся на _test.")
    probe = create_engine(target)
    try:
        with probe.connect() as connection:
            if connection.scalar(text("SELECT current_database()")) != target.database:
                pytest.fail("Имя подключённой базы отличается от TEST_DATABASE_URL.")
    finally:
        probe.dispose()

    # Bind the real app and its migration to the test DB before their first import.
    with patch.dict(os.environ, DATABASE_URL=test_url, JWT_SECRET=secrets.token_urlsafe(48)):
        command.upgrade(Config(str(ROOT / "alembic.ini")), "head")
        from app.db import engine
        from app.main import app

        with TestClient(app) as test_client:
            yield test_client
        engine.dispose()


@pytest.fixture
def credentials(client):
    from app.db import SessionLocal
    from app.models import Payment, Subscription, User

    emails = []

    def make_credentials():
        email = f"css225-{uuid4().hex}@example.com"
        emails.append(email)
        return {"email": email, "password": secrets.token_urlsafe(18)}

    yield make_credentials
    with SessionLocal.begin() as db:
        users = select(User.id).where(User.email.in_(emails))
        subscriptions = select(Subscription.id).where(Subscription.user_id.in_(users))
        # PostgreSQL cascades period data and limits from subscriptions and users.
        db.execute(delete(Payment).where(Payment.subscription_id.in_(subscriptions)))
        db.execute(delete(Subscription).where(Subscription.user_id.in_(users)))
        db.execute(delete(User).where(User.email.in_(emails)))


@pytest.fixture
def account(client, credentials):
    def register_and_login():
        body = credentials()
        assert client.post("/api/auth/register", json=body).status_code == 201
        response = client.post("/api/auth/login", json=body)
        assert response.status_code == 200
        return {"Authorization": f"Bearer {response.json()['access_token']}"}

    return register_and_login


@pytest.fixture
def december_clock(client, monkeypatch):
    from app.services import ledger

    class DecemberDate(date):
        @classmethod
        def today(cls):
            return cls(2026, 12, 12)

    monkeypatch.setattr(ledger, "date", DecemberDate)
