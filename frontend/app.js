"use strict";

const byId = (id) => document.getElementById(id);
const authForm = byId("auth-form");
const emailInput = byId("auth-email");
const passwordInput = byId("auth-password");
const dialog = byId("action-dialog");
const dialogForm = byId("dialog-form");
const dialogSubmit = byId("dialog-submit");
const subscriptionFields = byId("subscription-fields");
const nameInput = byId("subscription-name");
const categoryInput = byId("subscription-category");
const costInput = byId("subscription-cost");
const dateInput = byId("subscription-date");
const addButton = byId("add-subscription");

const sessionKey = "balance.session";
let session = null;
let dashboardRequest = 0;
let latestMutation = 0;
let authMode = "login";
let currentAction = null;

const dayFormat = new Intl.DateTimeFormat("ru-RU", {
    day: "numeric", month: "long", year: "numeric", timeZone: "UTC",
});
const tableDateFormat = new Intl.DateTimeFormat("ru-RU", {
    day: "2-digit", month: "2-digit", year: "numeric", timeZone: "UTC",
});
const monthFormat = new Intl.DateTimeFormat("ru-RU", {
    month: "long", year: "numeric", timeZone: "UTC",
});
const currencyOptions = { style: "currency", currency: "KZT", currencyDisplay: "narrowSymbol", useGrouping: "always" };
const wholeTenge = new Intl.NumberFormat("ru-RU", { ...currencyOptions, maximumFractionDigits: 0 });
const fractionalTenge = new Intl.NumberFormat("ru-RU", { ...currencyOptions, minimumFractionDigits: 2 });
const pluralRules = new Intl.PluralRules("ru-RU");

class ApiError extends Error {
    constructor(message, status = 0, field = null) {
        super(message);
        this.status = status;
        this.field = field;
    }
}

const fieldNames = {
    email: "Электронная почта",
    password: "Пароль",
    name: "Название",
    category: "Категория",
    monthly_cost: "Месячная стоимость",
    next_payment_date: "Дата ближайшего платежа",
    scheduled_for: "Плановая дата",
};

function errorMessage(detail, status) {
    if (status >= 500) return "Сервис временно недоступен. Попробуйте ещё раз.";
    if (typeof detail === "string" && detail) return detail;
    if (Array.isArray(detail)) {
        const names = new Set(detail.map((issue) => fieldNames[issue.loc?.at(-1)]).filter(Boolean));
        return names.size ? `Проверьте поля «${[...names].join("», «")}».` : "Проверьте введённые данные.";
    }
    return "Не удалось выполнить запрос. Попробуйте ещё раз.";
}

async function api(path, { method = "GET", body, account } = {}) {
    const headers = { Accept: "application/json" };
    if (body !== undefined) headers["Content-Type"] = "application/json";
    if (account) headers.Authorization = `Bearer ${account.token}`;

    let response;
    try {
        response = await fetch(`/api${path}`, { method, headers, body: JSON.stringify(body), cache: "no-store" });
    } catch {
        throw new ApiError("Нет связи с сервером. Попробуйте ещё раз.");
    }

    if (response.status === 204) return { status: response.status };
    const data = await response.json().catch(() => null);
    if (!response.ok) {
        const detail = data?.detail;
        const field = Array.isArray(detail) ? detail[0]?.loc?.at(-1) : null;
        throw new ApiError(errorMessage(detail, response.status), response.status, field);
    }
    if (data === null) throw new ApiError("Сервер вернул неожиданный ответ. Попробуйте ещё раз.");
    return { data, status: response.status };
}

function setNotice(id, message = "") {
    const target = byId(id);
    target.hidden = !message;
    target.textContent = message;
}

function clearFormError(form) {
    const field = form.querySelector('[aria-invalid="true"]');
    field?.removeAttribute("aria-invalid");
    field?.removeAttribute("aria-errormessage");
    const error = form.querySelector('[role="alert"]');
    setNotice(error.id);
    form.lastElementChild.before(error);
}

function showFormError(form, message, field) {
    const error = form.querySelector('[role="alert"]');
    if (field instanceof HTMLInputElement && !field.matches(":disabled")) {
        field.closest(".field").append(error);
        field.setAttribute("aria-invalid", "true");
        field.setAttribute("aria-errormessage", error.id);
        field.focus();
    }
    setNotice(error.id, message);
}

const inputHints = {
    email: "Введите адрес в формате name@example.com.",
    password: "Для регистрации нужен пароль от 8 до 128 символов.",
    monthly_cost: "Введите сумму в тенге, например 1490,50.",
    next_payment_date: "Выберите дату ближайшего платежа.",
};

for (const form of [authForm, dialogForm]) {
    // Keep native constraints, but present the first error in the language of the form.
    form.addEventListener("invalid", (event) => {
        event.preventDefault();
        const field = event.target;
        if (field !== form.querySelector("input:invalid")) return;
        clearFormError(form);
        const message = field.validity.valueMissing
            ? `Заполните поле «${fieldNames[field.name]}».`
            : inputHints[field.name];
        showFormError(form, message || "Проверьте значение поля.", field);
    }, true);
    form.addEventListener("input", (event) => {
        const invalidField = form.querySelector('[aria-invalid="true"]');
        if (invalidField && event.target !== invalidField) return;
        if (form.querySelector('[role="alert"]:not([hidden])')) clearFormError(form);
    });
}

function setDashboardStatus(message = "", needsReview = false) {
    byId("dashboard-status").classList.toggle("notice-error", needsReview);
    setNotice("dashboard-status", message);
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
    authMode = mode;
    const registering = mode === "register";
    byId("auth-title").textContent = registering ? "Создать аккаунт" : "Вход в аккаунт";
    byId("auth-question").textContent = registering ? "Уже есть аккаунт?" : "Нет аккаунта?";
    byId("switch-auth").textContent = registering ? "Войти" : "Зарегистрироваться";
    byId("sign-in").textContent = registering ? "Создать аккаунт" : "Войти";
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
    clearFormError(authForm);
    setNotice("auth-status");
}

function setAuthBusy(busy) {
    byId("sign-in").setAttribute("aria-busy", String(busy));
    for (const control of [emailInput, passwordInput, byId("sign-in"), byId("switch-auth")]) {
        control.disabled = busy;
    }
    byId("sign-in").textContent = busy
        ? (authMode === "register" ? "Создаём аккаунт…" : "Входим…")
        : (authMode === "register" ? "Создать аккаунт" : "Войти");
}

function clearDashboard() {
    byId("dashboard-data").hidden = true;
    byId("dashboard-data").removeAttribute("aria-busy");
    byId("loading").hidden = true;
    byId("dashboard-error").hidden = true;
    byId("subscription-list").replaceChildren();
    byId("payment-list").replaceChildren();
    byId("summary-bar").hidden = true;
    byId("summary-bar").style.removeProperty("--paid-share");
    byId("today-label").hidden = true;
    for (const id of ["paid-total", "upcoming-total", "summary-month", "subscription-count", "dashboard-status", "dashboard-error-message", "today-label", "account-email", "account-avatar"]) {
        byId(id).textContent = "";
    }
    byId("account-email").removeAttribute("title");
    byId("dashboard-status").hidden = true;
}

function showAuth(message = "", focus = true) {
    session = null;
    dashboardRequest += 1;
    saveSession();
    closeDialog(false);
    clearDashboard();
    if (window.location.hash) window.history.replaceState(null, "", window.location.pathname + window.location.search);
    byId("dashboard-view").hidden = true;
    byId("auth-view").hidden = false;
    document.querySelector(".skip-link").href = "#auth-content";
    authForm.reset();
    setAuthMode("login");
    setNotice("auth-status", message);
    if (focus) byId("auth-content").focus();
}

function showDashboard(account) {
    session = account;
    saveSession();
    clearDashboard();
    byId("auth-view").hidden = true;
    byId("dashboard-view").hidden = false;
    document.querySelector(".skip-link").href = "#main-content";
    byId("account-email").textContent = account.email;
    byId("account-email").title = account.email;
    byId("account-avatar").textContent = account.email.slice(0, 1).toUpperCase();
    syncNavigation();
    byId("main-content").focus({ preventScroll: true });
    window.scrollTo(0, 0);
    void loadDashboard().then((subscriptions) => {
        if (subscriptions && window.location.hash === "#history-heading") byId("history-heading").focus();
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

function nameCell(name, category) {
    const cell = makeCell("name-cell");
    const identity = createElement("div", "record");
    const initial = String.fromCodePoint(name.codePointAt(0)).toLocaleUpperCase("ru");
    const mark = createElement("span", "record-mark", initial);
    mark.setAttribute("aria-hidden", "true");
    mark.dataset.tone = category.codePointAt(0) % 5;
    const details = createElement("span", "record-details");
    details.append(createElement("span", "record-name", name), createElement("span", "record-category", category));
    identity.append(mark, details);
    cell.append(identity);
    return cell;
}

function actionButton(kind, subscription, label, iconClass) {
    const button = createElement("button", iconClass ? "icon-button" : "button pay-button", iconClass ? undefined : label);
    button.type = "button";
    button.id = `subscription-${kind}-${subscription.id}`;
    button.setAttribute("aria-label", `${label} «${subscription.name}»`);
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
    const dateCell = makeCell("date-cell", "Дата платежа");
    dateCell.append(makeDate(subscription.next_payment_date));
    if (subscription.next_payment_date < today) {
        dateCell.append(createElement("span", "overdue", "Просрочено"));
    }
    const costCell = makeCell("cost-cell num-col", "Сумма");
    costCell.append(createElement("span", "row-amount", formatMoney(subscription.monthly_cost)));
    const actions = createElement("div", "row-actions");
    actions.append(
        actionButton("pay", subscription, "Записать платёж"),
        actionButton("edit", subscription, "Редактировать", "icon-edit"),
        actionButton("delete", subscription, "Удалить", "icon-delete"),
    );
    const actionCell = makeCell("actions-cell");
    actionCell.append(actions);
    row.append(nameCell(subscription.name, subscription.category), dateCell, costCell, actionCell);
    return row;
}

function makePaymentRow(payment) {
    const row = createElement("tr");
    row.setAttribute("role", "row");
    const paidDate = makeCell("date-cell", "Дата оплаты");
    paidDate.append(makeDate(payment.paid_on));
    const plannedDate = makeCell("date-cell", "Плановая дата");
    plannedDate.append(makeDate(payment.scheduled_for));
    const cost = makeCell("cost-cell num-col", "Сумма");
    cost.append(createElement("span", "row-amount", formatMoney(payment.amount)));
    row.append(nameCell(payment.subscription_name, payment.category), paidDate, plannedDate, cost);
    return row;
}

function renderSummary(summary) {
    const month = formatDate(summary.as_of, monthFormat);
    byId("today-label").textContent = `Сегодня, ${formatDate(summary.as_of)}`;
    byId("today-label").hidden = false;
    byId("summary-month").textContent = month[0].toUpperCase() + month.slice(1);
    byId("paid-total").textContent = formatMoney(summary.paid_this_month);
    byId("upcoming-total").textContent = formatMoney(summary.upcoming_this_month);

    // Only the two displayed totals participate in the comparison, in whole tiyn.
    const paid = BigInt(normalizeAmount(summary.paid_this_month).replace(".", ""));
    const upcoming = BigInt(normalizeAmount(summary.upcoming_this_month).replace(".", ""));
    const total = paid + upcoming;
    const bar = byId("summary-bar");
    bar.hidden = total === 0n;
    if (total > 0n) bar.style.setProperty("--paid-share", `${Number(paid * 10000n / total) / 100}%`);
}

function renderDashboard(subscriptions, payments, summary) {
    const previousFocus = document.activeElement;
    renderSummary(summary);
    const quantity = subscriptions.length;
    const noun = { one: "подписка", few: "подписки", many: "подписок" }[pluralRules.select(quantity)];
    byId("subscription-count").textContent = `${quantity} ${noun}`;
    byId("subscription-count").hidden = quantity === 0;
    byId("subscription-list").replaceChildren(...subscriptions.map((item) => makeSubscriptionRow(item, summary.as_of)));
    byId("subscription-table").hidden = quantity === 0;
    byId("subscriptions-empty").hidden = quantity !== 0;

    byId("payment-list").replaceChildren(...payments.map(makePaymentRow));
    byId("payment-table").hidden = payments.length === 0;
    byId("payments-empty").hidden = payments.length !== 0;
    byId("dashboard-data").hidden = false;

    if (!previousFocus.isConnected || previousFocus.closest("[hidden]")) {
        const replacement = byId(previousFocus.id);
        (replacement && !replacement.closest("[hidden]") ? replacement : addButton).focus();
    }
}

async function loadDashboard() {
    const account = session;
    const request = ++dashboardRequest;
    const active = () => session === account && dashboardRequest === request;
    const fromRetry = document.activeElement === byId("retry-load");
    byId("loading").hidden = false;
    byId("dashboard-error").hidden = true;
    byId("dashboard-data").setAttribute("aria-busy", "true");
    try {
        const [subscriptions, payments, summary] = await Promise.all([
            api("/subscriptions", { account }),
            api("/payments", { account }),
            api("/summary", { account }),
        ]);
        if (!active()) return null;
        renderDashboard(subscriptions.data, payments.data, summary.data);
        if (fromRetry && document.activeElement === document.body) byId("main-content").focus();
        return subscriptions.data;
    } catch (error) {
        if (!active()) return null;
        if (error.status === 401) {
            showAuth("Сессия завершилась. Войдите снова.");
        } else {
            const focusInData = byId("dashboard-data").contains(document.activeElement);
            byId("dashboard-data").hidden = true;
            byId("dashboard-error").hidden = false;
            setNotice("dashboard-error-message", error instanceof ApiError ? error.message : "Не удалось показать данные. Попробуйте ещё раз.");
            if (focusInData || (fromRetry && document.activeElement === document.body)) byId("retry-load").focus();
        }
        return null;
    } finally {
        if (active()) {
            byId("loading").hidden = true;
            byId("dashboard-data").removeAttribute("aria-busy");
        }
    }
}

const actionLabels = {
    add: ["Новая подписка", "Сохранить", "Сохраняем…"],
    edit: ["Редактирование подписки", "Сохранить изменения", "Сохраняем…"],
    pay: ["Записать платёж", "Записать платёж", "Записываем…"],
    delete: ["Удалить подписку?", "Удалить подписку", "Удаляем…"],
};

function warnBeforeLeaving(event) {
    event.preventDefault();
    event.returnValue = true;
}

function draftValues() {
    return new URLSearchParams(new FormData(dialogForm)).toString();
}

function renderDialogDescription(kind, subscription) {
    const description = byId("dialog-description");
    if (kind === "pay") {
        const details = createElement("div", "confirmation");
        details.append(
            createElement("strong", "confirm-name", subscription.name),
            createElement("span", "confirm-amount", formatMoney(subscription.monthly_cost)),
            createElement("span", "confirm-date", `Плановая дата — ${formatDate(subscription.next_payment_date)}`),
        );
        description.replaceChildren(details, "Дата следующего платежа сдвинется на месяц.");
    } else if (kind === "delete") {
        description.textContent = `«${subscription.name}» исчезнет из ближайших платежей. История оплат сохранится.`;
    } else {
        description.textContent = "Платёж повторяется каждый месяц.";
    }
}

function openDialog(kind, trigger, subscription) {
    if (!session || dialog.open) return;
    currentAction = { kind, trigger, subscription, busy: false };
    dialogForm.reset();
    clearFormError(dialogForm);
    const editingFields = kind === "add" || kind === "edit";
    subscriptionFields.hidden = !editingFields;
    byId("dialog-title").textContent = actionLabels[kind][0];
    dialogSubmit.classList.toggle("button-danger", kind === "delete");
    if (kind === "edit") {
        nameInput.value = subscription.name;
        categoryInput.value = subscription.category;
        costInput.value = String(subscription.monthly_cost).replace(".", ",");
        dateInput.value = subscription.next_payment_date;
    }

    renderDialogDescription(kind, subscription);
    setDialogBusy(false);
    if (editingFields) currentAction.initialDraft = draftValues();
    dialog.showModal();
    if (editingFields) {
        const first = window.matchMedia("(pointer: coarse)").matches ? byId("dialog-title") : nameInput;
        first.focus();
    } else {
        byId("dialog-cancel").focus();
    }
}

function setDialogBusy(busy) {
    if (!currentAction) return;
    currentAction.busy = busy;
    subscriptionFields.disabled = busy || subscriptionFields.hidden;
    byId("dialog-close").disabled = busy;
    byId("dialog-cancel").disabled = busy;
    dialogSubmit.disabled = busy;
    dialogSubmit.setAttribute("aria-busy", String(busy));
    dialogSubmit.textContent = actionLabels[currentAction.kind][busy ? 2 : 1];
}

function closeDialog(restoreFocus = true) {
    if (!dialog.open) return;
    const trigger = currentAction?.trigger;
    currentAction = null;
    window.removeEventListener("beforeunload", warnBeforeLeaving);
    dialog.close();
    clearFormError(dialogForm);
    dialogForm.reset();
    byId("dialog-description").textContent = "";
    if (restoreFocus) {
        (trigger?.isConnected && !trigger.closest("[hidden]") ? trigger : addButton).focus();
    }
}

function subscriptionBody() {
    const name = nameInput.value.trim();
    const category = categoryInput.value.trim();
    const cost = costInput.value.replace(",", ".");
    if (!name || !category) {
        const field = name ? categoryInput : nameInput;
        showFormError(dialogForm, `Заполните поле «${fieldNames[field.name]}».`, field);
        return null;
    }
    if (!(Number(cost) > 0)) {
        showFormError(dialogForm, "Месячная стоимость должна быть больше нуля.", costInput);
        return null;
    }
    return { name, category, monthly_cost: normalizeAmount(cost), next_payment_date: dateInput.value };
}

function performAction(action, account, body) {
    const { kind, subscription } = action;
    const path = subscription ? `/subscriptions/${subscription.id}` : "/subscriptions";
    if (kind === "delete") {
        return api(path, { method: "DELETE", account });
    }
    if (kind === "pay") {
        return api(`${path}/payments`, {
            method: "POST",
            body: {
                scheduled_for: subscription.next_payment_date,
                expected_amount: normalizeAmount(subscription.monthly_cost),
            },
            account,
        });
    }
    return api(path, { method: kind === "edit" ? "PATCH" : "POST", body, account });
}

function successMessage(action, response, subscriptions) {
    if (action.kind === "add") return `Подписка «${response.data.name}» добавлена.`;
    if (action.kind === "edit") return `Изменения подписки «${response.data.name}» сохранены.`;
    if (action.kind === "delete") return `Подписка «${action.subscription.name}» удалена.`;
    const next = subscriptions?.find((item) => item.id === action.subscription.id);
    const result = response.status === 200 ? "Платёж за этот период уже записан." : "Платёж записан.";
    return next ? `${result} Следующий платёж — ${formatDate(next.next_payment_date)}` : result;
}

function syncNavigation() {
    const historyActive = window.location.hash === "#history-heading";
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
    let nextFocus;
    try {
        const { data } = await api(`/auth/${mode}`, { method: "POST", body: credentials });
        if (mode === "register") {
            setAuthMode("login");
            emailInput.value = data.email;
            setNotice("auth-status", "Аккаунт создан. Введите пароль, чтобы войти.");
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
    emailInput.focus();
});
byId("sign-out").addEventListener("click", () => showAuth("Вы вышли из аккаунта."));
byId("retry-load").addEventListener("click", () => void loadDashboard());
addButton.addEventListener("click", () => openDialog("add", addButton));
byId("empty-add").addEventListener("click", (event) => openDialog("add", event.currentTarget));
byId("dialog-close").addEventListener("click", () => closeDialog());
byId("dialog-cancel").addEventListener("click", () => closeDialog());
subscriptionFields.addEventListener("input", () => {
    if (draftValues() === currentAction.initialDraft) {
        window.removeEventListener("beforeunload", warnBeforeLeaving);
    } else {
        window.addEventListener("beforeunload", warnBeforeLeaving);
    }
});
dialog.addEventListener("cancel", (event) => {
    event.preventDefault();
    if (!currentAction?.busy) closeDialog();
});
byId("history-link").addEventListener("click", (event) => {
    if (byId("dashboard-data").hidden) event.preventDefault();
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
        const original = { ...action.subscription, monthly_cost: normalizeAmount(action.subscription.monthly_cost) };
        body = Object.fromEntries(Object.entries(body).filter(([field, value]) => value !== original[field]));
        if (Object.keys(body).length === 0) {
            closeDialog();
            setDashboardStatus("Изменений нет.");
            return;
        }
    }
    const mutation = ++latestMutation;
    setDialogBusy(true);
    try {
        const response = await performAction(action, account, body);
        if (session !== account) return;
        setDashboardStatus();
        closeDialog();
        const subscriptions = await loadDashboard();
        if (session === account && latestMutation === mutation) {
            setDashboardStatus(successMessage(action, response, subscriptions));
        }
    } catch (error) {
        if (session !== account) return;
        if (error.status === 401) {
            showAuth("Сессия завершилась. Войдите снова.");
        } else if (error.status === 409 && action.kind === "pay") {
            closeDialog();
            await loadDashboard();
            if (session === account && latestMutation === mutation) {
                setDashboardStatus("Данные платежа изменились. Проверьте текущую сумму и дату перед новым подтверждением.", true);
            }
        } else {
            setDialogBusy(false);
            const field = dialogForm.elements.namedItem(error.field) ||
                (error.status === 409 && action.kind === "edit" ? dateInput : null);
            showFormError(dialogForm, error.message, field);
            if (!field) dialogSubmit.focus();
        }
    } finally {
        if (currentAction === action) setDialogBusy(false);
    }
});

const restored = readSession();
if (restored) showDashboard(restored);
else showAuth("", false);
