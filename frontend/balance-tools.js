"use strict";

let toolsSnapshot = null;
let toolView = null;
const comparisonIds = new Set();
const calendarWeekdays = [tr("Пн"), tr("Вт"), tr("Ср"), tr("Чт"), tr("Пт"), tr("Сб"), tr("Вс")];

function updateBalanceTools(subscriptions, payments, summary) {
    const month = summary.as_of.slice(0, 7);
    toolsSnapshot = {
        subscriptions,
        voidable: new Set(subscriptions.map((item) => item.voidable_payment_id)),
        payments: payments.filter((item) => !item.voided_on),
        summary,
        month,
        paid: (summary.paid_rows ?? payments).filter((payment) => !payment.voided_on && payment.paid_on.startsWith(month)),
        upcoming: scenario.upcoming,
        details: new Map((summary.subscription_details ?? []).map((item) => [item.subscription_id, item])),
    };
    const active = new Set(subscriptions.map(({ id }) => id));
    for (const id of comparisonIds) if (!active.has(id)) comparisonIds.delete(id);
}

function toolButton(id, label, className = "button button-secondary", type = "button") {
    const button = createElement("button", className, label);
    if (id) button.id = id;
    button.type = type;
    return button;
}

function toolSection(title) {
    const section = createElement("section", "balance-tool-section");
    section.append(createElement("h3", "", title));
    return section;
}

function toolField(id, label, type, attrs = {}) {
    const field = createElement("div", "field");
    const title = createElement("label", "", label);
    title.htmlFor = id;
    const input = createElement(["select", "textarea"].includes(type) ? type : "input");
    input.id = id;
    input.name = id;
    input.autocomplete = "off";
    if (input.tagName === "INPUT") input.type = type;
    for (const [name, value] of Object.entries(attrs)) input.setAttribute(name, value);
    field.append(title, input);
    return { field, input };
}

// Native date inputs follow the browser locale, so day-first order needs a text field.
function isoDate(text) {
    const value = text.trim();
    const iso = value.match(/^(\d{4})-(\d{2})-(\d{2})$/);
    const dmy = value.match(/^(\d{1,2})[.,/-](\d{1,2})[.,/-](\d{4})$/) ?? value.match(/^(\d{2})(\d{2})(\d{4})$/);
    if (!iso && !dmy) return "";
    const [year, month, day] = iso ? iso.slice(1) : [dmy[3], dmy[2], dmy[1]];
    const result = `${year}-${month.padStart(2, "0")}-${day.padStart(2, "0")}`;
    const date = new Date(`${result}T00:00:00Z`);
    return !Number.isNaN(date.getTime()) && date.toISOString().startsWith(result) ? result : "";
}

function dmyDate(iso) {
    return iso ? iso.split("-").reverse().join(".") : "";
}

function setupDateInput(input) {
    input.placeholder = tr("дд.мм.гггг");
    input.inputMode = "decimal";
    const validate = () => input.setCustomValidity(
        !input.value || isoDate(input.value) ? "" : tr("Введите дату в формате дд.мм.гггг."));
    input.addEventListener("input", validate);
    input.addEventListener("change", validate);

    const row = document.createElement("div");
    row.className = "date-row";
    const picker = document.createElement("input");
    picker.type = "date";
    picker.className = "date-picker";
    picker.max = "9999-12-31";
    picker.tabIndex = -1;
    picker.setAttribute("aria-hidden", "true");
    const open = document.createElement("button");
    open.type = "button";
    open.className = "button button-secondary";
    open.textContent = tr("Календарь");
    open.addEventListener("click", () => {
        if (input.disabled || input.readOnly) return;
        picker.min = input.min;
        picker.value = isoDate(input.value);
        picker.showPicker();
    });
    picker.addEventListener("change", (event) => {
        event.stopPropagation();
        input.value = dmyDate(picker.value);
        input.dispatchEvent(new Event("input", { bubbles: true }));
    });
    input.replaceWith(row);
    row.append(input, open, picker);
}

function toolStatus() {
    const status = createElement("p", "tool-status");
    status.setAttribute("role", "status");
    status.setAttribute("aria-atomic", "true");
    return status;
}

function updateToolStatus(status, message = "", error = false) {
    status.textContent = message;
    status.classList.toggle("tool-error", error);
}

function itemList(id) {
    const list = createElement("ul", "tool-list");
    list.id = id;
    return list;
}

function itemRow(name, amount, extra) {
    const row = createElement("li", "tool-list-row");
    row.append(createElement("strong", "", name), createElement("span", "tool-money", amount));
    if (extra) row.append(createElement("span", "tool-list-info", extra));
    return row;
}

function fullAndShare(subscription) {
    return tr`Общий платёж ${formatMoney(subscription.monthly_cost)}. Моя доля ${formatMoney(subscription.personal_share ?? subscription.monthly_cost)}.`;
}

function subscriptionItem(subscription) {
    const date = formatDate(subscription.next_payment_date);
    const row = itemRow(subscription.name, tr`Общий платёж ${formatMoney(subscription.monthly_cost)}`, date);
    row.append(createElement("span", "tool-list-info", tr`Моя доля ${formatMoney(subscription.personal_share ?? subscription.monthly_cost)}`));
    return row;
}

function toolDate(iso) {
    const date = createElement("time", "", formatDate(iso, tableDateFormat));
    date.dateTime = iso;
    return date;
}

function openBalanceTool(trigger, title, render) {
    if (!session || !toolsSnapshot || byId("balance-dialog").open || dialog.open) return;
    const content = byId("balance-dialog-content");
    toolView = { trigger, account: session, controller: new AbortController() };
    byId("balance-dialog-title").textContent = title;
    content.replaceChildren();
    render(content);
    byId("balance-dialog").showModal();
    byId("balance-dialog-title").focus();
}

function closeBalanceTool(restoreFocus = true) {
    const panel = byId("balance-dialog");
    const trigger = toolView?.trigger;
    toolView?.controller.abort();
    toolView = null;
    if (panel.open) panel.close();
    byId("balance-dialog-content").replaceChildren();
    if (restoreFocus && trigger) {
        const target = byId(trigger.id);
        (target && !target.closest("[hidden]") ? target : addButton).focus();
    }
}

function clearBalanceTools() {
    closeBalanceTool(false);
    toolsSnapshot = null;
    comparisonIds.clear();
}

async function requestTool(path, options = {}) {
    const view = toolView;
    const timeout = AbortSignal.timeout(dashboardTimeout);
    try {
        const response = await api(path, { ...options, account: view.account, signal: AbortSignal.any([view.controller.signal, timeout]) });
        return toolView === view ? response.data : null;
    } catch (error) {
        if (toolView !== view) return null;
        if (error.status === 401) {
            showAuth(tr("Сессия завершилась. Войдите снова."));
            return null;
        }
        if (timeout.aborted) throw new ApiError(tr("Время ожидания истекло. Попробуйте ещё раз."));
        throw error;
    }
}

async function submitTool(button, status, pending, operation) {
    if (button.getAttribute("aria-disabled") === "true") return;
    button.setAttribute("aria-disabled", "true");
    button.setAttribute("aria-busy", "true");
    updateToolStatus(status, pending);
    try {
        await operation();
    } catch (error) {
        updateToolStatus(status, error.message, true);
    } finally {
        button.removeAttribute("aria-disabled");
        button.removeAttribute("aria-busy");
    }
}

function buildBreakdown(content, type) {
    const { paid, upcoming, summary } = toolsSnapshot;
    const isPaid = type === "paid";
    const rows = isPaid ? paid : upcoming;
    const total = isPaid ? summary.paid_this_month : summary.upcoming_this_month;
    const list = itemList(`${type}-breakdown-list`);
    const explanation = isPaid ? tr("Платежи по фактической дате оплаты в этом месяце.") : tr("По одному ближайшему платежу на подписку с сегодняшнего дня до конца месяца.");
    content.append(createElement("p", "dialog-description", explanation));
    if (rows.length) {
        for (const payment of rows) {
            if (isPaid) {
                const row = itemRow(payment.subscription_name, formatMoney(payment.amount));
                const dates = createElement("span", "tool-list-info");
                dates.append(tr("Плановая дата "), toolDate(payment.scheduled_for), tr(". Оплачено "), toolDate(payment.paid_on), ".");
                row.append(dates);
                list.append(row);
            } else {
                list.append(subscriptionItem(payment));
            }
        }
        content.append(list);
    } else {
        content.append(createElement("p", "tool-empty", isPaid ? tr("За этот месяц оплат пока нет.") : tr("До конца месяца платежей нет.")));
    }
    content.append(createElement("p", "tool-total", tr`Итого ${formatMoney(total)}`));
}

function buildCalendar(content) {
    const { upcoming, month, summary } = toolsSnapshot;
    const days = new Map();
    for (const subscription of upcoming) {
        const date = subscription.next_payment_date;
        if (!days.has(date)) days.set(date, []);
        days.get(date).push(subscription);
    }
    content.append(createElement("p", "dialog-description", formatDate(summary.as_of, monthFormat)));
    if (!days.size) {
        content.append(createElement("p", "tool-empty", tr("До конца месяца платежей нет.")));
        return;
    }
    const calendar = createElement("div", "billing-calendar");
    for (const day of calendarWeekdays) {
        const heading = createElement("span", "calendar-weekday", day);
        heading.setAttribute("aria-hidden", "true");
        calendar.append(heading);
    }
    const selected = createElement("section", "balance-tool-section");
    const title = createElement("h3", "", tr("Выберите день"));
    const list = itemList("calendar-day-list");
    const status = toolStatus();
    status.classList.add("sr-only");
    selected.append(title, list, status);
    list.hidden = true;
    let currentButton;
    const last = new Date(`${month}-01T00:00:00Z`);
    last.setUTCMonth(last.getUTCMonth() + 1, 0);
    const first = new Date(`${month}-01T00:00:00Z`);
    for (let day = 1; day <= last.getUTCDate(); day += 1) {
        const date = `${month}-${String(day).padStart(2, "0")}`;
        const payments = days.get(date);
        const column = (first.getUTCDay() + day + 5) % 7 + 1;
        const sum = formatMinorUnits((payments || []).reduce((total, payment) => total + minorUnits(payment.monthly_cost), 0n));
        const cell = payments ? toolButton(`calendar-day-${date}`, "", "calendar-day") : createElement("span", "calendar-idle", String(day));
        cell.style.setProperty("--calendar-column", column);
        if (payments) {
            cell.append(createElement("span", "calendar-day-date", formatDate(date, receiptDateFormat)), createElement("strong", "tool-money", sum));
            cell.setAttribute("aria-pressed", "false");
            cell.setAttribute("aria-controls", "calendar-day-list");
            cell.addEventListener("click", () => {
                currentButton?.setAttribute("aria-pressed", "false");
                currentButton = cell;
                cell.setAttribute("aria-pressed", "true");
                title.textContent = `${formatDate(date, receiptDateFormat)} · ${sum}`;
                list.hidden = false;
                list.replaceChildren(...payments.map(subscriptionItem));
                updateToolStatus(status, `${title.textContent}. ${subscriptionCount(payments.length)}.`);
            });
        } else cell.setAttribute("aria-hidden", "true");
        calendar.append(cell);
    }
    content.append(calendar, selected);
}

function buildBudget(content) {
    const { month, summary } = toolsSnapshot;
    const form = createElement("form", "tool-form");
    const date = toolField("budget-month", tr("Месяц"), "month", { required: "", max: "9999-12" });
    const amount = toolField("budget-amount", tr("Лимит, ₸"), "text", {
        inputmode: "decimal", maxlength: "13", pattern: "[0-9]{1,10}([.,][0-9]{1,2})?", required: "",
    });
    const load = toolButton("budget-load", tr("Показать месяц"));
    const save = toolButton("budget-save", tr("Сохранить лимит"), "button button-primary", "submit");
    const totals = createElement("div", "tool-metrics");
    const status = toolStatus();
    let loadedMonth;
    let saving = false;
    let requestId = 0;
    date.input.value = month;
    function applyBudget(budget) {
        loadedMonth = budget.month;
        amount.input.value = budget.limit == null ? "" : budget.limit.replace(".", ",");
        const balance = budget.remaining == null ? null : minorUnits(budget.remaining);
        const result = createElement("strong", "tool-money", balance == null ? tr("Лимит ещё не задан") : formatMinorUnits(balance < 0n ? -balance : balance));
        result.id = "budget-remaining";
        totals.replaceChildren(
            createElement("p", "", tr`Оплачено ${formatMoney(budget.paid)}`),
            createElement("p", "", tr`Предстоит ${formatMoney(budget.upcoming)}`),
            createElement("p", "", balance == null ? tr("Прогноз") : balance < 0n ? tr("Превышение") : tr("Прогнозный остаток")), result,
        );
        save.disabled = false;
    }
    async function loadMonth() {
        if (!date.input.reportValidity() || saving) return;
        const selected = date.input.value;
        const request = ++requestId;
        save.disabled = true;
        load.setAttribute("aria-busy", "true");
        updateToolStatus(status, tr("Загружаем лимит…"));
        try {
            const budget = await requestTool(`/limits/${selected}`);
            if (!budget || request !== requestId || date.input.value !== selected) return;
            applyBudget(budget);
            updateToolStatus(status);
        } catch (error) {
            if (request === requestId && date.input.value === selected) updateToolStatus(status, error.message, true);
        } finally {
            if (request === requestId) load.removeAttribute("aria-busy");
        }
    }
    date.input.addEventListener("change", () => {
        amount.input.value = "";
        totals.replaceChildren();
        void loadMonth();
    });
    load.addEventListener("click", loadMonth);
    form.addEventListener("submit", (event) => {
        event.preventDefault();
        if (date.input.value !== loadedMonth || save.disabled || saving) return;
        void submitTool(save, status, tr("Сохраняем лимит…"), async () => {
            saving = true;
            date.input.readOnly = true;
            load.disabled = true;
            try {
                const budget = await requestTool(`/limits/${loadedMonth}`, { method: "PUT", body: { amount: normalizeAmount(amount.input.value) } });
                if (!budget) return;
                if (budget.month === month) summary.budget = budget;
                applyBudget(budget);
                updateToolStatus(status, tr("Лимит сохранён."));
            } finally {
                saving = false;
                date.input.readOnly = false;
                load.disabled = false;
            }
        });
    });
    form.append(date.field, load, totals, amount.field, save, status);
    content.append(createElement("p", "dialog-description", tr("Просроченные платежи в прогноз лимита не входят.")), form);
    if (summary.budget) applyBudget(summary.budget);
    else void loadMonth();
}

function buildCompare(content) {
    const { subscriptions, details } = toolsSnapshot;
    if (!subscriptions.length) {
        content.append(createElement("p", "tool-empty", tr("Добавьте подписки, чтобы сравнить их.")));
        return;
    }
    const choices = createElement("fieldset", "comparison-choices");
    choices.append(createElement("legend", "", tr("Подписки для сравнения")));
    const total = createElement("p", "tool-total");
    const amount = createElement("strong", "tool-money");
    amount.id = "compare-total";
    total.append(tr("Всего за месяц "), amount);
    const result = createElement("div", "comparison-result");
    result.id = "compare-result";
    const status = toolStatus();
    status.classList.add("sr-only");
    function render(speak = false) {
        const selected = subscriptions.filter(({ id }) => comparisonIds.has(id));
        amount.textContent = formatMinorUnits(selected.reduce((sum, item) => sum + minorUnits(item.monthly_cost), 0n));
        if (!selected.length) {
            result.replaceChildren(createElement("p", "tool-empty", tr("Выберите подписки для сравнения.")));
        } else {
            result.replaceChildren(...selected.map((item) => {
                const card = toolSection(item.name);
                const usage = details.get(item.id);
                card.append(
                    createElement("p", "tool-money", formatMoney(item.monthly_cost)),
                    createElement("p", "", tr`Ближайший платёж ${formatDate(item.next_payment_date)}`),
                    createElement("p", "", tr`Использований в этом месяце: ${usage?.usage_count ?? 0}`),
                    createElement("p", "", usage?.cost_per_use != null ? tr`${formatMoney(usage.cost_per_use)} за использование` : tr("Пока без использований")),
                );
                if (item.personal_share != null) card.append(createElement("p", "", tr`Моя доля ${formatMoney(item.personal_share)}`));
                return card;
            }));
        }
        if (speak) updateToolStatus(status, tr`${subscriptionCount(selected.length)}. Всего за месяц ${amount.textContent}.`);
    }
    for (const subscription of subscriptions) {
        const label = createElement("label", "compare-option");
        const checkbox = createElement("input", "comparison-check");
        checkbox.type = "checkbox";
        checkbox.id = `compare-subscription-${subscription.id}`;
        checkbox.checked = comparisonIds.has(subscription.id);
        checkbox.addEventListener("change", () => {
            if (checkbox.checked) comparisonIds.add(subscription.id);
            else comparisonIds.delete(subscription.id);
            render(true);
        });
        label.append(checkbox, createElement("span", "", subscription.name));
        choices.append(label);
    }
    content.append(choices, total, result, status);
    render();
}

function subscriptionDetailsButton(subscription) {
    const button = toolButton(`subscription-details-${subscription.id}`, tr("Детали"), "button button-secondary subscription-details-button");
    button.setAttribute("aria-label", tr`Детали «${subscription.name}»`);
    button.setAttribute("aria-haspopup", "dialog");
    button.addEventListener("click", () => openBalanceTool(button, subscription.name, (content) => buildSubscriptionDetails(content, subscription)));
    return button;
}

function buildSubscriptionDetails(content, subscription) {
    const { details } = toolsSnapshot;
    const info = details.get(subscription.id) ?? { usage_count: 0, cost_per_use: null, renewal: null, review_due_on: null, overdue_count: 0 };
    details.set(subscription.id, info);
    content.append(createElement("p", "dialog-description", fullAndShare(subscription)));
    if (subscription.next_payment_date < toolsSnapshot.summary.as_of) content.append(buildOverdue(subscription, info));
    content.append(buildUsage(subscription, info), buildRenewal(subscription, info), buildPriceHistory(subscription));
}

function buildOverdue(subscription, info) {
    const section = toolSection(tr("Пропущенные периоды"));
    const count = createElement("p", "", tr`Открытых периодов: ${info.overdue_count}`);
    const forecast = nextMonthlyDate(subscription.next_payment_date, subscription.billing_day);
    const list = itemList("overdue-dates");
    const status = toolStatus();
    const more = toolButton("overdue-load", tr("Показать даты"));
    let offset = 0;
    const load = () => submitTool(more, status, tr("Загружаем даты…"), async () => {
        const result = await requestTool(`/subscriptions/${subscription.id}/overdue?offset=${offset}&limit=12`);
        if (!result) return;
        count.textContent = tr`Открытых периодов: ${result.count}`;
        offset = result.offset + result.dates.length;
        for (const date of result.dates) {
            const item = createElement("li", "", formatDate(date, tableDateFormat));
            list.append(item);
        }
        if (offset >= result.count || result.dates.length === 0) {
            more.hidden = true;
            if (document.activeElement === more || document.activeElement === document.body) {
                section.querySelector("h3").tabIndex = -1;
                section.querySelector("h3").focus();
            }
        } else {
            more.textContent = tr("Показать ещё");
        }
        updateToolStatus(status, result.count ? tr`Показано ${offset} из ${result.count}.` : tr("Открытых периодов нет."));
    });
    more.addEventListener("click", load);
    section.append(count, createElement("p", "", tr`Следующий срок после записи: ${forecast ? formatDate(forecast, tableDateFormat) : tr("за пределами календаря")}.`), list, more, status);
    void load();
    return section;
}

function buildUsage(subscription, info) {
    const section = toolSection(tr("Цена одного использования"));
    const form = createElement("form", "tool-form");
    const count = toolField("usage-count", tr("Использований за месяц"), "number", { inputmode: "numeric", min: "0", max: "2147483647", step: "1", required: "" });
    count.input.value = info.usage_count;
    const result = createElement("p", "tool-total");
    result.id = "usage-cost";
    const save = toolButton("usage-save", tr("Сохранить использования"), "button button-primary", "submit");
    const status = toolStatus();
    function render() {
        result.textContent = info.cost_per_use != null ? tr`${formatMoney(info.cost_per_use)} за использование` : tr("Пока без использований");
    }
    render();
    form.append(count.field, save, result, status);
    section.append(createElement("p", "dialog-description", formatDate(toolsSnapshot.summary.as_of, monthFormat)), form);
    form.addEventListener("submit", (event) => {
        event.preventDefault();
        void submitTool(save, status, tr("Сохраняем число использований…"), async () => {
            const countValue = count.input.valueAsNumber;
            if (!Number.isSafeInteger(countValue) || countValue < 0) throw new ApiError(tr("Укажите целое неотрицательное число."));
            const response = await requestTool(`/subscriptions/${subscription.id}/usage`, {
                method: "PUT", body: { count: countValue, month: toolsSnapshot.month },
            });
            if (!response) return;
            info.usage_count = response.count;
            info.cost_per_use = response.cost_per_use;
            if (count.input.valueAsNumber === countValue) count.input.value = response.count;
            render();
            updateToolStatus(status, tr("Использования сохранены."));
        });
    });
    return section;
}

function buildRenewal(subscription, info) {
    const section = toolSection(tr("Решение перед продлением"));
    const form = createElement("form", "tool-form");
    const status = toolStatus();
    const result = createElement("p", "tool-total");
    result.id = "renewal-status";
    const date = toolField("renewal-date", tr("Дата новой проверки"), "text");
    setupDateInput(date.input);
    const note = toolField("renewal-note", tr("Заметка"), "textarea", { maxlength: "500", rows: "2" });
    const actions = createElement("div", "tool-actions");
    const keep = toolButton("renewal-keep", tr("Оставить"));
    const later = toolButton("renewal-later", tr("Проверить позже"), "button button-primary", "submit");
    const tomorrow = new Date(`${toolsSnapshot.summary.as_of}T00:00:00Z`);
    tomorrow.setUTCDate(tomorrow.getUTCDate() + 1);
    const min = tomorrow.toISOString().split("T")[0];
    if (!min.startsWith("+")) date.input.min = min;
    date.input.value = dmyDate(info.renewal?.review_on);
    note.input.value = info.renewal?.note ?? "";
    if (presentation) {
        note.field.hidden = true;
        form.hidden = true;
        section.append(createElement("p", "tool-empty", tr("Для изменения решения выключите режим показа.")));
    }
    function render() {
        const choice = info.renewal;
        const decided = choice ? tr` · Решение от ${formatDate(choice.decided_on, tableDateFormat)}` : "";
        if (choice?.decision === "later") result.textContent = tr`Проверить ${formatDate(choice.review_on)}${decided}`;
        else if (choice?.decision === "keep") result.textContent = tr`Оставить на этот период${decided}`;
        else if (info.review_due_on) result.textContent = tr`Проверить ${formatDate(info.review_due_on)}`;
        else result.textContent = tr("Срок проверки можно включить при редактировании подписки.");
    }
    async function save(decision, button) {
        if (keep.getAttribute("aria-disabled") === "true" || later.getAttribute("aria-disabled") === "true") return;
        if (decision === "later" && (!isoDate(date.input.value) || isoDate(date.input.value) <= toolsSnapshot.summary.as_of)) {
            updateToolStatus(status, tr("Выберите дату после сегодняшнего дня."), true);
            date.input.focus();
            return;
        }
        await submitTool(button, status, tr("Сохраняем решение…"), async () => {
            const response = await requestTool(`/subscriptions/${subscription.id}/renewal`, {
                method: "PUT",
                body: {
                    scheduled_for: subscription.next_payment_date,
                    decision,
                    review_on: decision === "later" ? isoDate(date.input.value) : null,
                    note: note.input.value.trim(),
                },
            });
            if (!response) return;
            info.renewal = response;
            if (decision === "keep") date.input.value = "";
            render();
            updateToolStatus(status, tr("Решение сохранено."));
        });
    }
    keep.addEventListener("click", () => save("keep", keep));
    form.addEventListener("submit", (event) => {
        event.preventDefault();
        void save("later", later);
    });
    actions.append(keep, later);
    form.append(date.field, note.field, actions, status);
    render();
    section.append(createElement("p", "dialog-description", tr`Плановая дата ${formatDate(subscription.next_payment_date)}`), result, form);
    return section;
}

function buildPriceHistory(subscription) {
    const section = toolSection(tr("История цен"));
    section.id = "price-history";
    const payments = toolsSnapshot.payments.filter((item) => item.subscription_id === subscription.id)
        .sort((first, second) => first.scheduled_for.localeCompare(second.scheduled_for));
    if (payments.length < 2) {
        section.append(createElement("p", "tool-empty", payments.length ? tr("Изменение цены появится после следующей квитанции.") : tr("История цен появится после записи платежей.")));
        return section;
    }
    const list = itemList("price-history-list");
    for (let index = 1; index < payments.length; index += 1) {
        const previous = payments[index - 1];
        const current = payments[index];
        const difference = minorUnits(current.amount) - minorUnits(previous.amount);
        if (difference === 0n) continue;
        const change = (amount) => `${amount > 0n ? "+" : ""}${formatMinorUnits(amount)}`;
        const range = `${formatMoney(previous.amount)} → ${formatMoney(current.amount)}`;
        list.append(itemRow(formatDate(current.scheduled_for, tableDateFormat), range,
            tr`${change(difference)} в месяц, ${change(difference * 12n)} за 12 платежей.`));
    }
    section.append(list.childElementCount ? list : createElement("p", "tool-empty", tr("В квитанциях цена пока не менялась.")));
    return section;
}

function installBalanceTools() {
    const actions = [
        ["paid-breakdown-toggle", tr("Оплачено за месяц"), (content) => buildBreakdown(content, "paid")],
        ["upcoming-breakdown-toggle", tr("Предстоит до конца месяца"), (content) => buildBreakdown(content, "upcoming")],
        ["calendar-toggle", tr("Календарь нагрузки"), buildCalendar],
        ["budget-toggle", tr("Лимит на подписки"), buildBudget],
        ["compare-toggle", tr("Сравнение подписок"), buildCompare],
        ["rewind-toggle", tr("Перемотка месяца"), buildRewind],
        ["reconcile-toggle", tr("Сверка квитанций"), buildReconcile],
        ["archive-toggle", tr("Архив подписок"), buildArchive],
        ["move-toggle", tr("Смена карты"), buildMove],
        ["batch-toggle", tr("Запись нескольких оплат"), buildBatch],
    ];
    for (const [id, title, render] of actions) {
        const button = byId(id);
        button.addEventListener("click", () => openBalanceTool(button, title, render));
    }
    byId("balance-dialog-close").addEventListener("click", () => closeBalanceTool());
    byId("balance-dialog").addEventListener("cancel", (event) => {
        event.preventDefault();
        closeBalanceTool();
    });
}
