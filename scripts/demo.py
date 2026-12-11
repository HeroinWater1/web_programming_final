"""Prepare local defense data from the repository root with python -m scripts.demo."""

import argparse
import calendar
import csv
import json
import os
import secrets
import subprocess
import sys
import tempfile
from datetime import date, timedelta
from pathlib import Path
from urllib.error import HTTPError, URLError
from urllib.request import HTTPRedirectHandler, ProxyHandler, Request, build_opener


BASE_URL = "http://127.0.0.1:8000"
ACCOUNTS_FILE = Path(__file__).resolve().parents[1] / ".local" / "demo-accounts.json"
PENDING_FILE = ACCOUNTS_FILE.with_name("demo-pending.json")


class NoRedirect(HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        return None


LOCAL_HTTP = build_opener(ProxyHandler({}), NoRedirect())


def request(method, path, *, token=None, body=None, expected=(200,)):
    headers = {"Accept": "application/json"}
    data = None
    if body is not None:
        headers["Content-Type"] = "application/json"
        data = json.dumps(body).encode("utf-8")
    if token is not None:
        headers["Authorization"] = f"Bearer {token}"
    message = Request(BASE_URL + "/api" + path, data=data, headers=headers, method=method)
    try:
        with LOCAL_HTTP.open(message, timeout=10) as response:
            if response.status not in expected:
                raise RuntimeError(f"{method} {path}: unexpected HTTP {response.status}.")
            return response.status, json.load(response)
    except HTTPError as error:
        with error:
            if error.code in expected:
                return error.code, None
            raise RuntimeError(f"{method} {path}: HTTP {error.code}.") from None
    except (URLError, TimeoutError):
        raise RuntimeError(f"API unavailable at {BASE_URL}. Start the local app and rerun.") from None


def restrict_password_file(path):
    if os.name != "nt":
        path.chmod(0o600)
        return

    identity = subprocess.check_output(
        ["whoami.exe", "/user", "/fo", "csv", "/nh"],
        text=True,
        errors="replace",
    )
    sid = next(csv.reader(identity.splitlines()))[1]
    subprocess.run(
        ["icacls.exe", str(path), "/inheritance:r", "/grant:r", f"*{sid}:(F)"],
        check=True,
        stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
    )


def save_pending(state):
    PENDING_FILE.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.NamedTemporaryFile(
        mode="w", encoding="utf-8", dir=PENDING_FILE.parent, delete=False
    ) as temporary:
        path = Path(temporary.name)

    try:
        restrict_password_file(path)
        with path.open("w", encoding="utf-8") as output:
            json.dump(state, output, indent=2)
            output.write("\n")
        path.replace(PENDING_FILE)
    finally:
        path.unlink(missing_ok=True)


def register_account(state, role):
    if role in state:
        return state[role]

    for _ in range(5):
        credentials = {
            "email": f"tracker-demo-{role}-{secrets.token_hex(8)}@example.com",
            "password": secrets.token_urlsafe(24),
        }
        status, _ = request("POST", "/auth/register", body=credentials, expected=(201, 409))
        if status == 201:
            state[role] = credentials
            save_pending(state)
            return credentials

    raise RuntimeError("Unable to register a unique demo account.")


def login(credentials):
    _, session = request("POST", "/auth/login", body=credentials)
    return session["access_token"]


def seed_subscription(token, subscriptions, name, category, cost, due_date):
    if name in subscriptions:
        return subscriptions[name]

    _, subscription = request(
        "POST",
        "/subscriptions",
        token=token,
        body={
            "name": name,
            "category": category,
            "monthly_cost": cost,
            "next_payment_date": due_date.isoformat(),
        },
        expected=(201,),
    )
    return subscription


def seed_primary(token):
    _, summary = request("GET", "/summary", token=token)
    today = date.fromisoformat(summary["as_of"])
    yesterday = today - timedelta(days=1)
    month_end = today.replace(day=calendar.monthrange(today.year, today.month)[1])
    upcoming = min(today + timedelta(days=4), month_end)

    _, active = request("GET", "/subscriptions", token=token)
    subscriptions = {entry["name"]: entry for entry in active}
    seed_subscription(token, subscriptions, "Видеоклуб", "Развлечения", "2190.00", yesterday)
    seed_subscription(token, subscriptions, "Облачный диск", "Сервисы", "990.00", upcoming)
    music = seed_subscription(token, subscriptions, "Музыкальная студия", "Музыка", "1490.00", yesterday)
    _, payments = request("GET", "/payments", token=token)
    if not any(payment["subscription_id"] == music["id"] for payment in payments):
        request(
            "POST",
            f"/subscriptions/{music['id']}/payments",
            token=token,
            body={"scheduled_for": music["next_payment_date"]},
            expected=(200, 201),
        )


def seed_secondary(token):
    _, summary = request("GET", "/summary", token=token)
    today = date.fromisoformat(summary["as_of"])
    _, active = request("GET", "/subscriptions", token=token)
    subscriptions = {entry["name"]: entry for entry in active}
    seed_subscription(token, subscriptions, "Уроки рисования", "Образование", "2590.00", today)


def prepare_accounts(*, fresh):
    state = {}
    if not fresh and ACCOUNTS_FILE.exists():
        state = json.loads(ACCOUNTS_FILE.read_text(encoding="utf-8"))
        if state.get("ready"):
            return

    if PENDING_FILE.exists():
        state = json.loads(PENDING_FILE.read_text(encoding="utf-8"))
    if not state.get("ready"):
        seed_primary(login(register_account(state, "primary")))
        seed_secondary(login(register_account(state, "secondary")))
        state["ready"] = True
        save_pending(state)
    PENDING_FILE.replace(ACCOUNTS_FILE)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--fresh",
        action="store_true",
        help="Start or resume a new pair for a rehearsal. Keep the current pair until it is ready.",
    )
    args = parser.parse_args()

    try:
        prepare_accounts(fresh=args.fresh)
    except (RuntimeError, OSError, subprocess.CalledProcessError, ValueError, KeyError) as error:
        if isinstance(error, RuntimeError):
            print(error, file=sys.stderr)
        else:
            print("Could not read or save demo state, or the API response was invalid.", file=sys.stderr)
        print("Rerun the same command to resume demo preparation.", file=sys.stderr)
        return 1

    print("Demo accounts are ready. Open .local/demo-accounts.json to sign in.")
    print("Use the primary account for the walkthrough and secondary for the isolation check.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
