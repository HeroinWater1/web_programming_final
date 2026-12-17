"use strict";

// Keep fractions until the last step, even for the total of many receipts.
function workTime(amount, rate) {
    const minutes = (amount * 60n + rate / 2n) / rate;
    if (amount && !minutes) return tr("меньше минуты");
    if (minutes < 60n) return tr`${minutes} мин`;
    return tr`${minutes / 60n} ч` + (minutes % 60n ? tr` ${minutes % 60n} мин` : "");
}

function toggleHours(open) {
    byId("hours-toggle").setAttribute("aria-expanded", String(open));
    byId("hours-toggle").textContent = open ? tr("Скрыть часы") : tr("Показать в часах");
    byId("hours-result").hidden = !open;
}

function resetHours() {
    byId("hours-form").reset();
    byId("hourly-rate").removeAttribute("aria-invalid");
    setNotice("rate-error");
    toggleHours(false);
    for (const id of ["hours-list", "hours-bar", "hours-total"]) byId(id).replaceChildren();
}

function showHours(speak = false) {
    const input = byId("hourly-rate");
    const value = input.value.replace(/\s/g, "");
    const rate = /^\d{1,10}([,.]\d{1,2})?$/.test(value) ? minorUnits(value) : 0n;
    if (!rate) {
        setNotice("rate-error", tr("Введите ставку больше нуля, например 1 840,50."));
        input.setAttribute("aria-invalid", "true");
        toggleHours(false);
        if (speak) input.focus();
        return;
    }
    const rows = [...toolsSnapshot.paid].sort((a, b) => Number(minorUnits(b.amount) - minorUnits(a.amount)));
    const total = rows.reduce((sum, row) => sum + minorUnits(row.amount), 0n);
    const title = total ? workTime(total, rate) + tr(" работы") : tr("В этом месяце ещё нет оплат.");
    byId("hours-total").textContent = title;
    const bar = byId("hours-bar");
    const list = byId("hours-list");
    bar.replaceChildren();
    list.replaceChildren();
    rows.forEach((payment, index) => {
        const amount = minorUnits(payment.amount);
        const segment = createElement("span", "hours-segment");
        segment.style.flexGrow = String(amount);
        const row = createElement("li");
        row.dataset.paymentId = payment.id;
        row.append(createElement("span", "", payment.subscription_name), createElement("strong", "", workTime(amount, rate)));
        const tone = ["var(--mint)", "var(--warm)", "#adcbff", "#f3b3cd"][index % 4];
        for (const part of [row, segment]) part.style.setProperty("--tone", tone);
        bar.append(segment);
        list.append(row);
    });
    toggleHours(true);
    if (speak) announce("app-announcement", title);
}

function installHours() {
    byId("hours-form").addEventListener("submit", (event) => {
        event.preventDefault();
        if (byId("hours-result").hidden) showHours(true);
        else toggleHours(false);
    });
    byId("hourly-rate").addEventListener("input", (event) => {
        event.target.removeAttribute("aria-invalid");
        setNotice("rate-error");
        toggleHours(false);
    });
}

function buildRewind(content) {
    const { month, paid, summary } = toolsSnapshot;
    const last = Number(summary.as_of.slice(-2));
    const day = toolField("rewind-day", tr("Оплаты с начала месяца по выбранный день"), "range", { min: 1, max: last, value: last });
    const date = createElement("time");
    const total = createElement("output", "tool-total");
    total.id = "rewind-total";
    const list = itemList("rewind-list");
    const render = () => {
        date.dateTime = month + "-" + day.input.value.padStart(2, "0");
        date.textContent = formatDate(date.dateTime);
        day.input.setAttribute("aria-valuetext", date.textContent);
        const rows = paid.filter((row) => row.paid_on <= date.dateTime);
        total.textContent = formatMinorUnits(rows.reduce((sum, row) => sum + minorUnits(row.amount), 0n));
        list.replaceChildren(...rows.map((row) => itemRow(row.subscription_name, formatMoney(row.amount), formatDate(row.paid_on))));
        if (!rows.length) list.append(createElement("li", "tool-empty", tr("К этому дню оплат ещё нет.")));
    };
    day.input.addEventListener("input", render);
    content.append(day.field, date, total, list);
    render();
}

function receiptKey(line) {
    const match = line.trim().match(/^(\d{4}-\d{2}-\d{2}|\d{2}\.\d{2}\.\d{4})\s+(\d{1,10}|\d{1,3}(?:[ \u00a0\u202f]\d{3}){1,3})([,.]\d{1,2})?\s*₸?$/);
    if (!match) return null;
    const [, day, whole, fraction = ""] = match;
    const date = day.includes(".") ? day.split(".").reverse().join("-") : day;
    return date + "/" + minorUnits(whole.replace(/\s/g, "") + fraction);
}

function buildReconcile(content) {
    const form = createElement("form", "tool-form");
    const lines = toolField("reconcile-text", tr("Дата оплаты и сумма в каждой строке"), "textarea", {
        rows: 5, maxlength: 30000, required: "", placeholder: "12.12.2026 2 190,00\n2026-12-12 1490…",
    });
    const submit = toolButton("reconcile-submit", tr("Сверить"), "button button-primary", "submit");
    const results = itemList("reconcile-results");
    const status = toolStatus();
    const selected = new Map();
    function render() {
        const groups = new Map();
        for (const payment of toolsSnapshot.payments) {
            const key = payment.paid_on + "/" + minorUnits(payment.amount);
            if (!groups.has(key)) groups.set(key, []);
            groups.get(key).push(payment);
        }
        const used = new Set(selected.values());
        let matched = 0;
        results.replaceChildren();
        const rows = lines.input.value.split(/\r?\n/).filter((line) => line.trim());
        rows.forEach((line, index) => {
            const key = receiptKey(line);
            const options = (groups.get(key) || []).filter(({ id }) => selected.get(index) === id || !used.has(id));
            const row = createElement("li", "reconcile-row");
            row.append(createElement("span", "tool-list-info", key ? line : tr`Строка ${index + 1} · Проверьте дату и сумму`));
            const label = (item) => tr`${item.subscription_name} · срок ${formatDate(item.scheduled_for, tableDateFormat)} · №${item.id}`;
            const payment = selected.has(index) ? options.find(({ id }) => id === selected.get(index)) : options.length === 1 && options[0];
            if (payment) {
                used.add(payment.id);
                matched++;
                row.append(createElement("strong", "", tr("Найдена квитанция")), label(payment));
            } else if (!options.length) {
                row.append(createElement("strong", "", tr("Нет совпадения")));
            } else {
                row.append(createElement("strong", "", tr("Выберите квитанцию")));
                for (const option of options) {
                    const button = toolButton("", label(option));
                    button.addEventListener("click", () => {
                        selected.set(index, option.id);
                        render();
                        const updated = results.children[index];
                        updated.tabIndex = -1;
                        updated.focus();
                    });
                    row.append(button);
                }
            }
            results.append(row);
        });
        updateToolStatus(status, rows.length ? tr`Сопоставлено ${matched} из ${rows.length}. Повторная сверка сбросит выбор.` : tr("Введите хотя бы одну строку."), !rows.length);
    }
    form.addEventListener("submit", (event) => {
        event.preventDefault();
        selected.clear();
        render();
    });
    lines.input.addEventListener("input", () => {
        results.replaceChildren();
        updateToolStatus(status);
    });
    form.append(lines.field, submit, status);
    content.append(createElement("p", "dialog-description", tr("Сверка не изменяет историю. Используйте только дату и сумму, без реквизитов карты.")), form, results);
}
