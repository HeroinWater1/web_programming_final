from concurrent.futures import ThreadPoolExecutor
from datetime import date, timedelta
from decimal import Decimal
from threading import Barrier

import pytest
from sqlalchemy import select


SUBSCRIPTIONS = "/api/subscriptions"
PAYMENTS = "/api/payments"
SUMMARY = "/api/summary"
DETAILS = {"X-Balance-Details": "1"}


def create_subscription(client, auth, *, due="2027-01-31", cost="1250.25", name="Кинозал", **options):
    response = client.post(SUBSCRIPTIONS, headers=auth, json={
        "name": name, "category": "Кино", "monthly_cost": cost, "next_payment_date": due, **options,
    })
    assert response.status_code == 201, response.text
    return response.json()


def test_auto_brand_matches_normalized_alias(client, account):
    item = create_subscription(client, account(), name="sPoTiFy   Premium")
    assert item.get("brand_key") == "spotify"


def test_restore_preserves_clamped_billing_day(client, account):
    auth = account()
    item = create_subscription(client, auth)
    path = f"{SUBSCRIPTIONS}/{item['id']}"
    assert client.post(f"{path}/payments", headers=auth, json={"scheduled_for": "2027-01-31"}).status_code == 201
    assert client.delete(path, headers=auth).status_code == 204
    restored = client.post(f"{path}/restore", headers=auth, json={"next_payment_date": "2027-02-28"})
    assert restored.status_code == 200
    assert restored.json()["id"] == item["id"]
    assert restored.json()["billing_day"] == 31
    assert len(client.get(PAYMENTS, headers=auth).json()) == 1


def test_void_returns_due_period_and_releases_it_for_repayment(client, account, december_clock):
    auth = account()
    item = create_subscription(client, auth)
    path = f"{SUBSCRIPTIONS}/{item['id']}"
    period = {"scheduled_for": "2027-01-31"}
    original = client.post(f"{path}/payments", headers=auth, json=period).json()
    void = client.post(f"{PAYMENTS}/{original['id']}/void", headers=auth)
    assert void.status_code == 200
    assert void.json()["voided_on"] == "2026-12-12"
    assert client.get(path, headers=auth).json()["next_payment_date"] == "2027-01-31"
    assert client.get(SUMMARY, headers=auth).json()["paid_this_month"] == "0.00"
    assert client.post(f"{path}/payments", headers=auth, json=period).status_code == 201
    history = client.get(PAYMENTS, headers=auth).json()
    assert len(history) == 2
    assert sum(payment["voided_on"] is None for payment in history) == 1


def test_manual_and_opted_out_brand_snapshots_survive_rename(client, account):
    auth = account()
    item = create_subscription(client, auth, name="Моя музыка", brand_mode="manual", brand_key="spotify")
    path = f"{SUBSCRIPTIONS}/{item['id']}"
    assert client.get(path, headers=auth).json()["brand_key"] == "spotify"
    assert client.post(f"{path}/payments", headers=auth, json={"scheduled_for": "2027-01-31"}).status_code == 201
    edit = client.patch(path, headers=auth, json={"brand_mode": "none", "name": "Netflix"})
    assert edit.json()["brand_key"] is None
    assert client.post(f"{path}/payments", headers=auth, json={"scheduled_for": "2027-02-28"}).status_code == 201
    assert client.patch(path, headers=auth, json={"brand_mode": "auto"}).json()["brand_key"] == "netflix"
    assert client.patch(path, headers=auth, json={"name": "YouTube"}).json()["brand_key"] == "youtube"
    assert client.patch(path, headers=auth, json={"name": "YouTube не мой"}).json()["brand_key"] is None
    assert [r["brand_key"] for r in client.get(PAYMENTS, headers=auth).json()] == [None, "spotify"]


@pytest.mark.parametrize("patch", [
    {"payment_source": " "}, {"payment_source": "x" * 61},
    {"brand_mode": "manual"}, {"brand_mode": "manual", "brand_key": "unregistered"},
    {"brand_mode": "invalid"},
])
def test_invalid_source_or_brand_does_not_modify_subscription(client, account, patch):
    auth = account()
    item = create_subscription(client, auth)
    path = f"{SUBSCRIPTIONS}/{item['id']}"
    assert client.patch(path, headers=auth, json=patch).status_code == 422
    assert client.get(path, headers=auth).json() == item


def test_trial_ends_on_payment_and_void_restores_trial_without_reverting_card(client, account, december_clock):
    auth = account()
    item = create_subscription(client, auth, is_trial=True, payment_source="а" * 60, due="2026-12-14")
    path = f"{SUBSCRIPTIONS}/{item['id']}"
    assert item["payment_source"] == "а" * 60
    receipt = client.post(f"{path}/payments", headers=auth, json={"scheduled_for": "2026-12-14"}).json()
    paid = client.patch(path, headers=auth, json={"payment_source": "Резервная"}).json()
    assert paid["is_trial"] is False
    assert paid["voidable_payment_id"] == receipt["id"]
    assert client.post(f"{PAYMENTS}/{receipt['id']}/void", headers=auth).status_code == 200
    corrected = client.get(path, headers=auth).json()
    assert corrected["is_trial"] is True
    assert corrected["payment_source"] == "Резервная"
    summary = client.get(SUMMARY, headers={**auth, **DETAILS}).json()
    assert summary["paid_rows"] == []
    assert summary["budget"]["paid"] == "0.00"
    assert summary["upcoming_this_month"] == "1250.25"
    assert client.patch(path, headers=auth, json={"payment_source": None}).json()["payment_source"] is None


def test_archive_and_void_check_owner_token_and_paid_period(client, account):
    owner, other = account(), account()
    item = create_subscription(client, owner)
    path = f"{SUBSCRIPTIONS}/{item['id']}"
    receipt = client.post(f"{path}/payments", headers=owner, json={"scheduled_for": "2027-01-31"}).json()
    void = f"{PAYMENTS}/{receipt['id']}/void"
    assert client.post(void).status_code == 401
    assert client.post(void, headers=other).status_code == 404
    assert client.delete(path, headers=owner).status_code == 204
    assert client.post(void, headers=owner).status_code == 409
    archived = f"{SUBSCRIPTIONS}?archived=true"
    assert client.get(archived).status_code == 401
    assert client.get(archived, headers=other).json() == []
    assert [row["id"] for row in client.get(archived, headers=owner).json()] == [item["id"]]
    restore, target = f"{path}/restore", {"next_payment_date": "2027-02-17"}
    assert client.post(restore, json=target).status_code == 401
    assert client.post(restore, headers=other, json=target).status_code == 404
    for invalid in ("2027-01-01", "2027-01-31"):
        assert client.post(restore, headers=owner, json={"next_payment_date": invalid}).status_code == 409
    assert client.post(restore, headers=owner, json=target).json()["billing_day"] == 17
    assert client.get(archived, headers=owner).json() == []
    assert client.post(void, headers=owner).status_code == 409


def test_legacy_receipt_infers_brand_but_cannot_reverse_schedule(client, account):
    from app.db import SessionLocal
    from app.models import Payment

    auth = account()
    item = create_subscription(client, auth, name="Netflix", due="2027-02-28")
    with SessionLocal.begin() as db:
        db.add(Payment(
            subscription_id=item["id"], subscription_name="Spotify Premium", category="Музыка",
            amount=Decimal("4.11"), scheduled_for=date(2027, 1, 28), paid_on=date(2027, 1, 28),
        ))
    receipt, = client.get(PAYMENTS, headers=auth).json()
    assert receipt["brand_key"] == "spotify"
    assert client.post(f"{PAYMENTS}/{receipt['id']}/void", headers=auth).status_code == 409
    assert client.get(f"{SUBSCRIPTIONS}/{item['id']}", headers=auth).json() == item


def test_void_rejects_older_payment_and_reedited_schedule(client, account):
    auth = account()
    item = create_subscription(client, auth)
    path = f"{SUBSCRIPTIONS}/{item['id']}"
    first, second = [
        client.post(f"{path}/payments", headers=auth, json={"scheduled_for": due}).json()
        for due in ("2027-01-31", "2027-02-28")
    ]
    assert client.post(f"{PAYMENTS}/{first['id']}/void", headers=auth).status_code == 409
    for due in ("2027-03-19", "2027-03-31"):
        assert client.patch(path, headers=auth, json={"next_payment_date": due}).status_code == 200
    assert client.post(f"{PAYMENTS}/{second['id']}/void", headers=auth).status_code == 409
    assert client.get(path, headers=auth).json()["voidable_payment_id"] is None
    assert client.get(PAYMENTS, headers=auth).json() == [second, first]


def test_two_simultaneous_void_requests_only_reverse_once(client, account):
    auth = account()
    item = create_subscription(client, auth)
    path = f"{SUBSCRIPTIONS}/{item['id']}"
    receipt = client.post(f"{path}/payments", headers=auth, json={"scheduled_for": "2027-01-31"}).json()
    ready = Barrier(2)

    def reverse():
        ready.wait(timeout=15)
        return client.post(f"{PAYMENTS}/{receipt['id']}/void", headers=auth).status_code

    with ThreadPoolExecutor(max_workers=2) as pool:
        requests = [pool.submit(reverse) for _ in range(2)]
        assert sorted(job.result() for job in requests) == [200, 409]
    assert client.get(path, headers=auth).json()["next_payment_date"] == "2027-01-31"
    assert client.get(PAYMENTS, headers=auth).json()[0]["voided_on"] is not None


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


def test_detailed_summary_accounts_for_actual_and_planned_payment_dates(client, account, december_clock):
    auth = account()
    cinema = create_subscription(client, auth, name="Киноклуб", due="2026-12-17", cost="2190")
    music = create_subscription(client, auth, name="Музыка", due="2026-12-31", cost="990")
    archive = create_subscription(client, auth, name="Архив", due="2026-11-17", cost="3680")
    receipt = client.post(f"{SUBSCRIPTIONS}/{archive['id']}/payments", headers=auth, json={
        "scheduled_for": "2026-11-17",
    })
    assert receipt.status_code == 201
    assert client.delete(f"{SUBSCRIPTIONS}/{archive['id']}", headers=auth).status_code == 204
    create_subscription(client, auth, due="2026-12-11", cost="80")
    create_subscription(client, auth, due="2027-01-01", cost="90")

    totals = client.get(SUMMARY, headers=auth).json()
    assert totals == {"as_of": "2026-12-12", "paid_this_month": "3680.00", "upcoming_this_month": "3180.00"}
    response = client.get(SUMMARY, headers={**auth, **DETAILS})
    assert response.status_code == 200
    data = response.json()
    assert {key: data[key] for key in totals} == totals
    assert set(data) == set(totals) | {"paid_rows", "upcoming_rows", "subscription_details", "budget"}
    assert [(row["amount"], row["scheduled_for"], row["paid_on"]) for row in data["paid_rows"]] == [
        ("3680.00", "2026-11-17", "2026-12-12"),
    ]
    assert [row["id"] for row in data["upcoming_rows"]] == [cinema["id"], music["id"]]
    assert sum(Decimal(row["monthly_cost"]) for row in data["upcoming_rows"]) == Decimal("3180.00")


def test_usage_rounds_half_up_and_reloads_current_count(client, account, december_clock):
    auth = account()
    cinema = create_subscription(client, auth, name="Киноклуб", due="2026-12-17", cost="2190")
    subscription_path = f"{SUBSCRIPTIONS}/{cinema['id']}"
    usage_path = f"{subscription_path}/usage"

    response = client.put(usage_path, headers=auth, json={"month": "2026-12", "count": 3})
    assert response.status_code == 200
    assert response.json() == {"month": "2026-12", "count": 3, "cost_per_use": "730.00"}
    assert client.put(usage_path, headers=auth, json={"month": "2026-11", "count": 1}).status_code == 409
    assert client.put(usage_path, headers=auth, json={"count": -1}).status_code == 422

    details = client.get(SUMMARY, headers={**auth, **DETAILS}).json()["subscription_details"]
    assert [(row["subscription_id"], row["usage_count"], row["cost_per_use"]) for row in details] == [
        (cinema["id"], 3, "730.00"),
    ]

    assert client.patch(subscription_path, headers=auth, json={"monthly_cost": "1.01"}).status_code == 200
    corrected = client.put(usage_path, headers=auth, json={"count": 2})
    assert corrected.status_code == 200
    assert corrected.json()["cost_per_use"] == "0.51"
    zero = client.put(usage_path, headers=auth, json={"count": 0})
    assert zero.status_code == 200
    assert zero.json()["cost_per_use"] is None


def test_renewal_decision_applies_once_per_planned_period(client, account, december_clock):
    auth = account()
    service = create_subscription(client, auth, due="2026-12-17", review_days=5)
    path = f"{SUBSCRIPTIONS}/{service['id']}"
    renewal = f"{path}/renewal"
    period = {"scheduled_for": "2026-12-17"}
    later = {**period, "decision": "later", "review_on": "2026-12-14", "note": "Уточнить цену"}

    row = client.get(SUMMARY, headers={**auth, **DETAILS}).json()["subscription_details"][0]
    assert row["review_due_on"] == "2026-12-12"
    assert row["renewal"] is None
    assert client.put(renewal, headers=auth, json={**period, "decision": "later"}).status_code == 422
    assert client.put(renewal, headers=auth, json={**later, "review_on": "2026-12-12"}).status_code == 422
    saved = client.put(renewal, headers=auth, json=later)
    assert saved.status_code == 200
    assert saved.json() == {**later, "decided_on": "2026-12-12"}
    assert client.get(SUMMARY, headers={**auth, **DETAILS}).json()["subscription_details"][0]["renewal"] == saved.json()

    assert client.post(f"{path}/payments", headers=auth, json=period).status_code == 201
    assert client.put(renewal, headers=auth, json={**period, "decision": "keep"}).status_code == 409
    next_row = client.get(SUMMARY, headers={**auth, **DETAILS}).json()["subscription_details"][0]
    assert next_row["review_due_on"] == "2027-01-12"
    assert next_row["renewal"] is None
    next_period = {"scheduled_for": "2027-01-17", "decision": "keep", "note": "Оставить"}
    saved = client.put(renewal, headers=auth, json=next_period)
    assert saved.status_code == 200
    assert saved.json() == {**next_period, "decided_on": "2026-12-12", "review_on": None}


def test_usage_and_renewal_on_month_start_persist_independently(client, account, december_clock):
    auth = account()
    service = create_subscription(client, auth, due="2026-12-01", cost="9")
    path = f"{SUBSCRIPTIONS}/{service['id']}"
    period = {"scheduled_for": "2026-12-01"}
    renewal = client.put(f"{path}/renewal", headers=auth, json={**period, "decision": "keep"})
    assert renewal.status_code == 200
    assert client.put(f"{path}/usage", headers=auth, json={"count": 3}).status_code == 200
    row = client.get(SUMMARY, headers={**auth, **DETAILS}).json()["subscription_details"][0]
    assert row["renewal"] == renewal.json()
    assert (row["usage_count"], row["cost_per_use"]) == (3, "3.00")
    assert row["overdue_count"] == 1

    assert client.post(f"{path}/payments", headers=auth, json=period).status_code == 201
    row = client.get(SUMMARY, headers={**auth, **DETAILS}).json()["subscription_details"][0]
    assert (row["usage_count"], row["renewal"], row["overdue_count"]) == (3, None, 0)


def test_personal_share_is_nullable_with_full_price_in_receipt_and_forecast(client, account, december_clock):
    auth = account()
    service = create_subscription(client, auth, due="2026-12-17", cost="3000", personal_share="750")
    path = f"{SUBSCRIPTIONS}/{service['id']}"
    assert service["personal_share"] == "750.00"
    assert service["review_days"] is None
    rows = client.get(SUMMARY, headers={**auth, **DETAILS}).json()["upcoming_rows"]
    assert [(row["monthly_cost"], row["personal_share"]) for row in rows] == [("3000.00", "750.00")]
    assert client.patch(path, headers=auth, json={"monthly_cost": "749.99"}).status_code == 422
    assert client.patch(path, headers=auth, json={"personal_share": "3000.01"}).status_code == 422

    receipt = client.post(f"{path}/payments", headers=auth, json={"scheduled_for": "2026-12-17", "expected_amount": "3000"})
    assert receipt.status_code == 201
    assert receipt.json()["amount"] == "3000.00"
    assert "personal_share" not in receipt.json()

    zero = client.patch(path, headers=auth, json={"personal_share": "0", "review_days": 365})
    assert zero.status_code == 200
    assert zero.json()["personal_share"] == "0.00"
    assert zero.json()["review_days"] == 365
    removed = client.patch(path, headers=auth, json={"personal_share": None, "review_days": None})
    assert removed.status_code == 200
    reloaded = client.get(path, headers=auth).json()
    assert reloaded["personal_share"] is None and reloaded["review_days"] is None
    assert client.get(PAYMENTS, headers=auth).json() == [receipt.json()]


@pytest.mark.parametrize("options", [{"personal_share": "-0.01"}, {"review_days": 0}, {"review_days": 366}])
def test_subscription_option_ranges(client, account, options):
    auth = account()
    response = client.post(SUBSCRIPTIONS, headers=auth, json={
        "name": "Курс", "category": "Учёба", "monthly_cost": "10.00", "next_payment_date": "2026-12-13", **options,
    })
    assert response.status_code == 422


def test_month_limits_include_actual_payments_and_only_nearest_upcoming(client, account, december_clock):
    auth = account()
    archived = create_subscription(client, auth, due="2026-11-17", cost="600.25")
    archived_path = f"{SUBSCRIPTIONS}/{archived['id']}"
    assert client.post(f"{archived_path}/payments", headers=auth, json={"scheduled_for": "2026-11-17"}).status_code == 201
    assert client.delete(archived_path, headers=auth).status_code == 204
    create_subscription(client, auth, due="2026-12-31", cost="100.10")
    create_subscription(client, auth, due="2026-12-31", cost="50.20")
    create_subscription(client, auth, due="2026-12-11", cost="90")
    create_subscription(client, auth, due="2027-01-03", cost="200")

    amount = {"amount": "700.00"}
    saved = client.put("/api/limits/2026-12", headers=auth, json=amount)
    assert saved.status_code == 200
    assert saved.json() == {
        "month": "2026-12", "limit": "700.00", "paid": "600.25", "upcoming": "150.30", "remaining": "-50.55",
    }
    assert client.get("/api/limits/2026-12", headers=auth).json() == saved.json()
    assert client.get(SUMMARY, headers={**auth, **DETAILS}).json()["budget"] == saved.json()
    assert client.get("/api/limits/2026-11", headers=auth).json() == {
        "month": "2026-11", "limit": None, "paid": "0.00", "upcoming": "0.00", "remaining": None,
    }
    assert client.get("/api/limits/2027-01", headers=auth).json() == {
        "month": "2027-01", "limit": None, "paid": "0.00", "upcoming": "200.00", "remaining": None,
    }
    assert client.get("/api/limits/2026-13", headers=auth).status_code == 422


def test_overdue_paginates_month_end_periods_and_payment_advances_one(client, account, december_clock):
    auth = account()
    service = create_subscription(client, auth, due="2026-01-31", cost="10")
    path = f"{SUBSCRIPTIONS}/{service['id']}"
    assert client.get(f"{path}/overdue?offset=0&limit=3", headers=auth).json() == {
        "count": 11, "offset": 0, "dates": ["2026-01-31", "2026-02-28", "2026-03-31"],
    }
    assert client.get(f"{path}/overdue?offset=10", headers=auth).json() == {
        "count": 11, "offset": 10, "dates": ["2026-11-30"],
    }
    assert client.get(f"{path}/overdue?offset=-1", headers=auth).status_code == 422
    assert client.post(f"{path}/payments", headers=auth, json={"scheduled_for": "2026-01-31"}).status_code == 201
    assert client.get(path, headers=auth).json()["next_payment_date"] == "2026-02-28"
    assert client.get(f"{path}/overdue?offset=0&limit=2", headers=auth).json() == {
        "count": 10, "offset": 0, "dates": ["2026-02-28", "2026-03-31"],
    }
    today = create_subscription(client, auth, due="2026-12-12", cost="90")
    assert client.get(f"{SUBSCRIPTIONS}/{today['id']}/overdue", headers=auth).json()["count"] == 0


def test_new_operations_require_authentication_and_isolate_owners(client, account, december_clock):
    owner, other = account(), account()
    service = create_subscription(client, owner, due="2026-12-17", cost="2190")
    subscription = f"{SUBSCRIPTIONS}/{service['id']}"
    operations = [
        ("GET", f"{subscription}/overdue", None),
        ("PUT", f"{subscription}/usage", {"count": 3}),
        ("PUT", f"{subscription}/renewal", {"scheduled_for": "2026-12-17", "decision": "keep"}),
    ]
    for method, path, data in operations:
        assert client.request(method, path, json=data).status_code == 401
        assert client.request(method, path, headers=other, json=data).status_code == 404
    assert client.get(SUMMARY, headers=DETAILS).status_code == 401
    assert client.get("/api/limits/2026-12").status_code == 401
    assert client.put("/api/limits/2026-12", json={"amount": "5000"}).status_code == 401

    assert client.put("/api/limits/2026-12", headers=owner, json={"amount": "5000"}).status_code == 200
    assert client.put("/api/limits/2026-12", headers=other, json={"amount": "90"}).status_code == 200
    owner_summary = client.get(SUMMARY, headers={**owner, **DETAILS}).json()
    other_summary = client.get(SUMMARY, headers={**other, **DETAILS}).json()
    assert owner_summary["budget"]["limit"] == "5000.00"
    assert other_summary["budget"]["limit"] == "90.00"
    assert other_summary["paid_rows"] == other_summary["upcoming_rows"] == other_summary["subscription_details"] == []


@pytest.mark.parametrize("cost", ["100000000", "10000000.01", "99999999.99"])
def test_cost_above_limit_is_rejected_on_create_and_update(client, account, cost):
    auth = account()
    body = {"name": "Курс", "category": "Учёба", "monthly_cost": cost, "next_payment_date": "2027-01-31"}
    assert client.post(SUBSCRIPTIONS, headers=auth, json=body).status_code == 422
    item = create_subscription(client, auth, cost="500")
    path = f"{SUBSCRIPTIONS}/{item['id']}"
    assert client.patch(path, headers=auth, json={"monthly_cost": cost}).status_code == 422
    assert client.get(path, headers=auth).json()["monthly_cost"] == "500.00"


def test_cost_limit_and_smallest_cost_are_accepted(client, account):
    auth = account()
    assert create_subscription(client, auth, cost="10000000")["monthly_cost"] == "10000000.00"
    assert create_subscription(client, auth, cost="0.01")["monthly_cost"] == "0.01"


@pytest.mark.parametrize("field,length", [("name", 100), ("category", 60)])
def test_text_length_limits(client, account, field, length):
    auth = account()
    body = {"name": "Курс", "category": "Учёба", "monthly_cost": "10", "next_payment_date": "2027-01-31"}
    assert client.post(SUBSCRIPTIONS, headers=auth, json={**body, field: "я" * length}).status_code == 201
    assert client.post(SUBSCRIPTIONS, headers=auth, json={**body, field: "я" * (length + 1)}).status_code == 422


@pytest.mark.parametrize("bad", [
    {"monthly_cost": "abc"}, {"monthly_cost": ""}, {"monthly_cost": None}, {"name": "a\u0000b"},
    {"next_payment_date": "0000-01-01"}, {"next_payment_date": "2027-13-01"}, {"next_payment_date": "31.01.2027"},
    {"review_days": 0}, {"review_days": 366}, {"personal_share": "-1"}, {"personal_share": "10000000.01"},
])
def test_more_invalid_subscription_inputs_are_rejected(client, account, bad):
    auth = account()
    body = {"name": "Курс", "category": "Учёба", "monthly_cost": "10.00", "next_payment_date": "2027-01-31"}
    assert client.post(SUBSCRIPTIONS, headers=auth, json={**body, **bad}).status_code == 422
    assert client.get(SUBSCRIPTIONS, headers=auth).json() == []


def test_share_above_cost_is_rejected_without_server_error(client, account):
    auth = account()
    body = {"name": "Курс", "category": "Учёба", "monthly_cost": "10.00", "next_payment_date": "2027-01-31"}
    assert client.post(SUBSCRIPTIONS, headers=auth, json={**body, "personal_share": "10.01"}).status_code == 422
    item = create_subscription(client, auth, cost="10")
    path = f"{SUBSCRIPTIONS}/{item['id']}"
    assert client.patch(path, headers=auth, json={"personal_share": "10.01"}).status_code == 422
    assert client.patch(path, headers=auth, json={"monthly_cost": "5", "personal_share": "6"}).status_code == 422


def test_payment_on_the_last_supported_date_does_not_crash(client, account):
    auth = account()
    item = create_subscription(client, auth, due="9999-12-31")
    response = client.post(f"{SUBSCRIPTIONS}/{item['id']}/payments", headers=auth, json={"scheduled_for": "9999-12-31"})
    assert response.status_code < 500, response.text


@pytest.mark.parametrize("password,status", [("a" * 7, 422), ("a" * 8, 201), ("a" * 128, 201), ("a" * 129, 422)])
def test_password_length_limits(client, credentials, password, status):
    body = {**credentials(), "password": password}
    assert client.post("/api/auth/register", json=body).status_code == status


@pytest.mark.parametrize("email", ["not-an-email", "a@b", "", "a" * 250 + "@example.com"])
def test_invalid_email_is_rejected(client, credentials, email):
    assert client.post("/api/auth/register", json={**credentials(), "email": email}).status_code == 422

