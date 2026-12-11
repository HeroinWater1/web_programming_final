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
