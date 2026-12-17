"""Run explicitly with python -m pytest -q tests/browser_flow.py."""

import json
import os
import subprocess
import sys
import time
from datetime import date
from pathlib import Path
from urllib.error import URLError
from urllib.parse import urljoin
from urllib.request import ProxyHandler, build_opener

import pytest
from playwright.sync_api import expect, sync_playwright


ROOT = Path(__file__).resolve().parents[1]
SUBSCRIPTIONS = "/api/subscriptions"
NAME = "Кинозал"
NEW_NAME = "Медиатека"
JANUARY, FEBRUARY, MARCH = "2024-01-31", "2024-02-29", "2024-03-31"


# The child binds its own socket. Closing its stdin asks Uvicorn to shut down
# cleanly even when a Windows virtual-environment launcher is the parent PID.
SERVE = """
import json, os, socket, sys, threading
from datetime import date
from pathlib import Path
import uvicorn

if sys.argv[3]:
    from app.services import ledger

    class FixtureDate(date):
        @classmethod
        def today(cls):
            return cls.fromisoformat(sys.argv[3])

    ledger.date = FixtureDate

server = uvicorn.Server(uvicorn.Config("app.main:app", log_level="error"))
def stop_on_eof():
    sys.stdin.buffer.read()
    server.should_exit = True

with socket.socket() as sock:
    sock.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
    sock.bind(("127.0.0.1", int(sys.argv[1])))
    port_file = Path(sys.argv[2])
    temporary = port_file.with_suffix(".tmp")
    temporary.write_text(json.dumps([sock.getsockname()[1], os.getpid()]))
    temporary.replace(port_file)
    threading.Thread(target=stop_on_eof, daemon=True).start()
    server.run(sockets=[sock])
"""


class TestServerProcess:
    __test__ = False

    def __init__(self, port_file, as_of=""):
        self.port_file = port_file
        self.as_of = as_of
        self.process = None
        self.port = 0

    def start(self):
        self.port_file.unlink(missing_ok=True)
        self.process = subprocess.Popen(
            [sys.executable, "-c", SERVE, str(self.port), str(self.port_file), self.as_of],
            cwd=ROOT, stdin=subprocess.PIPE,
        )
        probe = build_opener(ProxyHandler({}))
        deadline = time.monotonic() + 20
        while time.monotonic() < deadline:
            if self.process.poll() is not None:
                pytest.fail(f"Private Uvicorn process exited with code {self.process.returncode}")
            if self.port_file.exists():
                self.port, self.pid = json.loads(self.port_file.read_text())
                self.url = f"http://127.0.0.1:{self.port}"
                try:
                    with probe.open(self.url, timeout=0.5) as response:
                        if response.status == 200:
                            return
                except (URLError, TimeoutError, ConnectionError):
                    pass
            time.sleep(0.05)
        pytest.fail("Private Uvicorn process did not become ready within 20 seconds")

    def stop(self):
        if self.process is None:
            return
        self.process.stdin.close()
        try:
            self.process.wait(timeout=10)
        except subprocess.TimeoutExpired:
            self.process.kill()
            self.process.wait(timeout=5)
            pytest.fail("Private Uvicorn process missed its shutdown deadline")
        finally:
            self.process = None

    def restart(self):
        previous_url, previous_pid = self.url, self.pid
        self.stop()
        self.start()
        assert self.url == previous_url
        assert self.pid != previous_pid


def start_test_server(client, tmp_path, as_of=""):
    # client verifies the separate PostgreSQL database and migrates it before
    # replacing DATABASE_URL and JWT_SECRET for this process and its children.
    assert os.environ["DATABASE_URL"] == os.environ["TEST_DATABASE_URL"]
    instance = TestServerProcess(tmp_path / "uvicorn.json", as_of)
    try:
        instance.start()
        yield instance
    finally:
        instance.stop()


@pytest.fixture
def server(client, tmp_path):
    yield from start_test_server(client, tmp_path)


@pytest.fixture
def scenario_server(client, tmp_path):
    yield from start_test_server(client, tmp_path, as_of="2026-12-12")


@pytest.fixture
def browser():
    with sync_playwright() as playwright:
        with playwright.chromium.launch(channel=os.getenv("PLAYWRIGHT_CHANNEL")) as instance:
            yield instance


def submit(page, button, method, path, status):
    target = urljoin(page.url, path)
    with page.expect_response(
        lambda response: response.url == target and response.request.method == method
    ) as capture:
        button.click()
    response = capture.value
    assert response.status == status, f"{method} {path} returned {response.status}"
    return response


def sign_in(page, account):
    expect(page.locator("#landing-view, #auth-view").locator("visible=true")).to_be_visible()
    if page.locator("#landing-view").is_visible():
        page.locator("#landing-login").click()
    page.get_by_label("Электронная почта").fill(account["email"])
    page.locator("#auth-password").fill(account["password"])
    submit(page, page.get_by_role("button", name="Войти", exact=True), "POST", "/api/auth/login", 200)
    expect(page.locator("#dashboard-data")).to_be_visible()


def register_and_sign_in(page, url, account):
    page.context.add_init_script("localStorage.setItem('balance.language', 'ru')")
    page.goto(url)
    page.get_by_role("button", name="Зарегистрироваться").click()
    page.get_by_label("Электронная почта").fill(account["email"])
    page.locator("#auth-password").fill(account["password"])
    submit(page, page.get_by_role("button", name="Создать аккаунт"), "POST", "/api/auth/register", 201)
    expect(page.locator("#auth-status")).to_contain_text("Аккаунт создан")
    expect(page.locator("#auth-password")).to_have_value("")
    sign_in(page, account)


def session_fetch(page, path, method="GET", body=None):
    # Keep each login token in its own browser tab.
    return page.evaluate("""async ({path, method, body}) => {
        const {token} = JSON.parse(sessionStorage.getItem("balance.session"));
        const response = await fetch(path, {
            method, headers: {"Content-Type": "application/json", Authorization: "Bearer " + token},
            body: body === null ? undefined : JSON.stringify(body)
        });
        return {status: response.status, data: response.status === 204 ? null : await response.json()};
    }""", {"path": path, "method": method, "body": body})


def expect_totals(page, paid, upcoming):
    expect(page.locator("#paid-total")).to_have_text(f"{paid} ₸")
    expect(page.locator("#upcoming-total")).to_have_text(f"{upcoming} ₸")


def expect_empty(page):
    expect(page.locator("#subscriptions-empty")).to_be_visible()
    expect(page.locator("#payments-empty")).to_be_visible()
    expect(page.locator("#subscription-list tr")).to_have_count(0)
    expect(page.locator("#payment-list tr")).to_have_count(0)
    expect_totals(page, "0", "0")


def expect_receipt(page, period, paid_on, name, category, amount):
    row = page.locator("#payment-list tr").filter(has=page.locator(f'time[datetime="{period}"]'))
    expect(row).to_be_visible()
    expect(row.locator("time").first).to_have_attribute("datetime", paid_on)
    expect(row.locator("time").last).to_have_attribute("datetime", period)
    expect(row.locator(".record-name")).to_have_text(name)
    expect(row.locator(".record-category")).to_have_text(category)
    expect(row.locator(".row-amount")).to_have_text(f"{amount} ₸")


def expect_mobile_width(page):
    assert page.evaluate("document.documentElement.scrollWidth <= innerWidth")


def add_subscription(page, name, cost, due, **options):
    result = session_fetch(page, SUBSCRIPTIONS, "POST", {
        "name": name, "category": "Подписки", "monthly_cost": cost, "next_payment_date": due, **options,
    })
    assert result["status"] == 201
    return result["data"]["id"]


@pytest.fixture
def dashboard(browser, scenario_server, credentials):
    with browser.new_context(viewport={"width": 390, "height": 844}, reduced_motion="reduce") as context:
        page = context.new_page()
        page.set_default_timeout(5000)
        register_and_sign_in(page, scenario_server.url, credentials())
        yield page


def paid_subscription(page, name, price, due="2026-11-30", **options):
    item = add_subscription(page, name, price, due, **options)
    result = session_fetch(page, f"{SUBSCRIPTIONS}/{item}/payments", "POST", {"scheduled_for": due})
    assert result["status"] == 201
    return result["data"]


def test_hours_from_actual_receipts_at_phone_width(dashboard):
    page = dashboard
    paid_subscription(page, "Киноклуб", "2190")
    paid_subscription(page, "Музыка", "1490")
    page.reload()
    expect(page.locator("#paid-total")).to_have_text("3 680 ₸")
    rate = page.locator("#hourly-rate")
    expect(rate).to_have_value("1 840")
    page.get_by_role("button", name="Показать в часах").click()
    expect(page.locator("#hours-total")).to_have_text("2 ч работы")
    cinema = page.locator("#hours-list li").filter(has_text="Киноклуб")
    expect(cinema).to_contain_text("1 ч 11 мин")
    expect(page.locator("#hours-list li").filter(has_text="Музыка")).to_contain_text("49 мин")
    for element in (page.locator("#paid-total"), rate, page.locator("#hours-total"), cinema):
        expect(element).to_be_in_viewport(ratio=1)
    wide, narrow = sorted(page.locator("#hours-bar > .hours-segment").evaluate_all(
        "parts => parts.map(part => part.getBoundingClientRect().width)"
    ), reverse=True)
    assert wide / narrow == pytest.approx(2190 / 1490, rel=0.015)
    rate.fill("0")
    rate.press("Enter")
    expect(page.locator("#rate-error")).to_be_visible()
    expect(page.locator("#hours-result")).to_be_hidden()
    # 17.52 + 11.92 minutes round to 29 as a total, but 30 per row.
    rate.fill("7500")
    rate.press("Enter")
    expect(page.locator("#hours-total")).to_have_text("29 мин работы")
    page.reload()
    expect(rate).to_have_value("1 840")


def test_rewind_includes_paid_day_not_scheduled_day(dashboard):
    page = dashboard
    paid_subscription(page, "Киноклуб", "2190")
    paid_subscription(page, "Музыка", "1490")
    page.reload()
    page.locator("#rewind-toggle").click()
    day = page.locator("#rewind-day")
    expect(day).to_have_attribute("max", "12")
    day.press("End")
    day.press("ArrowLeft")
    expect(day).to_have_value("11")
    expect(page.locator("#rewind-total")).to_have_text("0 ₸")
    day.press("ArrowRight")
    expect(page.locator("#rewind-total")).to_have_text("3 680 ₸")


def test_reconciliation_ambiguous_exact_unique_and_read_only(dashboard):
    page = dashboard
    for name, price in (("Киноклуб", "2190"), ("Школа", "2190"), ("Музыка", "1490.01")):
        paid_subscription(page, name, price)
    page.reload()
    before = session_fetch(page, "/api/payments")
    page.locator("#reconcile-toggle").click()
    page.locator("#reconcile-text").fill(
        "12.12.2026 2 190,00\n2026-12-12 1490.01\n12.12.2026 1490,01\n30.11.2026 2190\n12.12.2026 1490"
    )
    page.locator("#reconcile-submit").click()
    results = page.locator("#reconcile-results > li")
    expect(results).to_have_count(5)
    for name in ("Киноклуб", "Школа"):
        expect(results.first).to_contain_text(name)
    results.first.get_by_role("button").filter(has_text="Киноклуб").click()
    expect(results.first).to_contain_text("Найдена квитанция")
    expect(results.first).to_contain_text("Киноклуб")
    expect(results.first).not_to_contain_text("Школа")
    expect(results.nth(1)).to_contain_text("Найдена квитанция")
    expect(results.nth(1)).to_contain_text("Музыка")
    for index in range(2, 5):
        expect(results.nth(index)).to_contain_text("Нет совпадения")
    assert session_fetch(page, "/api/payments") == before


def test_batch_recovers_lost_response_and_retries_only_unwritten_item(dashboard):
    page = dashboard
    items = [add_subscription(page, name, price, "2026-12-11")
             for name, price in (("Кино", "320"), ("Учёба", "400"), ("Газета", "50.25"))]
    page.reload()
    page.locator("#batch-toggle").click()
    for item in items:
        page.locator(f"#batch-{item}").check()
    page.locator("#batch-review").click()
    review = page.locator("#balance-dialog-content")
    for text in ("11.12.2026", "320 ₸", "400 ₸", "50,25 ₸"):
        expect(review).to_contain_text(text)
    paths = [f"{SUBSCRIPTIONS}/{item}/payments" for item in items]
    attempts = []

    def interrupt_once(route):
        path = route.request.url.removeprefix(page.url.rstrip("/"))
        attempts.append((path, route.request.post_data_json))
        if path == paths[1]:
            # The server commits, but the browser never receives a response.
            assert route.fetch().status == 201
            route.abort()
        elif path == paths[2] and sum(p == path for p, _ in attempts) == 1:
            route.abort()
        else:
            route.continue_()

    page.route("**/api/subscriptions/*/payments", interrupt_once)
    page.locator("#batch-confirm").click()
    results = page.locator("#batch-results > li")
    expect(results).to_have_count(3)
    for item, status in zip(items, ("Платёж записан", "Квитанция найдена", "Не записан")):
        expect(page.locator(f"#batch-results > li[data-subscription-id='{item}']")).to_contain_text(status)
    assert len(session_fetch(page, "/api/payments")["data"]) == 2
    assert dict(attempts) == {
        path: {"scheduled_for": "2026-12-11", "expected_amount": price}
        for path, price in zip(paths, ("320.00", "400.00", "50.25"))
    }
    page.locator("#batch-retry").click()
    expect(page.locator("#batch-retry")).to_be_hidden()
    expect(page.locator("#paid-total")).to_have_text("770,25 ₸")
    assert len(attempts) == 4 and attempts[-1][0] == paths[2]
    assert sorted(r["subscription_id"] for r in session_fetch(page, "/api/payments")["data"]) == items


def test_batch_checks_history_before_retry_after_two_lost_responses(dashboard):
    page = dashboard
    items = [add_subscription(page, name, "100", "2026-12-15") for name in ("Кино", "Музыка")]
    page.reload()
    page.locator("#batch-toggle").click()
    for item in items:
        page.locator(f"#batch-{item}").check()
    page.locator("#batch-review").click()
    writes = []

    def interrupt(route):
        writes.append(route.request.url)
        if len(writes) == 1:
            assert route.fetch().status == 201
        route.abort()

    page.route("**/api/subscriptions/*/payments", interrupt)
    page.route("**/api/payments", lambda route: route.abort(), times=1)
    page.locator("#batch-confirm").click()
    expect(page.locator("#batch-results > li")).to_have_count(2)
    expect(page.locator("#batch-retry")).to_be_hidden()
    page.locator("#batch-recheck").click()
    expect(page.locator("#batch-results > li").first).to_contain_text("Квитанция найдена")
    expect(page.locator("#batch-retry")).to_be_visible()
    assert len(writes) == 2
    page.unroute("**/api/subscriptions/*/payments")
    with page.expect_request(f"**/api/subscriptions/{items[1]}/payments"):
        page.locator("#batch-retry").click()
    expect(page.locator("#paid-total")).to_have_text("200 ₸")
    expect(page.locator("#batch-retry")).to_be_hidden()


@pytest.fixture
def owner_tabs(browser, scenario_server, credentials):
    with browser.new_context() as context:
        context.set_default_timeout(7000)
        owner = credentials()
        first, second = context.new_page(), context.new_page()
        register_and_sign_in(first, scenario_server.url, owner)
        item = add_subscription(first, "Музыка", "10", "2026-12-15")
        first.reload()
        second.goto(scenario_server.url)
        sign_in(second, owner)
        yield first, second, item


def test_batch_replay_shows_actual_receipt_amount_from_other_tab(owner_tabs):
    first, second, item = owner_tabs
    path = f"{SUBSCRIPTIONS}/{item}"
    first.locator("#batch-toggle").click()
    first.locator(f"#batch-{item}").check()
    first.locator("#batch-review").click()
    expect(first.locator("#batch-preview")).to_contain_text("10 ₸")
    second.locator(f"#subscription-edit-{item}").click()
    second.locator("#subscription-cost").fill("12,50")
    submit(second, second.locator("#dialog-submit"), "PATCH", path, 200)
    expect(second.locator("#upcoming-total")).to_have_text("12,50 ₸")
    second.locator(f"#subscription-pay-{item}").click()
    submit(second, second.locator("#dialog-submit"), "POST", f"{path}/payments", 201)
    expect(first.locator("#paid-total")).to_have_text("12,50 ₸")
    replay = submit(first, first.locator("#batch-confirm"), "POST", f"{path}/payments", 200)
    assert replay.request.post_data_json["expected_amount"] == "10.00"
    expect(first.locator("#batch-results .tool-money")).to_have_text("12,50 ₸")
    expect(first.locator("#payment-list tr")).to_have_count(1)


def test_void_in_another_tab_clears_stale_confirmation(owner_tabs):
    first, second, item = owner_tabs
    first.locator(f"#subscription-pay-{item}").click()
    paid = submit(first, first.locator("#dialog-submit"), "POST", f"{SUBSCRIPTIONS}/{item}/payments", 201)
    receipt = paid.json()["id"]
    expect(first.locator("#dashboard-status")).to_contain_text("Платёж записан")
    second.locator(f"#void-payment-{receipt}").click()
    submit(second, second.locator("#void-confirm"), "POST", f"/api/payments/{receipt}/void", 200)
    expect(first.locator("#payment-list")).to_contain_text("Аннулир")
    expect_totals(first, "0", "10")
    expect(first.locator("#dashboard-status:visible")).not_to_contain_text("Платёж записан")


def test_escape_during_batch_refreshes_committed_receipts(dashboard):
    page = dashboard
    first = add_subscription(page, "Музыка", "10", "2026-12-14")
    second = add_subscription(page, "Кино", "15", "2026-12-15")
    page.reload()
    page.locator("#batch-toggle").click()
    for item in (first, second):
        page.locator(f"#batch-{item}").check()
    page.locator("#batch-review").click()

    def delay_response(route):
        response = route.fetch()
        assert response.status == 201
        page.keyboard.press("Escape")
        route.fulfill(response=response)

    page.route(f"**/api/subscriptions/{second}/payments", delay_response)
    page.locator("#batch-confirm").click()
    expect(page.locator("#balance-dialog")).to_be_hidden()
    expect_totals(page, "25", "0")
    expect(page.locator("#payment-list tr")).to_have_count(2)


def test_tabs_refresh_with_their_own_account_and_keep_unsaved_input(browser, scenario_server, credentials):
    with browser.new_context(viewport={"width": 1366, "height": 900}) as context:
        owner = credentials()
        writer, reader, other = (context.new_page() for _ in range(3))
        context.set_default_timeout(7000)
        register_and_sign_in(writer, scenario_server.url, owner)
        item = add_subscription(writer, "Открытый курс", "200", "2026-12-13")
        writer.reload()
        reader.goto(scenario_server.url)
        sign_in(reader, owner)
        register_and_sign_in(other, scenario_server.url, credentials())
        other_item = add_subscription(other, "Другой курс", "100", "2026-12-13")
        other.reload()
        expect_totals(other, "0", "100")
        reader.locator(f"#subscription-edit-{item}").click()
        reader.locator("#subscription-name").fill("Черновик")
        writer.locator(f"#subscription-pay-{item}").click()
        with other.expect_response(lambda r: r.url.endswith("/api/summary") and r.request.method == "GET") as own:
            submit(writer, writer.locator("#dialog-submit"), "POST", f"{SUBSCRIPTIONS}/{item}/payments", 201)
        assert own.value.status == 200
        assert own.value.json()["paid_this_month"] == "0.00"
        expect(reader.locator("#paid-total")).to_have_text("200 ₸")
        expect(reader.locator("#subscription-name")).to_have_value("Черновик")
        expect(reader.locator("#action-dialog")).to_be_visible()
        expect(other.locator(f"#subscription-row-{other_item}")).to_contain_text("Другой курс")
        expect(other.locator("#subscription-list")).not_to_contain_text("Открытый курс")
        expect(other.locator("#payment-list tr")).to_have_count(0)
        expect_totals(other, "0", "100")


def test_two_tabs_cannot_void_same_receipt_twice(browser, scenario_server, credentials):
    with browser.new_context() as context:
        context.set_default_timeout(7000)
        owner = credentials()
        first, second = context.new_page(), context.new_page()
        register_and_sign_in(first, scenario_server.url, owner)
        receipt = paid_subscription(first, "Кино", "245", "2026-12-15")
        first.reload()
        second.goto(scenario_server.url)
        sign_in(second, owner)
        void_path = f"/api/payments/{receipt['id']}/void"
        for tab in (first, second):
            tab.locator(f"#void-payment-{receipt['id']}").click()
            expect(tab.locator("#void-confirm")).to_be_visible()
        submit(first, first.locator("#void-confirm"), "POST", void_path, 200)
        submit(second, second.locator("#void-confirm"), "POST", void_path, 409)
        for tab in (first, second):
            expect_totals(tab, "0", "245")
            expect(tab.locator("#payment-list tr")).to_have_count(1)
            expect(tab.locator("#payment-list")).to_contain_text("Аннулир")


def test_card_migration_and_trial_end_after_first_payment(dashboard):
    page = dashboard
    trial = add_subscription(page, "Музыка", "1490", "2026-12-14", is_trial=True, payment_source="Основная")
    second = add_subscription(page, "Кино", "10", "2026-12-17", payment_source="Основная")
    third = add_subscription(page, "Учёба", "20", "2026-12-17", payment_source="Третья")
    page.reload()
    expect(page.locator(f"#trial-{trial}")).to_contain_text("2 дня")
    row = page.locator(f"#subscription-row-{trial}")
    expect(row).to_contain_text("14.12.2026")
    expect(row).to_contain_text("1 490 ₸")
    page.locator("#move-toggle").click()
    page.locator("#move-from").select_option(label="Основная")
    page.locator("#move-to").fill("Резервная")
    expect(page.locator(f"#move-{third}")).to_have_count(0)
    expect(page.locator("#move-count")).to_contain_text("2")
    submit(page, page.locator(f"#move-{trial}"), "PATCH", f"{SUBSCRIPTIONS}/{trial}", 200)
    expect(page.locator("#move-count")).to_contain_text("1")
    expect(page.locator(f"#move-{second}")).to_be_visible()
    page.keyboard.press("Escape")
    page.locator(f"#subscription-pay-{trial}").click()
    submit(page, page.locator("#dialog-submit"), "POST", f"{SUBSCRIPTIONS}/{trial}/payments", 201)
    expect(page.locator("#paid-total")).to_have_text("1 490 ₸")
    page.reload()
    expect(row).to_contain_text("14.01.2027")
    expect(page.locator(f"#trial-{trial}")).to_have_count(0)
    assert session_fetch(page, f"{SUBSCRIPTIONS}/{trial}")["data"]["payment_source"] == "Резервная"


def test_archive_restore_and_void_keep_history_but_leave_active_reports(dashboard):
    page = dashboard
    old = paid_subscription(page, "Музыка", "100", "2026-10-30")
    item = old["subscription_id"]
    path = f"{SUBSCRIPTIONS}/{item}"
    assert session_fetch(page, path, "PATCH", {"monthly_cost": "200"})["status"] == 200
    payment = session_fetch(page, f"{path}/payments", "POST", {"scheduled_for": "2026-11-30"})["data"]
    assert session_fetch(page, path, "DELETE")["status"] == 204
    page.reload()
    expect_totals(page, "300", "0")
    page.locator("#archive-toggle").click()
    page.locator(f"#restore-{item}").click()
    page.locator("#restore-date").fill("2026-12-30")
    submit(page, page.locator("#restore-submit"), "POST", f"{path}/restore", 200)
    expect_totals(page, "300", "200")
    page.keyboard.press("Escape")
    receipt = payment["id"]
    page.locator(f"#void-payment-{receipt}").click()
    submit(page, page.locator("#void-confirm"), "POST", f"/api/payments/{receipt}/void", 200)
    expect_totals(page, "100", "0")
    page.keyboard.press("Escape")
    expect(page.locator(f"#payment-{receipt}")).to_contain_text("200 ₸")
    expect(page.locator(f"#payment-{receipt}")).to_contain_text("Аннулир")
    expect(page.locator(f"#subscription-row-{item}")).to_contain_text("30.11.2026")
    page.locator(f"#subscription-details-{item}").click()
    expect(page.locator("#price-history")).not_to_contain_text("+100 ₸")
    page.keyboard.press("Escape")
    page.locator("#reconcile-toggle").click()
    page.locator("#reconcile-text").fill("12.12.2026 200")
    page.locator("#reconcile-submit").click()
    expect(page.locator("#reconcile-results > li")).to_contain_text("Нет совпадения")


def test_local_auto_manual_and_missing_logos_at_320px(dashboard):
    page = dashboard
    page.set_viewport_size({"width": 320, "height": 800})
    cinema = add_subscription(page, "Киноклуб", "2190", "2026-12-20")
    for name, date_value in (("Spotify Premium", "2026-12-14"), ("Моя музыка", "2026-12-15")):
        page.locator("#add-subscription").click()
        page.locator("#subscription-name").fill(name)
        page.locator("#subscription-category").fill("Аудио")
        page.locator("#subscription-cost").fill("1490")
        page.locator("#subscription-date").fill(date_value)
        page.locator("#subscription-options").click()
        if name == "Моя музыка":
            page.locator("#subscription-brand").select_option("spotify")
        expect(page.locator("#brand-preview img[data-brand=spotify]")).to_be_visible()
        saved = submit(page, page.locator("#dialog-submit"), "POST", SUBSCRIPTIONS, 201)
        assert saved.json()["brand_key"] == "spotify"
        expect(page.locator("#action-dialog")).to_be_hidden()
    page.reload()
    mark = "img[data-brand=spotify]"
    expect(page.locator(f"#next-payment-name {mark}")).to_be_visible()
    expect(page.locator(f"#subscription-row-{cinema} .brand-fallback")).to_be_visible()
    for name in ("Spotify Premium", "Моя музыка"):
        row = page.locator("#subscription-list tr").filter(has_text=name)
        expect(row.locator(mark)).to_be_visible()
        assert row.locator(mark).evaluate("img => img.naturalWidth > 0 && new URL(img.src).origin === location.origin")
        assert row.locator(".record-name").evaluate("el => el.scrollWidth <= el.clientWidth")
    page.get_by_role("button", name="Записать платёж «Моя музыка»").click()
    expect(page.locator(f"#action-dialog {mark}")).to_be_visible()
    expect_mobile_width(page)
    page.keyboard.press("Escape")
    icon = page.locator(f"#next-payment-name {mark}").evaluate("img => img.src")
    page.route(icon, lambda route: route.abort())
    page.reload()
    expect(page.locator("#next-payment-name .brand-fallback")).to_be_visible()
    expect(page.locator("#next-payment-name")).to_contain_text("Spotify Premium")


def test_subscription_columns_keep_dates_and_amounts_readable(dashboard):
    page = dashboard
    add_subscription(page, "Spotify Premium", "1490", "2026-12-14", payment_source="Основная", is_trial=True)
    add_subscription(page, "Киноклуб", "2190", "2026-12-17")
    page.reload()
    expect(page.locator("#subscription-list tr")).to_have_count(2)
    page.evaluate("document.fonts.ready")
    for width in (1366, 1170, 1021, 741):
        page.set_viewport_size({"width": width, "height": 844})
        assert page.evaluate("document.documentElement.scrollWidth === innerWidth"), width
        cells = page.locator("#subscription-list time, #subscription-list .row-amount")
        assert cells.evaluate_all("nodes => nodes.every(node => node.getClientRects().length === 1)"), width
        assert page.locator(".subscription-details-button").first.evaluate(
            "button => button.scrollWidth <= button.clientWidth && button.clientHeight <= 44"
        ), width


def test_presentation_masks_visible_text_tooltips_and_accessible_names(dashboard):
    page = dashboard
    receipt = paid_subscription(page, "Тайный курс", "2190", category="Приватное", payment_source="Секретная",
                                brand_mode="manual", brand_key="spotify")
    item = receipt["subscription_id"]
    assert session_fetch(page, f"{SUBSCRIPTIONS}/{item}/renewal", "PUT", {
        "scheduled_for": "2026-12-30", "decision": "keep", "note": "Личная памятка",
    })["status"] == 200
    page.reload()
    expect(page.locator("#payment-list img[data-brand=spotify]")).to_be_visible()
    email = page.locator("#account-email").inner_text()
    page.locator("#hours-toggle").click()
    toggle = page.locator("#presentation-toggle")
    toggle.click()
    expect(toggle).to_have_attribute("aria-pressed", "true")
    expect(page.locator("#paid-total")).to_have_text("2 190 ₸")
    expect(page.locator("#payment-list")).to_contain_text("12.12.2026")

    def check_privacy():
        body = page.locator("body")
        rendered = body.inner_text() + body.aria_snapshot() + body.evaluate("""node =>
            [...node.querySelectorAll('[title], [aria-label], input, textarea')]
                .filter(el => el.getClientRects().length)
                .map(el => [el.title, el.ariaLabel, el.value].join(' ')).join(' ')""")
        for secret in (email, "Тайный курс", "Приватное", "Личная памятка", "Секретная", "Spotify"):
            assert secret.casefold() not in rendered.casefold()
        expect(page.locator("img[data-brand]:visible")).to_have_count(0)

    check_privacy()
    for action in ("details", "pay", "edit", "delete"):
        page.locator(f"#subscription-{action}-{item}").click()
        expect(page.get_by_role("dialog")).to_be_visible()
        check_privacy()
        page.keyboard.press("Escape")
    toggle.click()
    expect(page.locator("#account-email")).to_have_text(email)
    expect(page.locator("#payment-list")).to_contain_text("Тайный курс")
    expect(page.locator("#payment-list img[data-brand=spotify]")).to_be_visible()
    page.locator(f"#subscription-details-{item}").click()
    expect(page.locator("#renewal-note")).to_have_value("Личная памятка")


def test_scenario_changes_forecast_without_writing_ledger(browser, scenario_server, credentials):
    with browser.new_context(viewport={"width": 390, "height": 844}, reduced_motion="reduce") as context:
        page = context.new_page()
        register_and_sign_in(page, scenario_server.url, credentials())

        cinema = add_subscription(page, "Киноклуб", "2190", "2026-12-17")
        music = add_subscription(page, "Музыка", "990", "2026-12-31")
        archive = add_subscription(page, "Архив", "3680", "2026-11-17")
        archive_path = f"{SUBSCRIPTIONS}/{archive}"
        assert session_fetch(page, f"{archive_path}/payments", "POST", {"scheduled_for": "2026-11-17"})["status"] == 201
        assert session_fetch(page, archive_path, "DELETE")["status"] == 204

        page.reload()
        expect_totals(page, "3 680", "3 180")
        before_subscriptions = session_fetch(page, SUBSCRIPTIONS)
        before_payments = session_fetch(page, "/api/payments")
        writes = []

        def record_write(request):
            if "/api/" in request.url and request.method in {"POST", "PUT", "PATCH", "DELETE"}:
                writes.append(request.method)

        page.on("request", record_write)
        toggle = page.locator("#scenario-toggle")
        toggle.click(timeout=3000)
        cinema_checkbox = page.locator(f"#scenario-subscription-{cinema}")
        cinema_checkbox.focus()
        cinema_checkbox.press("Space")
        expect(cinema_checkbox).to_be_focused()
        expect(page.locator("#scenario-forecast")).to_contain_text("990 ₸")
        expect(page.locator("#scenario-savings")).to_contain_text("2 190 ₸")
        expect(page.locator("#scenario-annual")).to_contain_text("26 280 ₸")
        expect_totals(page, "3 680", "3 180")
        expect_mobile_width(page)

        page.locator(f"#scenario-subscription-{music}").press("Space")
        expect(page.locator("#scenario-forecast")).to_contain_text("0 ₸")
        expect(page.locator("#scenario-savings")).to_contain_text("3 180 ₸")
        expect(page.locator("#scenario-annual")).to_contain_text("38 160 ₸")
        page.locator("#scenario-reset").click()
        expect(page.locator("#scenario-forecast")).to_contain_text("3 180 ₸")
        toggle.click()
        expect(page.locator("#scenario-forecast")).to_be_hidden()
        assert writes == []
        assert session_fetch(page, SUBSCRIPTIONS) == before_subscriptions
        assert session_fetch(page, "/api/payments") == before_payments


def test_dashboard_explains_same_day_payments_and_persists_budget(browser, scenario_server, credentials):
    with browser.new_context(viewport={"width": 390, "height": 844}) as context:
        page = context.new_page()
        register_and_sign_in(page, scenario_server.url, credentials())
        add_subscription(page, "Киноклуб", "2190", "2026-12-17")
        music = add_subscription(page, "Музыка", "990", "2026-11-17")
        assert session_fetch(page, f"{SUBSCRIPTIONS}/{music}/payments", "POST", {"scheduled_for": "2026-11-17"})["status"] == 201
        page.reload()
        expect_totals(page, "990", "3 180")

        page.locator("#paid-breakdown-toggle").click()
        paid_rows = page.locator("#paid-breakdown-list")
        expect(paid_rows).to_contain_text("990 ₸")
        expect(paid_rows).to_contain_text("Плановая дата 17.11.2026")
        expect(paid_rows).to_contain_text("Оплачено 12.12.2026")
        page.keyboard.press("Escape")
        expect(paid_rows).to_be_hidden()

        page.locator("#calendar-toggle").click()
        day = page.locator("#calendar-day-2026-12-17")
        expect(day).to_contain_text("3 180 ₸")
        day.press("Space")
        day_list = page.locator("#calendar-day-list")
        expect(day_list).to_contain_text("Киноклуб")
        expect(day_list).to_contain_text("Музыка")
        page.keyboard.press("Escape")

        page.locator("#budget-toggle").click()
        expect(page.locator("#budget-month")).to_have_value("2026-12")
        budget_amount = page.locator("#budget-amount")
        budget_amount.fill("4169,99")
        submit(page, page.locator("#budget-save"), "PUT", "/api/limits/2026-12", 200)
        expect(page.locator("#budget-remaining")).to_have_text("0,01 ₸")
        expect(page.locator("#balance-dialog-content")).to_contain_text("Превышение")

        budget_amount.fill("4500")
        submit(page, page.locator("#budget-save"), "PUT", "/api/limits/2026-12", 200)
        expect(page.locator("#budget-remaining")).to_contain_text("330 ₸")
        scenario_server.restart()
        page.reload()
        expect_totals(page, "990", "3 180")
        page.locator("#budget-toggle").click()
        expect(page.locator("#budget-remaining")).to_contain_text("330 ₸")


def test_subscription_usage_receipt_prices_and_comparison(browser, scenario_server, credentials):
    with browser.new_context(viewport={"width": 390, "height": 844}) as context:
        page = context.new_page()
        register_and_sign_in(page, scenario_server.url, credentials())
        cinema = add_subscription(page, "Киноклуб", "2190", "2026-12-17")
        music = add_subscription(page, "Музыка", "990", "2026-10-17")
        music_path = f"{SUBSCRIPTIONS}/{music}"
        assert session_fetch(page, f"{music_path}/payments", "POST", {"scheduled_for": "2026-10-17"})["status"] == 201
        assert session_fetch(page, music_path, "PATCH", {"monthly_cost": "1290"})["status"] == 200
        assert session_fetch(page, f"{music_path}/payments", "POST", {"scheduled_for": "2026-11-17"})["status"] == 201
        # A later edit without a receipt must not affect the price-history calculation.
        assert session_fetch(page, music_path, "PATCH", {"monthly_cost": "1490"})["status"] == 200
        page.reload()
        expect_totals(page, "2 280", "3 680")

        cinema_details = page.locator(f"#subscription-details-{cinema}")
        cinema_details.click()
        expect(page.locator("#usage-cost")).to_contain_text("Пока без использований")
        page.locator("#usage-count").fill("3")
        submit(page, page.locator("#usage-save"), "PUT", f"{SUBSCRIPTIONS}/{cinema}/usage", 200)
        expect(page.locator("#usage-cost")).to_contain_text("730 ₸")
        page.reload()
        cinema_details.click()
        expect(page.locator("#usage-count")).to_have_value("3")
        expect(page.locator("#usage-cost")).to_contain_text("730 ₸")
        page.keyboard.press("Escape")

        page.locator(f"#subscription-details-{music}").click()
        prices = page.locator("#price-history")
        expect(prices).to_contain_text("+300 ₸")
        expect(prices).to_contain_text("+3 600 ₸")
        page.keyboard.press("Escape")

        page.locator("#compare-toggle").click()
        cinema_choice = page.locator(f"#compare-subscription-{cinema}")
        music_choice = page.locator(f"#compare-subscription-{music}")
        cinema_choice.check()
        music_choice.check()
        expect(page.locator("#compare-total")).to_contain_text("3 680 ₸")
        comparison = page.locator("#compare-result")
        expect(comparison).to_contain_text("730 ₸")
        expect(comparison).to_contain_text("Музыка")
        music_choice.uncheck()
        expect(page.locator("#compare-total")).to_contain_text("2 190 ₸")
        expect(comparison).not_to_contain_text("Музыка")
        expect_mobile_width(page)


def test_shared_price_renewal_and_overdue_periods_in_browser(browser, scenario_server, credentials):
    with browser.new_context(viewport={"width": 390, "height": 844}) as context:
        page = context.new_page()
        register_and_sign_in(page, scenario_server.url, credentials())
        shared = add_subscription(page, "Совместная", "3000", "2026-12-17")
        late = add_subscription(page, "Просроченная", "90", "2026-01-31")
        page.reload()
        expect_totals(page, "0", "3 000")

        editor = page.locator("#action-dialog")
        page.get_by_role("button", name="Редактировать «Совместная»").click()
        editor.locator("#subscription-options").click()
        editor.locator("#subscription-share").fill("750")
        editor.locator("#subscription-review-days").fill("5")
        shared_path = f"{SUBSCRIPTIONS}/{shared}"
        submit(page, editor.get_by_role("button", name="Сохранить изменения"), "PATCH", shared_path, 200)
        expect(editor).to_be_hidden()
        # The breakdown renders once from the loaded snapshot, so wait for the reload.
        expect(page.locator("#dashboard-data")).not_to_have_attribute("aria-busy", "true")

        page.locator("#upcoming-breakdown-toggle").click()
        upcoming = page.locator("#upcoming-breakdown-list")
        expect(upcoming).to_contain_text("Общий платёж 3 000 ₸")
        expect(upcoming).to_contain_text("Моя доля 750 ₸")
        page.keyboard.press("Escape")

        shared_details = page.locator(f"#subscription-details-{shared}")
        shared_details.click()
        page.locator("#renewal-date").fill("2026-12-16")
        page.locator("#renewal-note").fill("Проверить каталог")
        submit(page, page.locator("#renewal-later"), "PUT", f"{shared_path}/renewal", 200)
        page.reload()
        shared_details.click()
        expect(page.locator("#renewal-date")).to_have_value("16.12.2026")
        expect(page.locator("#renewal-note")).to_have_value("Проверить каталог")
        page.keyboard.press("Escape")

        page.get_by_role("button", name="Записать платёж «Совместная»").click()
        expect(editor).to_contain_text("Общий платёж 3 000 ₸")
        expect(editor).to_contain_text("Моя доля 750 ₸")
        payment = submit(page, editor.get_by_role("button", name="Записать платёж"), "POST", f"{shared_path}/payments", 201)
        assert payment.json()["amount"] == "3000.00"
        expect_totals(page, "3 000", "0")
        shared_details.click()
        expect(page.locator("#renewal-note")).to_have_value("")
        page.keyboard.press("Escape")

        page.locator(f"#subscription-details-{late}").click()
        dates = page.locator("#overdue-dates li")
        expect(dates).to_have_count(11)
        expect(dates.nth(0)).to_have_text("31.01.2026")
        expect(dates.nth(1)).to_have_text("28.02.2026")
        expect(dates.nth(2)).to_have_text("31.03.2026")


def test_subscription_lifecycle_across_browser_sessions_and_restart(browser, server, credentials):
    owner_account = credentials()
    today = date.today().isoformat()
    with browser.new_context(viewport={"width": 1280, "height": 800}) as owner_context, browser.new_context() as other_context:
        page = owner_context.new_page()
        register_and_sign_in(page, server.url, owner_account)
        expect_empty(page)
        dialog = page.get_by_role("dialog")
        add = page.get_by_role("button", name="Добавить подписку", exact=True)
        add.click()
        expect(dialog).to_have_accessible_name("Новая подписка")
        dialog.get_by_label("Название").fill(NAME)
        dialog.get_by_label("Категория").fill("Кино")
        dialog.get_by_label("Месячная стоимость").fill("0")
        dialog.get_by_label("Дата ближайшего платежа").fill(today)
        dialog.get_by_role("button", name="Сохранить").click()
        expect(dialog.locator("#dialog-error")).to_contain_text("больше нуля")
        dialog.get_by_label("Месячная стоимость").fill("12,10")
        owner_context.set_offline(True)
        try:
            dialog.get_by_role("button", name="Сохранить").click()
            expect(dialog.locator("#dialog-error")).to_contain_text("Нет связи с сервером")
        finally:
            owner_context.set_offline(False)
        created = submit(page, dialog.get_by_role("button", name="Сохранить"), "POST", SUBSCRIPTIONS, 201)
        path = f"{SUBSCRIPTIONS}/{created.json()['id']}"
        pay_path = path + "/payments"
        expect(page.locator("#dashboard-status")).to_contain_text("добавлена")
        row = page.locator("#subscription-list tr")
        expect(row.locator(".record-name")).to_have_text(NAME)
        expect(row.locator(".record-category")).to_have_text("Кино")
        expect(row.locator(".row-amount")).to_have_text("12,10 ₸")
        expect(row.locator("time")).to_have_attribute("datetime", today)
        expect_totals(page, "0", "12,10")

        row.get_by_role("button", name=f"Редактировать «{NAME}»").click()
        dialog.get_by_label("Дата ближайшего платежа").fill(JANUARY)
        patched = submit(page, dialog.get_by_role("button", name="Сохранить изменения"), "PATCH", path, 200)
        assert patched.request.post_data_json == {"next_payment_date": JANUARY}
        expect(row.get_by_text("Просрочено")).to_be_visible()
        expect(row.locator("time")).to_have_attribute("datetime", JANUARY)
        expect_totals(page, "0", "0")
        row.get_by_role("button", name=f"Записать платёж «{NAME}»").click()
        first = submit(page, dialog.get_by_role("button", name="Записать платёж"), "POST", pay_path, 201)
        expect(page.locator("#dashboard-status")).to_contain_text("Платёж записан")
        payload = first.request.post_data_json
        assert payload == {"scheduled_for": JANUARY, "expected_amount": "12.10"}
        assert session_fetch(page, pay_path, "POST", payload) == {"status": 200, "data": first.json()}

        # Observe loading before releasing this real summary request to Uvicorn.
        def check_loading(route):
            expect(page.locator("#loading")).to_be_visible()
            route.continue_()

        page.route("**/api/summary", check_loading, times=1)
        page.reload()
        expect(row.locator("time")).to_have_attribute("datetime", FEBRUARY)
        expect(page.locator("#payment-list tr")).to_have_count(1)
        expect_receipt(page, JANUARY, today, NAME, "Кино", "12,10")
        expect_totals(page, "12,10", "0")

        other = other_context.new_page()
        register_and_sign_in(other, server.url, credentials())
        expect_empty(other)
        denied = session_fetch(other, path, "PATCH", {"name": "Чужая запись"})
        assert denied["status"] == 404

        # Leave February's price confirmation open while another tab edits it.
        row.get_by_role("button", name=f"Записать платёж «{NAME}»").click()
        expect(dialog.locator("#dialog-description")).to_contain_text("12,10 ₸")
        editor = owner_context.new_page()
        editor.goto(server.url)
        sign_in(editor, owner_account)
        editor.get_by_role("button", name=f"Редактировать «{NAME}»").click()
        edit = editor.get_by_role("dialog")
        edit.get_by_label("Название").fill(NEW_NAME)
        edit.get_by_label("Категория").fill("Учёба")
        edit.get_by_label("Месячная стоимость").fill("17,35")
        patched = submit(editor, edit.get_by_role("button", name="Сохранить изменения"), "PATCH", path, 200)
        assert patched.request.post_data_json == {"name": NEW_NAME, "category": "Учёба", "monthly_cost": "17.35"}
        expect(editor.locator("#dashboard-status")).to_contain_text("сохранены")
        editor.close()
        submit(page, dialog.get_by_role("button", name="Записать платёж"), "POST", pay_path, 409)
        expect(page.locator("#dashboard-status")).to_contain_text("Стоимость подписки изменилась.")
        expect(row.locator("time")).to_have_attribute("datetime", FEBRUARY)
        expect(row.locator(".row-amount")).to_have_text("17,35 ₸")
        expect(page.locator("#payment-list tr")).to_have_count(1)
        expect_totals(page, "12,10", "0")

        page.set_viewport_size({"width": 375, "height": 740})
        expect_mobile_width(page)
        pay = row.get_by_role("button", name=f"Записать платёж «{NEW_NAME}»")
        pay.click()
        expect(dialog).to_have_accessible_name("Записать платёж")
        expect(dialog.get_by_role("button", name="Отмена")).to_be_focused()
        expect(dialog.get_by_role("button", name="Записать платёж")).to_be_in_viewport()
        expect_mobile_width(page)
        page.keyboard.press("Escape")
        expect(dialog).to_be_hidden()
        expect(pay).to_be_focused()
        pay.click()
        expect(dialog.locator("#dialog-description")).to_contain_text("17,35 ₸")
        submit(page, dialog.get_by_role("button", name="Записать платёж"), "POST", pay_path, 201)
        expect(row.locator("time")).to_have_attribute("datetime", MARCH)
        expect_totals(page, "29,45", "0")

        server.restart()
        page.reload()
        expect(row.locator(".record-name")).to_have_text(NEW_NAME)
        expect(row.locator("time")).to_have_attribute("datetime", MARCH)
        expect(page.locator("#payment-list tr")).to_have_count(2)
        expect_receipt(page, JANUARY, today, NAME, "Кино", "12,10")
        expect_receipt(page, FEBRUARY, today, NEW_NAME, "Учёба", "17,35")
        expect_totals(page, "29,45", "0")
        expect_mobile_width(page)

        row.get_by_role("button", name=f"Редактировать «{NEW_NAME}»").click()
        dialog.get_by_label("Дата ближайшего платежа").fill(today)
        submit(page, dialog.get_by_role("button", name="Сохранить изменения"), "PATCH", path, 200)
        expect_totals(page, "29,45", "17,35")
        row.get_by_role("button", name=f"Удалить «{NEW_NAME}»").click()
        submit(page, dialog.get_by_role("button", name="Удалить подписку"), "DELETE", path, 204)
        expect(page.locator("#dashboard-status")).to_contain_text("удалена")
        page.reload()
        expect(page.locator("#subscriptions-empty")).to_be_visible()
        expect(row).to_have_count(0)
        expect(page.locator("#payment-list tr")).to_have_count(2)
        expect_receipt(page, JANUARY, today, NAME, "Кино", "12,10")
        expect_receipt(page, FEBRUARY, today, NEW_NAME, "Учёба", "17,35")
        expect_totals(page, "29,45", "0")
        page.get_by_role("button", name="Выйти").click()
        expect(page.locator("#auth-status")).to_contain_text("Вы вышли из аккаунта")
        page.reload()
        expect(page.locator("#landing-view")).to_be_visible()



def test_language_switch_persists(browser, scenario_server):
    with browser.new_context(viewport={"width": 375, "height": 800}) as context:
        page = context.new_page()
        page.goto(scenario_server.url)
        title = page.locator("#landing-login")
        expect(title).to_have_text("Sign in")
        page.get_by_role("button", name="RU", exact=True).click()
        expect(title).to_have_text("Войти")
        page.reload()
        expect(page.locator("html")).to_have_attribute("lang", "ru")
        page.get_by_role("button", name="EN", exact=True).click()
        expect(title).to_have_text("Sign in")
        expect(page.locator("html")).to_have_attribute("lang", "en")
