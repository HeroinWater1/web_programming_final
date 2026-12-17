# Balance — Personal Subscription Tracker

Balance tracks recurring monthly expenses in Kazakhstani tenge (₸). The dashboard shows what you have paid this month, what is still due and which subscriptions are overdue. You record payments yourself. Balance does not connect to a bank, charge a card or cancel a subscription.

The interface opens in English. Use **RU** or **EN** on the sign-in page or dashboard to switch languages. The browser remembers your choice.

## How payments work

Add a subscription with its name, category, monthly cost and next payment date. After paying the provider, select **Record payment** and confirm the amount and scheduled date. Balance saves a receipt and advances the due date by one month.

- **Short months** use the last available day and preserve the original billing day. A January 31 payment moves to February 28 in a non-leap year and then to March 31.
- **Monthly totals** count payments by the date they were recorded. The upcoming total includes the next payment for each subscription due between today and month-end. Overdue payments appear separately.
- **Corrections** let you void the latest eligible payment and restore its scheduled date. The receipt stays visible and no longer counts toward spending.
- **Payment history** retains past amounts when a price changes or a subscription is archived. Restoring an archived subscription keeps its history.

## Planning and privacy

Set a monthly budget, compare costs per use or enter an hourly rate to see how much work time your payments represent. The **What if?** view estimates savings for the rest of the month and over 12 payments without changing any subscriptions.

You can track your share of a shared plan, set a renewal review date and label a payment card. Only enter a label, never a card number. Presentation mode hides personal details on screen while keeping dates and amounts visible.

## Architecture

FastAPI serves the HTML, CSS and JavaScript interface and the JSON API from the same origin. The browser uses Fetch for API requests. Pydantic validates input, SQLAlchemy manages PostgreSQL transactions and Alembic versions the schema.

Passwords are hashed with Argon2id. A signed JWT identifies the account for each authenticated request. The server checks record ownership and locks the subscription when recording a payment to prevent duplicate receipts for the same period.

## Running locally

Use Python 3.12 and PostgreSQL with the server tools on your PATH. From the repository root on Linux or macOS, run the following commands as a regular user.

```sh
python3 -m venv .venv
. .venv/bin/activate
python -m pip install -r requirements-dev.txt
export PG_BIN="$(pg_config --bindir)"
python scripts/local_postgres.py start
python -m alembic upgrade head
python -m uvicorn app.main:app --host 127.0.0.1 --port 8000
```

The database helper creates a local PostgreSQL cluster on port 55432, separate application and test databases, and a local `.env` file. To use an existing PostgreSQL server, configure the variables in `.env.example` before running Alembic and skip the cluster helper.

Open [Balance](http://127.0.0.1:8000/) to create an account. The [interactive API documentation](http://127.0.0.1:8000/docs) is served by the same process. To stop the local cluster after stopping the application, run `python scripts/local_postgres.py stop`.

## Tests

The database tests require a separate database whose name ends in `_test`. The local helper creates it automatically.

```sh
python -m pytest -q
python -m pip install -r requirements-browser.txt
python -m playwright install chromium
python -m pytest -q tests/browser_flow.py
```

## Assets

The interface uses [Inter](frontend/Inter-LICENSE.txt). Service logos in [brands](brands/) identify subscriptions and belong to their respective owners. Sources include [Spotify](https://developer.spotify.com/documentation/design), [Netflix](https://brand.netflix.com/) and [YouTube](https://brand.youtube/).
