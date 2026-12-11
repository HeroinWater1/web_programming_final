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
from pathlib import Path
import uvicorn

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

    def __init__(self, port_file):
        self.port_file = port_file
        self.process = None
        self.port = 0

    def start(self):
        self.port_file.unlink(missing_ok=True)
        self.process = subprocess.Popen(
            [sys.executable, "-c", SERVE, str(self.port), str(self.port_file)],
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


@pytest.fixture
def server(client, tmp_path):
    # client verifies the separate PostgreSQL database and migrates it before
    # replacing DATABASE_URL and JWT_SECRET for this process and its children.
    assert os.environ["DATABASE_URL"] == os.environ["TEST_DATABASE_URL"]
    instance = TestServerProcess(tmp_path / "uvicorn.json")
    try:
        instance.start()
        yield instance
    finally:
        instance.stop()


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
    page.get_by_label("Электронная почта").fill(account["email"])
    page.locator("#auth-password").fill(account["password"])
    submit(page, page.get_by_role("button", name="Войти", exact=True), "POST", "/api/auth/login", 200)
    expect(page.locator("#dashboard-data")).to_be_visible()


def register_and_sign_in(page, url, account):
    page.goto(url)
    page.get_by_role("button", name="Зарегистрироваться").click()
    page.get_by_label("Электронная почта").fill(account["email"])
    page.locator("#auth-password").fill(account["password"])
    submit(page, page.get_by_role("button", name="Создать аккаунт"), "POST", "/api/auth/register", 201)
    expect(page.locator("#auth-status")).to_contain_text("Аккаунт создан")
    expect(page.locator("#auth-password")).to_have_value("")
    sign_in(page, account)


def session_fetch(page, path, method, body):
    # Keep each login token in its own browser tab.
    return page.evaluate("""async ({path, method, body}) => {
        const {token} = JSON.parse(sessionStorage.getItem("balance.session"));
        const response = await fetch(path, {
            method, headers: {"Content-Type": "application/json", Authorization: "Bearer " + token},
            body: JSON.stringify(body)
        });
        return {status: response.status, data: await response.json()};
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
        expect(dialog.get_by_role("alert")).to_contain_text("больше нуля")
        dialog.get_by_label("Месячная стоимость").fill("12,10")
        owner_context.set_offline(True)
        try:
            dialog.get_by_role("button", name="Сохранить").click()
            expect(dialog.get_by_role("alert")).to_contain_text("Нет связи с сервером")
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
        expect(page.locator("#dashboard-status")).to_contain_text("Проверьте текущую сумму и дату")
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
        expect(page.get_by_role("heading", name="Вход в аккаунт")).to_be_visible()
