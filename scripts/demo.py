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
SCENARIO_ACCOUNTS_FILE = ACCOUNTS_FILE.with_name("demo-scenario-accounts.json")
SCENARIO_PENDING_FILE = ACCOUNTS_FILE.with_name("demo-scenario-pending.json")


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


def save_pending(state, pending_file):
    pending_file.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.NamedTemporaryFile(
        mode="w", encoding="utf-8", dir=pending_file.parent, delete=False
    ) as temporary:
        path = Path(temporary.name)

    try:
        restrict_password_file(path)
        with path.open("w", encoding="utf-8") as output:
            json.dump(state, output, indent=2)
            output.write("\n")
        path.replace(pending_file)
    finally:
        path.unlink(missing_ok=True)


def register_account(state, role, pending_file):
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
            save_pending(state, pending_file)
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


def record_initial_payments(token, subscriptions):
    _, payments = request("GET", "/payments", token=token)
    paid_ids = {payment["subscription_id"] for payment in payments}
    for subscription in subscriptions:
        if subscription["id"] in paid_ids:
            continue
        request(
            "POST",
            f"/subscriptions/{subscription['id']}/payments",
            token=token,
            body={"scheduled_for": subscription["next_payment_date"]},
            expected=(200, 201),
        )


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
    record_initial_payments(token, (music,))


def seed_scenario(token):
    _, summary = request("GET", "/summary", token=token)
    today = date.fromisoformat(summary["as_of"])
    month_end = calendar.monthrange(today.year, today.month)[1]
    film_due = today.replace(day=min(today.day + 5, month_end))
    cloud_due = today.replace(day=min(today.day + 3, month_end))
    previous_month_end = today.replace(day=1) - timedelta(days=1)
    film_scheduled = previous_month_end.replace(day=min(film_due.day, previous_month_end.day))

    _, active = request("GET", "/subscriptions", token=token)
    subscriptions = {entry["name"]: entry for entry in active}
    film = seed_subscription(token, subscriptions, "Киноклуб", "Кино", "2190.00", film_scheduled)
    music = seed_subscription(token, subscriptions, "Музыка", "Музыка", "1490.00", today)
    seed_subscription(token, subscriptions, "Облачный диск", "Хранилище", "990.00", cloud_due)
    seed_subscription(token, subscriptions, "Планировщик", "Учёба", "480.00", today - timedelta(days=1))
    record_initial_payments(token, (film, music))

    film_path = f"/subscriptions/{film['id']}"
    if film_scheduled.day != film_due.day:
        # A shorter previous month could only establish a smaller billing_day.
        request(
            "PATCH", film_path, token=token, body={"next_payment_date": film_due.isoformat()}
        )
    request("PUT", f"{film_path}/usage", token=token, body={"count": 3})


def seed_secondary(token):
    _, summary = request("GET", "/summary", token=token)
    today = date.fromisoformat(summary["as_of"])
    _, active = request("GET", "/subscriptions", token=token)
    subscriptions = {entry["name"]: entry for entry in active}
    seed_subscription(token, subscriptions, "Уроки рисования", "Образование", "2590.00", today)


def prepare_accounts(*, fresh, scenario=False):
    accounts_file = SCENARIO_ACCOUNTS_FILE if scenario else ACCOUNTS_FILE
    pending_file = SCENARIO_PENDING_FILE if scenario else PENDING_FILE
    seed = seed_scenario if scenario else seed_primary
    state = {}
    if not fresh and accounts_file.exists():
        state = json.loads(accounts_file.read_text(encoding="utf-8"))
        if state.get("ready"):
            return

    if pending_file.exists():
        state = json.loads(pending_file.read_text(encoding="utf-8"))
    if not state.get("ready"):
        seed(login(register_account(state, "primary", pending_file)))
        seed_secondary(login(register_account(state, "secondary", pending_file)))
        state["ready"] = True
        save_pending(state, pending_file)
    pending_file.replace(accounts_file)


def main():
    global BASE_URL
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--fresh",
        action="store_true",
        help="Start or resume a new pair for a rehearsal. Keep the current pair until it is ready.",
    )
    parser.add_argument("--scenario", action="store_true", help="Prepare the simulator walkthrough.")
    parser.add_argument("--port", type=int, default=8000, help="Port of the local app on 127.0.0.1.")
    args = parser.parse_args()
    if not 1 <= args.port <= 65535:
        parser.error("--port must be between 1 and 65535.")
    BASE_URL = f"http://127.0.0.1:{args.port}"

    try:
        prepare_accounts(fresh=args.fresh, scenario=args.scenario)
    except (RuntimeError, OSError, subprocess.CalledProcessError, ValueError, KeyError) as error:
        if isinstance(error, RuntimeError):
            print(error, file=sys.stderr)
        else:
            print("Could not read or save demo state, or the API response was invalid.", file=sys.stderr)
        print("Rerun the same command to resume demo preparation.", file=sys.stderr)
        return 1

    account_name = SCENARIO_ACCOUNTS_FILE.name if args.scenario else ACCOUNTS_FILE.name
    print(f"Demo accounts are ready. Open .local/{account_name} to sign in.")
    print("Use the primary account for the walkthrough and secondary for the isolation check.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
