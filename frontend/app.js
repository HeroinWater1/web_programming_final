"use strict";

const byId = (id) => document.getElementById(id);
const authForm = byId("auth-form");
const emailInput = byId("auth-email");
const passwordInput = byId("auth-password");
const dialog = byId("action-dialog");
const dialogForm = byId("dialog-form");
const dialogSubmit = byId("dialog-submit");
const dialogCancel = byId("dialog-cancel");
const subscriptionFields = byId("subscription-fields");
const nameInput = byId("subscription-name");
const categoryInput = byId("subscription-category");
const costInput = byId("subscription-cost");
const dateInput = byId("subscription-date");
const shareInput = byId("subscription-share");
const reviewDaysInput = byId("subscription-review-days");
const optionalFields = byId("subscription-optional-fields");
const addButton = byId("add-subscription");

const sessionKey = "balance.session";
const paymentTimeout = 12_000;
const dashboardTimeout = 12_000;
let session = null;
let dashboardRequest = 0;
let paymentOutcome = null;
let authMode = "login";
let currentAction = null;
const updates = typeof BroadcastChannel === "function" ? new BroadcastChannel("balance.updates") : null;
let pendingRefresh = false;
updates?.addEventListener("message", () => {
    if (!session) return;
    if (!byId("loading").hidden) pendingRefresh = true;
    else void loadDashboard({ announceProgress: false });
});

const dayFormat = new Intl.DateTimeFormat(uiLocale, {
    day: "numeric", month: "long", year: "numeric", timeZone: "UTC",
});
const tableDateFormat = new Intl.DateTimeFormat(uiLocale, {
    day: "2-digit", month: "2-digit", year: "numeric", timeZone: "UTC",
});
const receiptDateFormat = new Intl.DateTimeFormat(uiLocale, { day: "numeric", month: "short", timeZone: "UTC" });
const monthFormat = new Intl.DateTimeFormat(uiLocale, {
    month: "long", year: "numeric", timeZone: "UTC",
});
const currencyOptions = { style: "currency", currency: "KZT", currencyDisplay: "narrowSymbol", useGrouping: "always" };
const wholeTenge = new Intl.NumberFormat(uiLocale, { ...currencyOptions, maximumFractionDigits: 0 });
const fractionalTenge = new Intl.NumberFormat(uiLocale, { ...currencyOptions, minimumFractionDigits: 2 });
const pluralRules = new Intl.PluralRules(uiLocale);

class ApiError extends Error {
    constructor(message, status = 0, field = null) {
        super(message);
        this.status = status;
        this.field = field;
    }
}

const fieldNames = {
    email: tr("Электронная почта"),
    password: tr("Пароль"),
    name: tr("Название"),
    category: tr("Категория"),
    monthly_cost: tr("Месячная стоимость"),
    next_payment_date: tr("Дата ближайшего платежа"),
    scheduled_for: tr("Плановая дата"),
    personal_share: tr("Моя доля"),
    review_days: tr("Дни до проверки продления"),
    payment_source: tr("Карта для оплаты"),
    brand_mode: tr("Логотип"),
};

function errorMessage(detail, status) {
    if (status >= 500) return tr("Сервис временно недоступен. Попробуйте ещё раз.");
    if (typeof detail === "string" && detail) return tr(detail);
    if (Array.isArray(detail)) {
        const names = new Set(detail.map((issue) => fieldNames[issue.loc?.at(-1)]).filter(Boolean));
        return names.size ? tr`Проверьте поля «${[...names].join(english ? "”, “" : "», «")}».` : tr("Проверьте введённые данные.");
    }
    return tr("Не удалось выполнить запрос. Попробуйте ещё раз.");
}

async function api(path, { method = "GET", body, account, signal, balanceDetails = false } = {}) {
    const headers = { Accept: "application/json" };
    if (balanceDetails) headers["X-Balance-Details"] = "1";
    if (body !== undefined) headers["Content-Type"] = "application/json";
    if (account) headers.Authorization = `Bearer ${account.token}`;

    let response;
    try {
        response = await fetch(`/api${path}`, { method, headers, body: JSON.stringify(body), cache: "no-store", signal });
    } catch {
        throw new ApiError(tr("Нет связи с сервером. Попробуйте ещё раз."));
    }

    if (response.ok && method !== "GET" && account) updates?.postMessage("refresh");
    if (response.status === 204) return { status: response.status };
    const data = await response.json().catch(() => null);
    if (!response.ok) {
        const detail = data?.detail;
        const field = Array.isArray(detail) ? detail[0]?.loc?.at(-1) : null;
        throw new ApiError(errorMessage(detail, response.status), response.status, field);
    }
    if (data === null) throw new ApiError(tr("Сервер вернул неожиданный ответ. Попробуйте ещё раз."));
    return { data, status: response.status };
}

function setNotice(id, message = "") {
    const target = byId(id);
    target.hidden = !message;
    target.textContent = message;
}

function announce(id, message = "") {
    byId(id).textContent = message;
}

function formError(form) {
    return byId(form === authForm ? "auth-error" : "dialog-error");
}

function formAnnouncement(form) {
    return form === authForm ? "app-announcement" : "dialog-announcement";
}

function clearFormError(form) {
    const error = formError(form);
    const field = form.querySelector('[aria-invalid="true"]');
    if (field) {
        field.removeAttribute("aria-invalid");
        const descriptions = (field.getAttribute("aria-describedby") || "").split(/\s+/);
        const ids = descriptions.filter((id) => id && id !== error.id).join(" ");
        if (ids) field.setAttribute("aria-describedby", ids);
        else field.removeAttribute("aria-describedby");
    }
    if (!error.hidden) announce(formAnnouncement(form));
    setNotice(error.id);
    (form === dialogForm ? form.querySelector(".dialog-actions") : form.lastElementChild).before(error);
}

function showFormError(form, message, field) {
    const error = formError(form);
    setNotice(error.id, message);
    if (field instanceof HTMLInputElement && !field.matches(":disabled")) {
        field.closest(".field").append(error);
        field.setAttribute("aria-invalid", "true");
        const hint = field.getAttribute("aria-describedby");
        field.setAttribute("aria-describedby", hint ? `${hint} ${error.id}` : error.id);
        if (document.activeElement === field) announce(formAnnouncement(form), message);
        else field.focus();
    } else {
        announce(formAnnouncement(form), message);
    }
}

const inputHints = {
    email: tr("Введите адрес в формате name@example.com."),
    password: tr("Для регистрации нужен пароль от 8 до 128 символов."),
    monthly_cost: tr("Введите сумму в тенге, например 1490,50."),
    next_payment_date: tr("Введите дату ближайшего платежа в формате дд.мм.гггг."),
    personal_share: tr("Введите долю в тенге с точностью до двух знаков после запятой."),
    review_days: tr("Укажите целое число от 1 до 365."),
};

for (const form of [authForm, dialogForm]) {
    // Keep native constraints, but present the first error in the language of the form.
    form.addEventListener("invalid", (event) => {
        event.preventDefault();
        const field = event.target;
        if (field !== form.querySelector("input:invalid")) return;
        if (optionalFields.contains(field)) showSubscriptionOptions(true);
        clearFormError(form);
        const message = field.validity.valueMissing
            ? tr`Заполните поле «${fieldNames[field.name]}».`
            : inputHints[field.name];
        showFormError(form, message || tr("Проверьте значение поля."), field);
    }, true);
    form.addEventListener("input", (event) => {
        const invalidField = form.querySelector('[aria-invalid="true"]');
        if (invalidField && event.target !== invalidField) return;
        if (!formError(form).hidden) clearFormError(form);
    });
}

function setLink(id, href, label = "") {
    const link = byId(id);
    link.textContent = label;
    link.hidden = !href;
    if (href) link.href = href;
    else link.removeAttribute("href");
}

function setDashboardStatus(message = "", { error = false, focus = false, href, label, speak = true } = {}) {
    const feedback = byId("dashboard-feedback");
    feedback.classList.toggle("notice-error", error);
    feedback.hidden = !message;
    setNotice("dashboard-status", message);
    setLink("dashboard-status-link", href, label);
    if (focus && !dialog.open) byId("dashboard-status").focus();
    else if (speak && !dialog.open) announce("app-announcement", message);
}

function readSession() {
    try {
        const saved = JSON.parse(sessionStorage.getItem(sessionKey));
        return typeof saved?.token === "string" && saved.token && typeof saved.email === "string" ? saved : null;
    } catch {
        return null;
    }
}

function saveSession() {
    try {
        if (session) sessionStorage.setItem(sessionKey, JSON.stringify(session));
        else sessionStorage.removeItem(sessionKey);
    } catch {
        // The current session still works if browser storage is unavailable.
    }
}

function setAuthMode(mode) {
    clearFormError(authForm);
    authMode = mode;
    const registering = mode === "register";
    byId("auth-title").textContent = registering ? tr("Создать аккаунт") : tr("Вход в аккаунт");
    byId("auth-question").textContent = registering ? tr("Уже есть аккаунт?") : tr("Нет аккаунта?");
    byId("switch-auth").textContent = registering ? tr("Войти") : tr("Зарегистрироваться");
    byId("sign-in").textContent = registering ? tr("Создать аккаунт") : tr("Войти");
    byId("password-hint").hidden = !registering;
    passwordInput.autocomplete = registering ? "new-password" : "current-password";
    if (registering) {
        passwordInput.minLength = 8;
        passwordInput.setAttribute("aria-describedby", "password-hint");
    } else {
        passwordInput.removeAttribute("minlength");
        passwordInput.removeAttribute("aria-describedby");
    }
    passwordInput.value = "";
    setNotice("auth-status");
}

function setAuthBusy(busy) {
    byId("sign-in").setAttribute("aria-busy", String(busy));
    for (const control of [emailInput, passwordInput, byId("sign-in"), byId("switch-auth")]) {
        control.disabled = busy;
    }
    byId("sign-in").textContent = busy
        ? (authMode === "register" ? tr("Создаём аккаунт…") : tr("Входим…"))
        : (authMode === "register" ? tr("Создать аккаунт") : tr("Войти"));
}

function clearDashboard() {
    latestDashboard = null;
    pendingRefresh = false;
    resetHours();
    paymentOutcome = null;
    clearReceipt();
    clearBalanceTools();
    byId("dashboard-data").hidden = true;
    byId("dashboard-data").removeAttribute("aria-busy");
    byId("loading").hidden = true;
    byId("dashboard-error").hidden = true;
    byId("subscription-list").replaceChildren();
    byId("payment-list").replaceChildren();
    byId("today-label").hidden = true;
    byId("next-payment").hidden = true;
    byId("next-payment-empty").hidden = true;
    byId("next-payment-date").removeAttribute("datetime");
    setLink("overdue-link");
    setDashboardStatus();
    for (const id of ["paid-total", "upcoming-total", "summary-month", "subscription-count", "dashboard-error-message", "today-label", "account-email", "account-avatar", "next-payment-name", "next-payment-date", "next-payment-amount", "next-payment-empty", "overdue-count"]) {
        byId(id).textContent = "";
    }
    byId("account-email").removeAttribute("title");
    setPresentation(false);
}

function showAuth(message = "", focus = true) {
    session = null;
    dashboardRequest += 1;
    saveSession();
    closeDialog(false);
    clearDashboard();
    if (window.location.hash) window.history.replaceState(null, "", window.location.pathname + window.location.search);
    byId("dashboard-view").hidden = true;
    byId("landing-view").hidden = true;
    byId("auth-view").hidden = false;
    document.querySelector(".skip-link").href = "#auth-content";
    authForm.reset();
    setAuthMode("login");
    setNotice("auth-status", message);
    announce("app-announcement", message);
    if (focus) byId("auth-content").focus();
}

function showLanding() {
    showAuth("", false);
    byId("auth-view").hidden = true;
    byId("landing-view").hidden = false;
    document.querySelector(".skip-link").href = "#landing-view";
}

function showDashboard(account) {
    session = account;
    saveSession();
    clearDashboard();
    byId("auth-view").hidden = true;
    byId("landing-view").hidden = true;
    byId("dashboard-view").hidden = false;
    document.querySelector(".skip-link").href = "#main-content";
    syncNavigation();
    byId("main-content").focus({ preventScroll: true });
    window.scrollTo(0, 0);
    void loadDashboard().then((snapshot) => {
        const hash = window.location.hash;
        if (snapshot && !dialog.open && isHistoryAnchor(hash) && document.activeElement === byId("main-content")) {
            if (!focusAnchor(hash)) focusAnchor("#history-heading");
        }
    });
}

function formatDate(value, format = dayFormat) {
    return format.format(new Date(`${value}T00:00:00Z`));
}

function formatMoney(value) {
    const formatter = normalizeAmount(value).endsWith(".00") ? wholeTenge : fractionalTenge;
    return formatter.format(value);
}

function normalizeAmount(value) {
    const [whole, decimal = ""] = String(value).replace(",", ".").split(".");
    return `${BigInt(whole)}.${decimal.padEnd(2, "0")}`;
}

function minorUnits(value) {
    const text = String(value);
    const negative = text.startsWith("-");
    const amount = BigInt(normalizeAmount(negative ? text.slice(1) : text).replace(".", ""));
    return negative ? -amount : amount;
}

function formatMinorUnits(value) {
    const negative = value < 0n;
    const absolute = negative ? -value : value;
    const amount = `${negative ? "-" : ""}${absolute / 100n}.${String(absolute % 100n).padStart(2, "0")}`;
    return formatMoney(amount);
}

function createElement(tag, className = "", text) {
    const element = document.createElement(tag);
    if (className) element.className = className;
    if (text !== undefined) element.textContent = text;
    return element;
}

function makeCell(className, mobileLabel) {
    const cell = createElement("td", className);
    cell.setAttribute("role", "cell");
    if (mobileLabel) {
        const label = createElement("span", "mobile-label", mobileLabel);
        label.setAttribute("aria-hidden", "true");
        cell.append(label);
    }
    return cell;
}

function makeDate(value) {
    const time = createElement("time", "", formatDate(value, tableDateFormat));
    time.dateTime = value;
    return time;
}

function nameCell(name, category, brand, source) {
    const cell = makeCell("name-cell");
    const identity = createElement("div", "record");
    const mark = brandMark(brand);
    const details = createElement("span", "record-details");
    details.append(createElement("span", "record-name", name), createElement("span", "record-category", category));
    if (source) details.append(createElement("span", "record-category", tr`Карта · ${source}`));
    identity.append(mark, details);
    cell.append(identity);
    return cell;
}

function actionButton(kind, subscription, label, iconClass) {
    const button = createElement("button", iconClass ? "icon-button" : "button pay-button", iconClass ? undefined : label);
    button.type = "button";
    button.id = `subscription-${kind}-${subscription.id}`;
    button.setAttribute("aria-label", `${label} «${subscription.name}»`);
    if (kind === "pay") button.setAttribute("aria-disabled", String(!byId("loading").hidden));
    if (iconClass) {
        const icon = createElement("span", `icon ${iconClass}`);
        icon.setAttribute("aria-hidden", "true");
        button.append(icon);
        button.title = label;
    }
    button.addEventListener("click", () => openDialog(kind, button, subscription));
    return button;
}

function makeSubscriptionRow(subscription, today) {
    const row = createElement("tr");
    row.setAttribute("role", "row");
    row.id = `subscription-row-${subscription.id}`;
    row.tabIndex = -1;
    const dateCell = makeCell("date-cell", tr("Дата платежа"));
    dateCell.append(makeDate(subscription.next_payment_date));
    if (subscription.is_trial) dateCell.append(trialInfo(subscription, today));
    if (subscription.next_payment_date < today) {
        dateCell.append(createElement("span", "overdue", tr("Просрочено")));
    }
    const detail = toolsSnapshot.details.get(subscription.id);
    const review = detail?.renewal?.decision === "later" ? detail.renewal.review_on : detail?.review_due_on;
    if (review && detail?.renewal?.decision !== "keep") {
        dateCell.append(createElement("span", "review-hint", tr`Проверить ${formatDate(review, receiptDateFormat)}`));
    }
    const costCell = makeCell("cost-cell num-col", tr("Сумма"));
    costCell.append(createElement("span", "row-amount", formatMoney(subscription.monthly_cost)));
    const actions = createElement("div", "row-actions");
    actions.append(
        actionButton("pay", subscription, tr("Записать платёж")),
        actionButton("edit", subscription, tr("Редактировать"), "icon-edit"),
        actionButton("delete", subscription, tr("Удалить"), "icon-delete"),
        subscriptionDetailsButton(subscription),
    );
    const actionCell = makeCell("actions-cell");
    actionCell.append(actions);
    row.append(nameCell(subscription.name, subscription.category, subscription.brand_key, subscription.payment_source), dateCell, costCell, actionCell);
    return row;
}

function makePaymentRow(payment) {
    const row = createElement("tr");
    row.setAttribute("role", "row");
    row.id = `payment-${payment.id}`;
    row.tabIndex = -1;
    const paidDate = makeCell("date-cell", tr("Дата оплаты"));
    paidDate.append(makeDate(payment.paid_on));
    const plannedDate = makeCell("date-cell", tr("Плановая дата"));
    plannedDate.append(makeDate(payment.scheduled_for));
    const cost = makeCell("cost-cell num-col", tr("Сумма"));
    cost.append(createElement("span", "row-amount", formatMoney(payment.amount)));
    if (payment.voided_on) {
        cost.append(createElement("span", "void-status", tr`Аннулировано ${formatDate(payment.voided_on, tableDateFormat)}`));
    } else if (toolsSnapshot.voidable.has(payment.id)) {
        cost.append(voidButton(payment));
    }
    row.append(nameCell(payment.subscription_name, payment.category, payment.brand_key), paidDate, plannedDate, cost);
    return row;
}

function renderSummary(summary) {
    const month = formatDate(summary.as_of, monthFormat);
    byId("today-label").textContent = tr`Сегодня, ${formatDate(summary.as_of)}`;
    byId("today-label").hidden = false;
    byId("summary-month").textContent = month[0].toUpperCase() + month.slice(1);
    byId("paid-total").textContent = formatMoney(summary.paid_this_month);
    byId("upcoming-total").textContent = formatMoney(summary.upcoming_this_month);
}

const scenario = { open: false, excluded: new Set(), subscriptions: [], upcoming: [], animation: null };

function receiptRow(subscription, total, inMonth) {
    const row = createElement("li", "receipt-row");
    const label = createElement("label", "receipt-row-label");
    const checkbox = createElement("input", "scenario-switch");
    checkbox.type = "checkbox";
    checkbox.id = `scenario-subscription-${subscription.id}`;
    checkbox.checked = scenario.excluded.has(subscription.id);
    checkbox.hidden = !scenario.open;
    checkbox.setAttribute("aria-label", tr`Исключить «${subscription.name}» из сценария`);
    const name = createElement("span", "receipt-row-name", subscription.name);
    const date = createElement("time", "receipt-row-date", formatDate(subscription.next_payment_date, receiptDateFormat));
    date.dateTime = subscription.next_payment_date;
    const amount = createElement("strong", "receipt-row-amount", formatMoney(subscription.monthly_cost));
    const identity = createElement("span", "receipt-row-identity");
    identity.append(name, date);
    label.append(checkbox, identity, amount);
    row.append(label);
    if (subscription.personal_share != null) {
        amount.prepend(createElement("span", "receipt-row-amount-label", tr("Общий платёж")));
        row.append(createElement("p", "receipt-row-share", tr`Моя доля ${formatMoney(subscription.personal_share)}`));
    }
    if (inMonth && total > 0n) {
        const bar = createElement("span", "receipt-share-bar");
        bar.setAttribute("aria-hidden", "true");
        bar.style.inlineSize = `${Number(minorUnits(subscription.monthly_cost) * 10000n / total) / 100}%`;
        row.append(bar);
    }
    checkbox.addEventListener("change", () => {
        if (checkbox.checked) scenario.excluded.add(subscription.id);
        else scenario.excluded.delete(subscription.id);
        updateScenario(true);
        cancelReceiptMotion();
        if (checkbox.checked && inMonth && !checkbox.matches(":focus-visible")) animateReceiptTransfer(row, subscription);
    });
    return row;
}

function renderReceipt(subscriptions, summary) {
    cancelReceiptMotion();
    scenario.subscriptions = subscriptions;
    scenario.upcoming = summary.upcoming_rows ?? subscriptions.filter(({ next_payment_date: date }) => (
        date >= summary.as_of && date.startsWith(summary.as_of.slice(0, 7))
    ));
    const active = new Set(subscriptions.map(({ id }) => id));
    for (const id of scenario.excluded) if (!active.has(id)) scenario.excluded.delete(id);
    const forecast = scenario.upcoming.reduce((sum, row) => sum + minorUnits(row.monthly_cost), 0n);
    const current = new Set(scenario.upcoming.map(({ id }) => id));
    byId("receipt-empty").hidden = scenario.upcoming.length !== 0;
    byId("receipt-entries").replaceChildren(...scenario.upcoming.map((item) => receiptRow(item, forecast, true)));
    byId("scenario-other-list").replaceChildren(...subscriptions.filter(({ id }) => !current.has(id)).map((item) => receiptRow(item, 0n, false)));
    updateScenario();
}

function updateScenario(speak = false) {
    byId("hours").hidden = scenario.open;
    byId("scenario-results").hidden = !scenario.open;
    byId("scenario-other").hidden = !scenario.open || !byId("scenario-other-list").childElementCount;
    byId("scenario-toggle").setAttribute("aria-expanded", String(scenario.open));
    byId("scenario-toggle").textContent = scenario.open ? tr("Закрыть сценарий") : tr("Что, если?");
    byId("scenario-prompt").hidden = !scenario.open || !scenario.subscriptions.length;
    for (const checkbox of document.querySelectorAll(".scenario-switch")) checkbox.hidden = !scenario.open;
    const forecast = scenario.upcoming.reduce((sum, row) => sum + minorUnits(row.monthly_cost), 0n);
    const cut = scenario.upcoming.filter((row) => scenario.excluded.has(row.id));
    const savings = cut.reduce((sum, row) => sum + minorUnits(row.monthly_cost), 0n);
    const annual = scenario.subscriptions.reduce((sum, row) => sum + (scenario.excluded.has(row.id) ? minorUnits(row.monthly_cost) * 12n : 0n), 0n);
    byId("scenario-forecast").textContent = formatMinorUnits(forecast - savings);
    byId("scenario-savings").textContent = formatMinorUnits(savings);
    byId("scenario-annual").textContent = formatMinorUnits(annual);
    const fragments = byId("scenario-savings-entries");
    fragments.hidden = !cut.length;
    fragments.replaceChildren(...cut.slice(0, 2).map((item) => createElement("li", "", `${item.name} ${formatMoney(item.monthly_cost)}`)));
    if (cut.length > 2) fragments.append(createElement("li", "", tr`Ещё ${cut.length - 2}`));
    if (speak) announce("app-announcement", tr`Новый прогноз ${formatMinorUnits(forecast - savings)}. Экономия ${formatMinorUnits(savings)}.`);
}

function resetScenario({ speak = false } = {}) {
    cancelReceiptMotion();
    scenario.excluded.clear();
    for (const checkbox of document.querySelectorAll(".scenario-switch:checked")) checkbox.checked = false;
    updateScenario(speak);
}

function clearReceipt() {
    scenario.open = false;
    scenario.upcoming = [];
    scenario.subscriptions = [];
    byId("scenario-prompt").before(byId("receipt-schedule"));
    byId("receipt-entries").replaceChildren();
    byId("scenario-other-list").replaceChildren();
    resetScenario();
}

function cancelReceiptMotion() {
    scenario.animation?.cancel();
    scenario.animation = null;
    byId("receipt-fragment")?.remove();
}

function animateReceiptTransfer(row, subscription) {
    if (window.matchMedia("(prefers-reduced-motion: reduce)").matches) return;
    const panel = row.closest(".summary-panel");
    const origin = panel.getBoundingClientRect();
    const from = row.getBoundingClientRect();
    const to = byId("scenario-savings-area").getBoundingClientRect();
    const fragment = createElement("span", "receipt-fragment", `${subscription.name} ${formatMoney(subscription.monthly_cost)}`);
    fragment.id = "receipt-fragment";
    fragment.setAttribute("aria-hidden", "true");
    fragment.style.insetInlineStart = `${from.left - origin.left}px`;
    fragment.style.insetBlockStart = `${from.top - origin.top}px`;
    panel.append(fragment);
    scenario.animation = fragment.animate([
        { transform: "translate(0, 0)", opacity: 1 },
        { transform: `translate(${to.left - from.left}px, ${to.top - from.top}px) scale(.94)`, opacity: 0 },
    ], { duration: 250, easing: "cubic-bezier(0.23, 1, 0.32, 1)" });
    scenario.animation.onfinish = () => {
        fragment.remove();
        scenario.animation = null;
    };
}

byId("scenario-toggle").addEventListener("click", () => {
    scenario.open = !scenario.open;
    if (scenario.open) {
        byId("scenario-other").after(byId("receipt-schedule"));
        updateScenario(true);
    } else {
        byId("scenario-prompt").before(byId("receipt-schedule"));
        resetScenario();
    }
});
byId("scenario-reset").addEventListener("click", () => resetScenario({ speak: true }));

function subscriptionCount(quantity) {
    const noun = { one: tr("подписка"), few: tr("подписки"), many: tr("подписок"), other: "subscriptions" }[pluralRules.select(quantity)];
    return `${quantity} ${noun}`;
}

function renderSchedule(subscriptions, today) {
    const overdue = subscriptions.filter((item) => item.next_payment_date < today);
    const next = subscriptions[overdue.length];
    const date = byId("next-payment-date");
    byId("next-payment").hidden = !next;
    setNotice("next-payment-empty", next ? "" : overdue.length ? tr("Нет платежей со сроком сегодня или позже.") : tr("Ближайшие платежи появятся после добавления подписки."));
    byId("next-payment-name").textContent = next?.name || "";
    if (next) byId("next-payment-name").prepend(brandMark(next.brand_key));
    byId("next-payment-amount").textContent = next ? formatMoney(next.monthly_cost) : "";
    date.textContent = next ? formatDate(next.next_payment_date) : "";
    if (next) date.dateTime = next.next_payment_date;
    else date.removeAttribute("datetime");
    byId("overdue-count").textContent = subscriptionCount(overdue.length);
    setLink("overdue-link", overdue.length ? `#subscription-row-${overdue[0].id}` : "", tr("К просроченным подпискам"));
}

function renderDashboard(subscriptions, payments, summary) {
    latestDashboard = { subscriptions, payments, summary };
    if (presentation) {
        subscriptions = subscriptions.map(visibleSubscription);
        payments = payments.map(visiblePayment);
        summary = visibleSummary(summary);
    }
    const previousFocus = document.activeElement;
    const previousRow = previousFocus.closest("#subscription-list tr");
    const nextRowId = previousRow?.nextElementSibling?.id;
    const previousRowId = previousRow?.previousElementSibling?.id;
    renderSummary(summary);
    renderSchedule(subscriptions, summary.as_of);
    renderReceipt(subscriptions, summary);
    updateBalanceTools(subscriptions, payments, summary);
    if (!byId("hours-result").hidden) showHours();
    const quantity = subscriptions.length;
    byId("subscription-count").textContent = subscriptionCount(quantity);
    byId("subscription-count").hidden = quantity === 0;
    byId("subscription-list").replaceChildren(...subscriptions.map((item) => makeSubscriptionRow(item, summary.as_of)));
    byId("subscription-table").hidden = quantity === 0;
    byId("subscriptions-empty").hidden = quantity !== 0;

    byId("payment-list").replaceChildren(...payments.map(makePaymentRow));
    byId("payment-table").hidden = payments.length === 0;
    byId("payments-empty").hidden = payments.length !== 0;
    byId("dashboard-data").hidden = false;

    if (!dialog.open && (!previousFocus.isConnected || previousFocus.closest("[hidden]"))) {
        const replacement = byId(previousFocus.id);
        if (replacement && !replacement.closest("[hidden]")) {
            replacement.focus();
        } else if (previousRow) {
            const neighbor = byId(nextRowId) || byId(previousRowId) || byId("subscription-list").firstElementChild;
            (neighbor || byId("empty-add")).focus();
        } else if (previousFocus.id === "overdue-link" || previousFocus.id === "empty-add") {
            (byId("subscription-list").firstElementChild || byId("empty-add")).focus();
        } else {
            addButton.focus();
        }
    }
}

async function loadDashboard({ showHistory = false, announceProgress = true } = {}) {
    const account = session;
    const request = ++dashboardRequest;
    const active = () => session === account && dashboardRequest === request;
    const retry = byId("retry-load");
    const controller = new AbortController();
    const timeout = setTimeout(() => controller.abort(), dashboardTimeout);
    const options = { account, signal: controller.signal };
    byId("loading").hidden = false;
    byId("dashboard-data").setAttribute("aria-busy", "true");
    retry.setAttribute("aria-disabled", "true");
    for (const button of byId("subscription-list").querySelectorAll(".pay-button")) {
        button.setAttribute("aria-disabled", "true");
    }
    if (!dialog.open && announceProgress) announce("app-announcement", tr("Загружаем данные…"));
    try {
        // For an unconfirmed write, read the history first. If it contains the receipt,
        // the later reads of the schedule and totals can see that same committed write.
        const history = paymentOutcome && !paymentOutcome.payment ? await api("/payments", options) : null;
        const [subscriptions, payments, summary] = await Promise.all([
            api("/subscriptions", options),
            history || api("/payments", options),
            api("/summary", { ...options, balanceDetails: true }),
        ]);
        if (!active()) return null;
        renderDashboard(subscriptions.data, payments.data, summary.data);
        const snapshot = { subscriptions: subscriptions.data, payments: payments.data };
        const retryFocused = document.activeElement === retry;
        const historyLinkFocused = document.activeElement === byId("dashboard-status-link");
        byId("dashboard-error").hidden = true;
        if (paymentOutcome) reconcilePayment(snapshot);
        else if (!dialog.open && announceProgress) announce("app-announcement", tr("Данные обновлены."));
        if (!dialog.open) {
            if (showHistory && historyLinkFocused) {
                const { hash } = byId("dashboard-status-link");
                if (focusAnchor(hash)) window.location.hash = hash;
            } else if (retryFocused) {
                (paymentOutcome ? byId("dashboard-status") : byId("main-content")).focus();
            }
        }
        return snapshot;
    } catch (error) {
        if (!active()) return null;
        if (error.status === 401) {
            showAuth(tr("Сессия завершилась. Войдите снова."));
        } else {
            const focusInData = byId("dashboard-data").contains(document.activeElement);
            byId("dashboard-data").hidden = true;
            byId("dashboard-error").hidden = false;
            if (paymentOutcome?.payment) renderPaymentOutcome({ speak: false });
            const message = paymentOutcome?.payment
                ? tr("Платёж сохранён. Не удалось обновить дату, сводку и историю. Повторите загрузку.")
                : tr("Не удалось обновить данные кабинета. Повторите загрузку.");
            setNotice("dashboard-error-message", message);
            if (!dialog.open) {
                announce("app-announcement", message);
                if (focusInData) retry.focus();
            }
        }
        return null;
    } finally {
        clearTimeout(timeout);
        controller.abort();
        if (active()) {
            byId("loading").hidden = true;
            byId("dashboard-data").removeAttribute("aria-busy");
            retry.removeAttribute("aria-disabled");
            for (const button of byId("subscription-list").querySelectorAll(".pay-button")) {
                button.removeAttribute("aria-disabled");
            }
            if (pendingRefresh) {
                pendingRefresh = false;
                void loadDashboard({ announceProgress: false });
            }
        }
    }
}

const actionLabels = {
    add: [tr("Новая подписка"), tr("Сохранить"), tr("Сохраняем…")],
    edit: [tr("Редактирование подписки"), tr("Сохранить изменения"), tr("Сохраняем…")],
    pay: [tr("Записать платёж"), tr("Записать платёж"), tr("Записываем…")],
    delete: [tr("Удалить подписку?"), tr("Удалить подписку"), tr("Удаляем…")],
};

function warnBeforeLeaving(event) {
    event.preventDefault();
    event.returnValue = true;
}

function draftValues() {
    return new URLSearchParams(new FormData(dialogForm)).toString();
}

function nextMonthlyDate(scheduledFor, billingDay) {
    let [year, month] = scheduledFor.split("-").map(Number);
    if (month === 12) {
        year += 1;
        month = 1;
    } else {
        month += 1;
    }
    if (year > 9999) return null;
    const firstDay = `${String(year).padStart(4, "0")}-${String(month).padStart(2, "0")}`;
    const lastDay = new Date(`${firstDay}-01T00:00:00Z`);
    lastDay.setUTCMonth(lastDay.getUTCMonth() + 1, 0);
    const day = Math.min(billingDay, lastDay.getUTCDate());
    return `${firstDay}-${String(day).padStart(2, "0")}`;
}

function renderDialogDescription(kind, subscription) {
    const description = byId("dialog-description");
    if (kind === "pay") {
        const next = nextMonthlyDate(subscription.next_payment_date, subscription.billing_day);
        const details = createElement("div", "confirmation");
        details.append(
            createElement("strong", "confirm-name", subscription.name),
            createElement("span", "confirm-amount", tr`Общий платёж ${formatMoney(subscription.monthly_cost)}`),
            createElement("span", "confirm-share", tr`Моя доля ${formatMoney(subscription.personal_share ?? subscription.monthly_cost)}`),
            createElement("span", "confirm-date", tr`Плановая дата — ${formatDate(subscription.next_payment_date)}`),
            createElement("span", "confirm-next", next ? tr`Ожидаемый следующий срок — ${formatDate(next)}` : tr("Следующий срок выходит за пределы календаря (31.12.9999).")),
        );
        details.querySelector(".confirm-name").prepend(brandMark(subscription.brand_key));
        description.replaceChildren(details, createElement("p", "", tr("Подтверждение добавит совершённую оплату в историю платежей.")));
    } else if (kind === "delete") {
        description.textContent = tr`«${subscription.name}» исчезнет из ближайших платежей. История оплат сохранится.`;
    } else {
        description.textContent = presentation && subscription
            ? tr("В режиме показа название, категория и карта скрыты. Их можно изменить после выхода из режима.")
            : tr("Платёж повторяется каждый месяц.");
    }
}

function showSubscriptionOptions(open) {
    optionalFields.hidden = !open;
    byId("subscription-options").setAttribute("aria-expanded", String(open));
}

function openDialog(kind, trigger, subscription) {
    if (!session || dialog.open) return;
    if (kind === "pay" && !byId("loading").hidden) {
        announce("app-announcement", tr("Обновляем данные платежей. Дождитесь завершения загрузки."));
        return;
    }
    currentAction = { kind, trigger, subscription, busy: false };
    dialogForm.reset();
    clearFormError(dialogForm);
    const editingFields = kind === "add" || kind === "edit";
    if (editingFields) configureExtras(subscription);
    subscriptionFields.hidden = !editingFields;
    byId("subscription-extra").hidden = !editingFields;
    showSubscriptionOptions(false);
    byId("dialog-title").textContent = actionLabels[kind][0];
    dialogSubmit.classList.toggle("button-danger", kind === "delete");
    if (kind === "edit") {
        nameInput.value = subscription.name;
        categoryInput.value = subscription.category;
        costInput.value = String(subscription.monthly_cost).replace(".", ",");
        dateInput.value = dmyDate(subscription.next_payment_date);
        shareInput.value = subscription.personal_share == null ? "" : String(subscription.personal_share).replace(".", ",");
        reviewDaysInput.value = subscription.review_days ?? "";
    }

    renderDialogDescription(kind, subscription);
    setDialogBusy(false);
    if (editingFields) currentAction.initialDraft = draftValues();
    dialog.showModal();
    if (editingFields) {
        const first = window.matchMedia("(pointer: coarse)").matches ? byId("dialog-title") : nameInput;
        first.focus();
    } else {
        dialogCancel.focus();
    }
}

function setDialogBusy(busy) {
    if (!currentAction) return;
    currentAction.busy = busy;
    subscriptionFields.disabled = busy || subscriptionFields.hidden;
    optionalFields.disabled = busy || subscriptionFields.hidden;
    byId("subscription-options").disabled = busy;
    const waitingForPayment = busy && currentAction.kind === "pay";
    byId("dialog-close").disabled = busy && !waitingForPayment;
    dialogCancel.disabled = busy && !waitingForPayment;
    dialogCancel.textContent = waitingForPayment ? tr("Прекратить ожидание") : tr("Отмена");
    dialogSubmit.disabled = busy;
    dialogSubmit.setAttribute("aria-busy", String(busy));
    dialogSubmit.textContent = actionLabels[currentAction.kind][busy ? 2 : 1];
}

function closeDialog(restoreFocus = true) {
    if (!dialog.open) return;
    const trigger = currentAction?.trigger;
    currentAction?.controller?.abort();
    currentAction = null;
    window.removeEventListener("beforeunload", warnBeforeLeaving);
    dialog.close();
    clearFormError(dialogForm);
    announce("dialog-announcement");
    dialogForm.reset();
    byId("brand-preview").replaceChildren();
    byId("dialog-description").textContent = "";
    if (restoreFocus) {
        const replacement = trigger && byId(trigger.id);
        (replacement && !replacement.closest("[hidden]") ? replacement : addButton).focus();
    }
}

function dismissDialog() {
    if (currentAction?.controller && currentAction.busy) currentAction.controller.abort("cancelled");
    else if (!currentAction?.busy) closeDialog();
}

function subscriptionBody() {
    const name = nameInput.value.trim();
    const category = categoryInput.value.trim();
    const cost = costInput.value.replace(",", ".");
    if (!name || !category) {
        const field = name ? categoryInput : nameInput;
        showFormError(dialogForm, tr`Заполните поле «${fieldNames[field.name]}».`, field);
        return null;
    }
    if (!(Number(cost) > 0)) {
        showFormError(dialogForm, tr("Месячная стоимость должна быть больше нуля."), costInput);
        return null;
    }
    if (Number(cost) > 10000000) {
        showFormError(dialogForm, tr("Месячная стоимость не может быть больше 10 000 000 ₸."), costInput);
        return null;
    }
    const body = { name, category, monthly_cost: normalizeAmount(cost), next_payment_date: isoDate(dateInput.value) };
    const share = shareInput.value ? normalizeAmount(shareInput.value) : null;
    if (share !== null && minorUnits(share) > minorUnits(cost)) {
        showSubscriptionOptions(true);
        showFormError(dialogForm, tr("Моя доля не может превышать месячную стоимость."), shareInput);
        return null;
    }
    if (share !== null || currentAction.kind === "edit") body.personal_share = share;
    if (reviewDaysInput.value || currentAction.kind === "edit") body.review_days = reviewDaysInput.value ? reviewDaysInput.valueAsNumber : null;
    return body;
}

async function performAction(action, account, body) {
    const { kind, subscription } = action;
    const path = subscription ? `/subscriptions/${subscription.id}` : "/subscriptions";
    if (kind === "delete") {
        return api(path, { method: "DELETE", account });
    }
    if (kind === "pay") {
        action.controller = new AbortController();
        const { signal } = action.controller;
        const timeout = setTimeout(() => action.controller.abort("timeout"), paymentTimeout);
        try {
            return await api(`${path}/payments`, {
                method: "POST",
                body: {
                    scheduled_for: subscription.next_payment_date,
                    expected_amount: normalizeAmount(subscription.monthly_cost),
                },
                account,
                signal,
            });
        } finally {
            clearTimeout(timeout);
        }
    }
    return api(path, { method: kind === "edit" ? "PATCH" : "POST", body, account });
}

function successMessage(action, response) {
    if (action.kind === "add") return tr`Подписка «${visibleSubscription(response.data).name}» добавлена.`;
    if (action.kind === "edit") return tr`Изменения подписки «${visibleSubscription(response.data).name}» сохранены.`;
    if (action.kind === "delete") return tr`Подписка «${action.subscription.name}» удалена.`;
    const payment = visiblePayment(response.data);
    const result = response.status === 200 ? tr("Платёж за этот период уже записан.") : tr("Платёж записан.");
    return tr`${result} «${payment.subscription_name}» — ${formatMoney(payment.amount)}. Плановая дата — ${formatDate(payment.scheduled_for)} Оплачено — ${formatDate(payment.paid_on)}`;
}

function renderPaymentOutcome({ snapshot, focus = false, speak = true } = {}) {
    const { action, payment, status } = paymentOutcome;
    const next = snapshot?.subscriptions.find((item) => item.id === action.subscription.id);
    const receiptLoaded = snapshot?.payments.some((item) => item.id === payment.id);
    const schedule = next ? tr` Следующий платёж — ${formatDate(next.next_payment_date)}` : "";
    setDashboardStatus(successMessage(action, { data: payment, status }) + schedule, {
        focus,
        speak,
        href: receiptLoaded ? `#payment-${payment.id}` : "#history-heading",
        label: receiptLoaded ? tr("Перейти к квитанции") : tr("Перейти к истории платежей"),
    });
}

function reconcilePayment(snapshot) {
    if (paymentOutcome.payment) {
        const receipt = snapshot.payments.find((item) => item.id === paymentOutcome.payment.id);
        if (!receipt || receipt.voided_on) {
            paymentOutcome = null;
            setDashboardStatus(receipt ? tr("Оплата аннулирована. Квитанция осталась в истории.") : tr("Квитанция не найдена. Проверьте историю платежей."));
            return;
        }
        renderPaymentOutcome({ snapshot });
        return;
    }
    const { action, uncertainty } = paymentOutcome;
    const { id, next_payment_date: period } = action.subscription;
    const payment = snapshot.payments.find((item) => !item.voided_on && item.subscription_id === id && item.scheduled_for === period);
    if (payment) {
        paymentOutcome.payment = payment;
        renderPaymentOutcome({ snapshot });
        return;
    }

    const subscription = snapshot.subscriptions.find((item) => item.id === id);
    let guidance = tr("Подписка больше не активна.");
    if (subscription) {
        guidance = subscription.next_payment_date === period
            ? tr("Можете заново подтвердить запись за эту дату, проверив сумму.")
            : tr("Плановая дата подписки изменилась.");
    }
    setDashboardStatus(tr`${uncertainty} Квитанция за ${formatDate(period)} пока не появилась в истории. ${guidance}`, { error: true });
}

function paymentUncertainty(action, error) {
    const reason = action.controller?.signal.reason;
    if (reason === "timeout") return tr("Время ожидания истекло.");
    if (reason === "cancelled") return tr("Ожидание прекращено.");
    if (!error.status || error.status >= 500) return error.message;
    return "";
}

function focusAnchor(hash) {
    const target = hash && byId(hash.slice(1));
    if (!target || target.closest("[hidden]")) return false;
    target.focus();
    return true;
}

function isHistoryAnchor(hash) {
    return hash === "#history-heading" || /^#payment-\d+$/.test(hash);
}

function syncNavigation() {
    const historyActive = isHistoryAnchor(window.location.hash);
    byId(historyActive ? "overview-link" : "history-link").removeAttribute("aria-current");
    byId(historyActive ? "history-link" : "overview-link").setAttribute("aria-current", "location");
}

authForm.addEventListener("submit", async (event) => {
    event.preventDefault();
    if (byId("sign-in").disabled) return;
    const mode = authMode;
    const credentials = { email: emailInput.value.trim(), password: passwordInput.value };
    setNotice("auth-status");
    clearFormError(authForm);
    setAuthBusy(true);
    announce("app-announcement", byId("sign-in").textContent);
    let nextFocus;
    try {
        const { data } = await api(`/auth/${mode}`, { method: "POST", body: credentials });
        if (mode === "register") {
            setAuthMode("login");
            emailInput.value = data.email;
            const message = tr("Аккаунт создан. Введите пароль, чтобы войти.");
            setNotice("auth-status", message);
            announce("app-announcement", message);
            nextFocus = passwordInput;
        } else {
            authForm.reset();
            showDashboard({ email: credentials.email, token: data.access_token });
        }
    } catch (error) {
        setAuthBusy(false);
        const field = authForm.elements.namedItem(error.field) ||
            (error.status === 409 ? emailInput : error.status === 401 ? passwordInput : null);
        showFormError(authForm, error.message, field);
        if (!field) nextFocus = byId("sign-in");
    } finally {
        setAuthBusy(false);
        nextFocus?.focus();
    }
});

byId("switch-auth").addEventListener("click", () => {
    setAuthMode(authMode === "login" ? "register" : "login");
    announce("app-announcement");
    emailInput.focus();
});
byId("sign-out").addEventListener("click", () => showAuth(tr("Вы вышли из аккаунта.")));
byId("retry-load").addEventListener("click", () => {
    if (byId("loading").hidden) void loadDashboard();
});
addButton.addEventListener("click", () => openDialog("add", addButton));
byId("empty-add").addEventListener("click", (event) => openDialog("add", event.currentTarget));
byId("dialog-close").addEventListener("click", dismissDialog);
dialogCancel.addEventListener("click", dismissDialog);
byId("subscription-options").addEventListener("click", () => showSubscriptionOptions(optionalFields.hidden));
dialogForm.addEventListener("input", () => {
    if (draftValues() === currentAction.initialDraft) {
        window.removeEventListener("beforeunload", warnBeforeLeaving);
    } else {
        window.addEventListener("beforeunload", warnBeforeLeaving);
    }
});
dialog.addEventListener("cancel", (event) => {
    event.preventDefault();
    dismissDialog();
});
byId("history-link").addEventListener("click", (event) => {
    if (!focusAnchor(event.currentTarget.hash)) event.preventDefault();
});
byId("overdue-link").addEventListener("click", (event) => {
    if (!focusAnchor(event.currentTarget.hash)) event.preventDefault();
});
byId("dashboard-status-link").addEventListener("click", (event) => {
    if (focusAnchor(event.currentTarget.hash)) return;
    event.preventDefault();
    if (byId("loading").hidden && byId("dashboard-data").hidden) void loadDashboard({ showHistory: true });
});
window.addEventListener("hashchange", syncNavigation);

dialogForm.addEventListener("submit", async (event) => {
    event.preventDefault();
    const action = currentAction;
    const account = session;
    if (!action || action.busy || !account) return;
    clearFormError(dialogForm);
    let body;
    if (action.kind === "add" || action.kind === "edit") {
        body = subscriptionBody();
        if (!body) return;
    }
    if (action.kind === "edit") {
        const original = {
            ...action.subscription,
            monthly_cost: normalizeAmount(action.subscription.monthly_cost),
            personal_share: action.subscription.personal_share == null ? null : normalizeAmount(action.subscription.personal_share),
            review_days: action.subscription.review_days ?? null,
        };
        body = Object.fromEntries(Object.entries(body).filter(([field, value]) => value !== original[field]));
    }
    if (body) {
        appendExtraValues(body);
        if (Object.keys(body).length === 0) {
            closeDialog();
            setDashboardStatus(tr("Изменений нет."));
            return;
        }
    }
    setDialogBusy(true);
    if (action.kind === "pay") dialogCancel.focus();
    announce("dialog-announcement", dialogSubmit.textContent);
    try {
        const response = await performAction(action, account, body);
        if (session !== account || currentAction !== action) return;
        closeDialog(action.kind !== "pay");
        if (action.kind === "pay") {
            paymentOutcome = { action, payment: response.data, status: response.status };
            renderPaymentOutcome({ focus: true });
        } else {
            paymentOutcome = null;
            setDashboardStatus(successMessage(action, response));
        }
        await loadDashboard({ announceProgress: false });
    } catch (error) {
        if (session !== account || currentAction !== action) return;
        const uncertainty = action.kind === "pay" && paymentUncertainty(action, error);
        if (error.status === 401) {
            showAuth(tr("Сессия завершилась. Войдите снова."));
        } else if (uncertainty) {
            closeDialog(false);
            paymentOutcome = { action, uncertainty };
            setDashboardStatus(tr`${uncertainty} Проверяем историю платежей перед повтором.`, { error: true, focus: true });
            await loadDashboard({ announceProgress: false });
        } else if (error.status === 404 && action.subscription) {
            closeDialog();
            paymentOutcome = null;
            setDashboardStatus(error.message, { error: true });
            await loadDashboard({ announceProgress: false });
        } else if (error.status === 409 && action.kind === "pay") {
            closeDialog(false);
            paymentOutcome = null;
            setDashboardStatus(error.message, { error: true, focus: true });
            await loadDashboard({ announceProgress: false });
        } else {
            setDialogBusy(false);
            announce("dialog-announcement");
            const field = dialogForm.elements.namedItem(error.field) ||
                (error.status === 409 && action.kind === "edit" ? dateInput : null);
            if (optionalFields.contains(field)) showSubscriptionOptions(true);
            showFormError(dialogForm, error.message, field);
            if (!field) dialogSubmit.focus();
        }
    } finally {
        if (currentAction === action) setDialogBusy(false);
    }
});

installBalanceTools();
void installPresentation();
installHours();
setupDateInput(dateInput);
for (const [id, mode] of [["landing-login", "login"], ["landing-register", "register"]]) {
    byId(id).addEventListener("click", () => {
        showAuth();
        setAuthMode(mode);
    });
}
const restored = readSession();
if (restored) showDashboard(restored);
else showLanding();
