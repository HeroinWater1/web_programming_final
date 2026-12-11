from concurrent.futures import ThreadPoolExecutor
from datetime import date, timedelta
from decimal import Decimal
from threading import Barrier

import pytest
from sqlalchemy import select


SUBSCRIPTIONS = "/api/subscriptions"
PAYMENTS = "/api/payments"
SUMMARY = "/api/summary"


def create_subscription(client, auth, *, due="2027-01-31", cost="1250.25", name="Кинозал"):
    response = client.post(SUBSCRIPTIONS, headers=auth, json={
        "name": name, "category": "Кино", "monthly_cost": cost, "next_payment_date": due,
    })
    assert response.status_code == 201, response.text
    return response.json()


def test_registration_normalizes_email_and_hashes_password(client, credentials):
    from app.db import SessionLocal
    from app.models import User

    body = credentials()
    response = client.post("/api/auth/register", json={**body, "email": body["email"].upper()})
    assert response.status_code == 201
    assert set(response.json()) == {"id", "email"}
    assert response.json()["email"] == body["email"]
    with SessionLocal() as db:
        stored = db.scalar(select(User.password_hash).where(User.id == response.json()["id"]))
        assert stored.startswith("$argon2id$")
    assert client.post("/api/auth/register", json=body).status_code == 409


def test_login_accepts_correct_password(client, credentials):
    body = credentials()
    assert client.post("/api/auth/register", json=body).status_code == 201
    assert client.post("/api/auth/login", json={**body, "password": "incorrect"}).status_code == 401
    login = client.post("/api/auth/login", json=body)
    assert login.status_code == 200
    token = login.json()["access_token"]
    assert login.json()["token_type"] == "bearer"
    assert client.get(SUBSCRIPTIONS, headers={"Authorization": f"Bearer {token}"}).status_code == 200


@pytest.mark.parametrize("headers", [{}, {"Authorization": "Bearer invalid"}], ids=["missing", "invalid"])
def test_protected_resources_require_authentication(client, headers):
    for path in (SUBSCRIPTIONS, PAYMENTS, SUMMARY):
        assert client.get(path, headers=headers).status_code == 401


def test_create_read_edit_and_sort_subscriptions(client, account):
    auth = account()
    later = create_subscription(client, auth, due="2027-05-03")
    early = create_subscription(client, auth, due="2027-01-03", name="  Архив  ")
    path = f"{SUBSCRIPTIONS}/{early['id']}"
    assert early["name"] == "Архив"
    assert early["billing_day"] == 3
    assert early["monthly_cost"] == "1250.25"
    assert client.get(path, headers=auth).json() == early
    assert client.get(SUBSCRIPTIONS, headers=auth).json() == [early, later]
    result = client.patch(path, headers=auth, json={
        "category": "Учёба", "monthly_cost": "19.99", "next_payment_date": "2027-02-15",
    })
    assert result.status_code == 200
    assert result.json()["billing_day"] == 15
    paid = client.post(f"{path}/payments", headers=auth, json={"scheduled_for": "2027-02-15"})
    assert paid.status_code == 201
    assert client.get(path, headers=auth).json()["next_payment_date"] == "2027-03-15"


def test_second_account_cannot_access_or_change_records(client, account):
    owner, other = account(), account()
    item = create_subscription(client, owner, due=date.today().isoformat())
    path = f"{SUBSCRIPTIONS}/{item['id']}"
    period = {"scheduled_for": item["next_payment_date"]}
    assert client.get(path, headers=other).status_code == 404
    assert client.patch(path, headers=other, json={"name": "Другой"}).status_code == 404
    assert client.delete(path, headers=other).status_code == 404
    assert client.post(f"{path}/payments", headers=other, json=period).status_code == 404
    assert client.post(f"{path}/payments", headers=owner, json=period).status_code == 201
    assert client.post(f"{path}/payments", headers=other, json=period).status_code == 404
    assert client.get(SUBSCRIPTIONS, headers=other).json() == []
    assert client.get(PAYMENTS, headers=other).json() == []
    summary = client.get(SUMMARY, headers=other).json()
    assert summary["paid_this_month"] == summary["upcoming_this_month"] == "0.00"


@pytest.mark.parametrize("bad", [
    {"monthly_cost": "0"}, {"monthly_cost": "-1"}, {"monthly_cost": "0.001"},
    {"monthly_cost": "10000000000"}, {"category": " "}, {"next_payment_date": "2027-02-29"},
    {"user_id": 42},
])
def test_reject_invalid_subscription(client, account, bad):
    auth = account()
    body = {"name": "Курс", "category": "Учёба", "monthly_cost": "10.00", "next_payment_date": "2027-01-31"}
    assert client.post(SUBSCRIPTIONS, headers=auth, json={**body, **bad}).status_code == 422
    assert client.get(SUBSCRIPTIONS, headers=auth).json() == []


@pytest.mark.parametrize("year,feb_day", [(2027, 28), (2028, 29)])
def test_month_end_replay_and_stale_period(client, account, year, feb_day):
    auth = account()
    january, february, march = f"{year}-01-31", f"{year}-02-{feb_day}", f"{year}-03-31"
    item = create_subscription(client, auth, due=january)
    path = f"{SUBSCRIPTIONS}/{item['id']}"

    first = client.post(f"{path}/payments", headers=auth, json={"scheduled_for": january})
    assert first.status_code == 201
    replay = client.post(f"{path}/payments", headers=auth, json={"scheduled_for": january})
    assert replay.status_code == 200 and replay.json() == first.json()
    assert len(client.get(PAYMENTS, headers=auth).json()) == 1
    assert client.get(path, headers=auth).json()["next_payment_date"] == february

    early = client.post(f"{path}/payments", headers=auth, json={"scheduled_for": march})
    assert early.status_code == 409
    assert client.patch(path, headers=auth, json={"next_payment_date": january}).status_code == 409
    # Saving the displayed February date alongside a price edit preserves the original 31st.
    edit = client.patch(path, headers=auth, json={"next_payment_date": february, "monthly_cost": "2000.50"})
    assert edit.status_code == 200 and edit.json()["billing_day"] == 31
    second = client.post(f"{path}/payments", headers=auth, json={"scheduled_for": february})
    assert second.status_code == 201
    assert client.get(path, headers=auth).json()["next_payment_date"] == march
    history = client.get(PAYMENTS, headers=auth).json()
    assert [p["amount"] for p in history] == ["2000.50", "1250.25"]
    assert all(p["paid_on"] == date.today().isoformat() for p in history)


def test_simultaneous_payment_requests_advance_once(client, account):
    auth = account()
    item = create_subscription(client, auth)
    path = f"{SUBSCRIPTIONS}/{item['id']}"
    ready = Barrier(4)

    def record():
        ready.wait(timeout=15)
        return client.post(f"{path}/payments", headers=auth, json={"scheduled_for": "2027-01-31"})

    with ThreadPoolExecutor(max_workers=4) as pool:
        responses = list(pool.map(lambda _: record(), range(4)))
    assert sorted(r.status_code for r in responses) == [200, 200, 200, 201]
    assert len({r.json()["id"] for r in responses}) == 1
    assert len(client.get(PAYMENTS, headers=auth).json()) == 1
    assert client.get(path, headers=auth).json()["next_payment_date"] == "2027-02-28"


def test_changed_price_requires_confirmation_but_paid_period_replays(client, account):
    auth = account()
    item = create_subscription(client, auth, cost="10.00")
    path = f"{SUBSCRIPTIONS}/{item['id']}"
    displayed = {"scheduled_for": item["next_payment_date"], "expected_amount": "10.00"}
    assert client.patch(path, headers=auth, json={"monthly_cost": "12.50"}).status_code == 200
    assert client.post(f"{path}/payments", headers=auth, json=displayed).status_code == 409
    assert client.get(PAYMENTS, headers=auth).json() == []
    assert client.get(path, headers=auth).json()["next_payment_date"] == item["next_payment_date"]
    paid = client.post(f"{path}/payments", headers=auth, json={**displayed, "expected_amount": "12.50"})
    assert paid.status_code == 201 and paid.json()["amount"] == "12.50"
    replay = client.post(f"{path}/payments", headers=auth, json=displayed)
    assert replay.status_code == 200 and replay.json() == paid.json()


def test_delete_preserves_receipt_and_monthly_paid_total(client, account):
    auth = account()
    item = create_subscription(client, auth, cost="0.10", due=date.today().isoformat())
    path = f"{SUBSCRIPTIONS}/{item['id']}"
    receipt = client.post(f"{path}/payments", headers=auth, json={"scheduled_for": item["next_payment_date"]})
    assert receipt.status_code == 201
    assert client.patch(path, headers=auth, json={"name": "Новое имя", "category": "Архив", "monthly_cost": "99.95"}).status_code == 200
    assert client.delete(path, headers=auth).status_code == 204
    assert client.get(path, headers=auth).status_code == 404
    assert client.get(SUBSCRIPTIONS, headers=auth).json() == []
    assert client.get(PAYMENTS, headers=auth).json() == [receipt.json()]
    assert receipt.json()["subscription_name"] == "Кинозал" and receipt.json()["amount"] == "0.10"
    summary = client.get(SUMMARY, headers=auth).json()
    assert summary["upcoming_this_month"] == "0.00" and summary["paid_this_month"] == "0.10"


def test_summary_uses_actual_dates_and_upcoming_month_window(client, account, monkeypatch):
    from app.db import SessionLocal
    from app.models import Payment
    from app.services import ledger

    class February(date):
        @classmethod
        def today(cls):
            return cls(2028, 2, 10)

    monkeypatch.setattr(ledger, "date", February)
    auth = account()
    for due, cost in [("2028-02-09", "80"), ("2028-02-10", "0.10"), ("2028-02-29", "0.20"), ("2028-03-01", "90")]:
        create_subscription(client, auth, due=due, cost=cost)
    old = create_subscription(client, auth, due="2027-11-15", cost="5.25")
    path = f"{SUBSCRIPTIONS}/{old['id']}/payments"
    assert client.post(path, headers=auth, json={"scheduled_for": "2027-11-15"}).status_code == 201
    # Add a previous-month receipt. Public writes always use the server's current day.
    with SessionLocal.begin() as db:
        db.add(Payment(
            subscription_id=old["id"], subscription_name=old["name"], category=old["category"],
            amount=Decimal("90.00"), scheduled_for=date(2027, 10, 15),
            paid_on=date(2028, 2, 1) - timedelta(days=1),
        ))
    assert client.get(SUMMARY, headers=auth).json() == {
        "as_of": "2028-02-10", "paid_this_month": "5.25", "upcoming_this_month": "0.30",
    }
