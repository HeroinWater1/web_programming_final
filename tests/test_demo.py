import json

import pytest

from scripts import demo


def test_interrupted_fresh_demo_keeps_current_logins_and_resumes(tmp_path, monkeypatch):
    current = tmp_path / "demo-accounts.json"
    pending = tmp_path / "demo-pending.json"
    original = '{"ready": true, "primary": {"email": "existing@example.com"}}'
    current.write_text(original, encoding="utf-8")
    monkeypatch.setattr(demo, "ACCOUNTS_FILE", current)
    monkeypatch.setattr(demo, "PENDING_FILE", pending)
    monkeypatch.setattr(demo, "login", lambda credentials: credentials["email"])
    monkeypatch.setattr(demo, "seed_primary", lambda token: None)
    monkeypatch.setattr(demo, "seed_secondary", lambda token: None)

    registered = []
    interrupt = True

    def registration(method, path, *, body, expected):
        assert (method, path) == ("POST", "/auth/register")
        if registered and interrupt:
            raise RuntimeError("API unavailable")
        registered.append(body["email"])
        return 201, {}

    monkeypatch.setattr(demo, "request", registration)
    with pytest.raises(RuntimeError, match="API unavailable"):
        demo.prepare_accounts(fresh=True)
    assert current.read_text(encoding="utf-8") == original
    assert json.loads(pending.read_text(encoding="utf-8"))["primary"]["email"] == registered[0]

    interrupt = False
    demo.prepare_accounts(fresh=True)
    completed = json.loads(current.read_text(encoding="utf-8"))
    assert completed["ready"] is True
    assert [completed[role]["email"] for role in ("primary", "secondary")] == registered
    assert not pending.exists()


def test_scenario_demo_matches_defense_totals_and_can_rerun(client, account, december_clock, monkeypatch):
    auth = account()

    def request(method, path, *, token=None, body=None, expected=(200,)):
        response = client.request(method, f"/api{path}", headers={"Authorization": f"Bearer {token}"}, json=body)
        assert response.status_code in expected
        return response.status_code, response.json() if response.content else None

    monkeypatch.setattr(demo, "request", request)
    token = auth["Authorization"].removeprefix("Bearer ")
    demo.seed_scenario(token)

    summary = client.get("/api/summary", headers=auth).json()
    assert summary == {"as_of": "2026-12-12", "paid_this_month": "3680.00", "upcoming_this_month": "3180.00"}
    subscriptions = client.get("/api/subscriptions", headers=auth).json()
    cinema = next(row for row in subscriptions if row["name"] == "Киноклуб")
    assert cinema["monthly_cost"] == "2190.00"
    detailed = client.get("/api/summary", headers={**auth, "X-Balance-Details": "1"}).json()
    cinema_details = next(row for row in detailed["subscription_details"] if row["subscription_id"] == cinema["id"])
    assert (cinema_details["usage_count"], cinema_details["cost_per_use"]) == (3, "730.00")
    payments = client.get("/api/payments", headers=auth).json()
    assert any(
        row["subscription_name"] == "Киноклуб" and row["scheduled_for"] == "2026-11-17" and row["paid_on"] == "2026-12-12"
        for row in payments
    )

    demo.seed_scenario(token)
    assert client.get("/api/subscriptions", headers=auth).json() == subscriptions
    assert client.get("/api/payments", headers=auth).json() == payments
