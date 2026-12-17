"use strict";

function voidButton(payment) {
    const button = toolButton(`void-payment-${payment.id}`, tr("Аннулировать"), "text-button void-button");
    button.setAttribute("aria-haspopup", "dialog");
    button.setAttribute("aria-label", tr`Аннулировать оплату «${payment.subscription_name}» за ${formatDate(payment.scheduled_for)}`);
    button.addEventListener("click", () => openBalanceTool(button, tr("Аннулировать оплату?"), (content) => {
        const status = toolStatus();
        const confirm = toolButton("void-confirm", tr("Аннулировать оплату"), "button button-danger");
        content.append(
            createElement("p", "tool-total", `${payment.subscription_name} · ${formatMoney(payment.amount)}`),
            createElement("p", "", tr`Оплата от ${formatDate(payment.paid_on)} останется в истории с пометкой об аннулировании. Плановая дата вернётся на ${formatDate(payment.scheduled_for)}`),
            createElement("p", "tool-empty", tr("Это исправит запись в трекере. Деньги на карту не возвращаются.")),
            confirm, status,
        );
        confirm.addEventListener("click", () => submitTool(confirm, status, tr("Аннулируем…"), async () => {
            if (!await requestTool(`/payments/${payment.id}/void`, { method: "POST" })) return;
            closeBalanceTool(false);
            paymentOutcome = null;
            setDashboardStatus(tr("Оплата аннулирована. Квитанция осталась в истории."), { focus: true });
            await loadDashboard({ announceProgress: false });
        }));
    }));
    return button;
}

function buildArchive(content) {
    const status = toolStatus();
    const list = itemList("archive-list");
    const load = toolButton("archive-load", tr("Обновить архив"));
    content.append(list, status, load);
    function restore(subscription) {
        const form = createElement("form", "tool-form");
        const date = toolField("restore-date", tr("Ближайшая дата платежа"), "text", { required: "" });
        setupDateInput(date.input);
        date.input.value = dmyDate(subscription.next_payment_date);
        const submit = toolButton("restore-submit", tr("Вернуть подписку"), "button button-primary", "submit");
        const back = toolButton("restore-back", tr("Назад к архиву"));
        back.addEventListener("click", () => {
            form.remove();
            list.hidden = load.hidden = false;
            updateToolStatus(status);
            byId(`restore-${subscription.id}`).focus();
        });
        form.append(
            createElement("h3", "", subscription.name),
            createElement("p", "dialog-description", tr`Каждый месяц ${subscription.billing_day}-го числа. В короткие месяцы — в последний день. История сохранится.`),
            date.field, submit, back,
        );
        list.hidden = load.hidden = true;
        content.prepend(form);
        date.input.focus();
        form.addEventListener("submit", (event) => {
            event.preventDefault();
            void submitTool(submit, status, tr("Возвращаем подписку…"), async () => {
                back.disabled = true;
                try {
                    const saved = await requestTool(`/subscriptions/${subscription.id}/restore`, {
                        method: "POST", body: { next_payment_date: isoDate(date.input.value) },
                    });
                    if (!saved) return;
                    closeBalanceTool();
                    paymentOutcome = null;
                    setDashboardStatus(tr`Подписка возвращена. Следующая оплата — ${formatDate(saved.next_payment_date)}`);
                    await loadDashboard({ announceProgress: false });
                } finally {
                    back.disabled = false;
                }
            });
        });
    }
    function refresh() {
        return submitTool(load, status, tr("Загружаем архив…"), async () => {
            const items = await requestTool("/subscriptions?archived=true");
            if (!items) return;
            list.replaceChildren(...items.map(visibleSubscription).map((subscription) => {
                const row = subscriptionItem(subscription);
                const button = toolButton(`restore-${subscription.id}`, tr("Вернуть"));
                button.setAttribute("aria-label", tr`Вернуть «${subscription.name}»`);
                button.addEventListener("click", () => restore(subscription));
                row.append(button);
                return row;
            }));
            updateToolStatus(status, items.length ? "" : tr("В архиве пока нет подписок."));
        });
    }
    load.addEventListener("click", refresh);
    void refresh();
}

function buildMove(content) {
    if (presentation) {
        content.append(createElement("p", "tool-empty", tr("Чтобы увидеть ярлыки карт, выключите режим показа.")));
        return;
    }
    const from = toolField("move-from", tr("Прежняя карта"), "select");
    const target = toolField("move-to", tr("Ярлык новой карты"), "text", { maxlength: 60, placeholder: tr("Например, Резервная…") });
    const count = createElement("p", "tool-total");
    count.id = "move-count";
    const list = itemList("move-list");
    const status = toolStatus();
    function render() {
        const items = toolsSnapshot.subscriptions.filter((item) => (item.payment_source ?? "") === from.input.value);
        count.textContent = tr`Осталось перевести: ${items.length}`;
        list.replaceChildren(...items.map((subscription) => {
            const row = itemRow(subscription.name, formatMoney(subscription.monthly_cost));
            const button = toolButton(`move-${subscription.id}`, tr("Уже сменил"));
            button.setAttribute("aria-label", tr`Уже сменил карту для «${subscription.name}»`);
            button.addEventListener("click", () => submitTool(button, status, tr("Сохраняем ярлык…"), async () => {
                const source = target.input.value.trim();
                if (!source || source === from.input.value) {
                    updateToolStatus(status, tr("Укажите новый ярлык карты."), true);
                    target.input.focus();
                    return;
                }
                const saved = await requestTool(`/subscriptions/${subscription.id}`, {
                    method: "PATCH", body: { payment_source: source },
                });
                if (!saved) return;
                const view = toolView;
                const snapshot = await loadDashboard({ announceProgress: false });
                if (view !== toolView) return;
                if (!snapshot) {
                    updateToolStatus(status, tr("Ярлык сохранён. Закройте окно и повторите загрузку."), true);
                    return;
                }
                if (![...from.input.options].some((option) => option.value === source)) from.input.add(new Option(source, source));
                render();
                updateToolStatus(status, count.textContent);
                (list.querySelector("button") ?? from.input).focus();
            }));
            row.append(button);
            return row;
        }));
    }
    const sources = new Set(toolsSnapshot.subscriptions.map((item) => item.payment_source ?? ""));
    if (!sources.size) {
        content.append(createElement("p", "tool-empty", tr("Сначала добавьте подписку.")));
        return;
    }
    for (const source of sources) from.input.add(new Option(source || tr("Без ярлыка"), source));
    from.input.addEventListener("change", () => {
        updateToolStatus(status);
        render();
    });
    content.append(createElement("p", "dialog-description", tr("Сначала смените карту в самом сервисе. Здесь хранится только ярлык, без номера карты.")), from.field, target.field, count, list, status);
    render();
}

function buildBatch(content) {
    const status = toolStatus();
    const choices = createElement("fieldset", "comparison-choices");
    choices.append(createElement("legend", "", tr("Какие подписки вы уже оплатили?")));
    const subscriptions = toolsSnapshot.subscriptions;
    if (!subscriptions.length) {
        content.append(createElement("p", "tool-empty", tr("Нет активных подписок.")));
        return;
    }
    for (const subscription of subscriptions) {
        const label = createElement("label", "compare-option");
        const option = createElement("input");
        option.id = `batch-${subscription.id}`;
        option.type = "checkbox";
        label.append(option, createElement("span", "", `${subscription.name} · ${formatMoney(subscription.monthly_cost)}`));
        choices.append(label);
    }
    const review = toolButton("batch-review", tr("Проверить оплаты"), "button button-primary");
    content.append(choices, review, status);
    review.addEventListener("click", () => {
        const selected = subscriptions.filter(({ id }) => byId(`batch-${id}`).checked);
        if (!selected.length) {
            updateToolStatus(status, tr("Выберите хотя бы одну подписку."), true);
            return;
        }
        const heading = createElement("h3", "", tr("Проверьте плановые даты и суммы"));
        heading.tabIndex = -1;
        const list = itemList("batch-preview");
        const results = itemList("batch-results");
        const confirm = toolButton("batch-confirm", tr("Подтвердить оплаты"), "button button-primary");
        const retry = toolButton("batch-retry", tr("Повторить нерешённые"));
        const recheck = toolButton("batch-recheck", tr("Проверить квитанции ещё раз"));
        const back = toolButton("batch-back", tr("Изменить выбор"));
        retry.hidden = recheck.hidden = true;
        const rows = selected.map((item) => {
            const row = itemRow(item.name, formatMoney(item.monthly_cost), formatDate(item.next_payment_date, tableDateFormat));
            row.querySelector("strong").prepend(brandMark(item.brand_key));
            row.dataset.subscriptionId = item.id;
            list.append(row);
            return { item, row, done: false };
        });
        updateToolStatus(status);
        content.replaceChildren(heading, list, results, confirm, back, status, recheck, retry);
        heading.focus();
        back.addEventListener("click", () => {
            content.replaceChildren(choices, review, status);
            review.focus();
        });
        async function record() {
            const view = toolView;
            const account = view.account;
            let uncertain = false;
            paymentOutcome = null;
            setDashboardStatus();
            back.hidden = retry.hidden = confirm.hidden = true;
            heading.textContent = tr("Результаты записи");
            heading.focus();
            updateToolStatus(status, tr("Записываем оплаты…"));
            for (const entry of rows) {
                if (view !== toolView) break;
                if (entry.done) continue;
                const { item } = entry;
                try {
                    // Escape stops the remaining queue. The in-flight write may already
                    // have committed, so await its response before refreshing the ledger.
                    const response = await api(`/subscriptions/${item.id}/payments`, {
                        method: "POST", account, signal: AbortSignal.timeout(paymentTimeout),
                        body: { scheduled_for: item.next_payment_date, expected_amount: normalizeAmount(item.monthly_cost) },
                    });
                    entry.receipt = response.data;
                    entry.createdId = response.status === 201 ? response.data.id : null;
                } catch (error) {
                    if (session !== account) return;
                    if (error.status === 401) {
                        showAuth(tr("Сессия завершилась. Войдите снова."));
                        return;
                    }
                    if (!error.status || error.status >= 500) uncertain = true;
                    entry.error = error.status && error.status < 500 ? error.message : "";
                }
            }
            if (session === account) await checkReceipts(view, uncertain);
        }
        async function checkReceipts(view, uncertain) {
            const account = view.account;
            recheck.hidden = true;
            if (view === toolView) {
                heading.focus();
                updateToolStatus(status, tr("Проверяем квитанции…"));
            }
            const snapshot = await loadDashboard({ announceProgress: false });
            if (session !== account) return;
            if (view !== toolView) {
                const warning = uncertain || !snapshot;
                setDashboardStatus(warning
                    ? tr("Ответ получен не для всех оплат. Проверьте историю перед повторной записью.")
                    : tr("Запись завершена для отправленных позиций. Проверьте историю платежей."),
                    { error: warning, href: "#history-heading", label: tr("Перейти к истории") });
                return;
            }
            for (const entry of rows) {
                const { item, row } = entry;
                const receipt = snapshot ? snapshot.payments.find((p) =>
                    !p.voided_on && p.subscription_id === item.id && p.scheduled_for === item.next_payment_date
                ) : entry.receipt;
                entry.done = Boolean(receipt);
                let message = entry.error || tr("Не записан");
                if (receipt) {
                    message = entry.createdId === receipt.id ? tr("Платёж записан") : tr("Квитанция найдена");
                    row.querySelector(".tool-money").textContent = formatMoney(receipt.amount);
                } else if (!snapshot) {
                    message = tr("Не удалось проверить запись. Повторите проверку квитанций.");
                } else if (entry.receipt) {
                    message = tr("Действующая квитанция не найдена. Проверьте историю.");
                }
                entry.receipt = receipt;
                row.querySelector(".batch-status")?.remove();
                row.append(createElement("strong", "tool-list-info batch-status", message));
                results.append(row);
            }
            const count = rows.filter((entry) => entry.done).length;
            updateToolStatus(status, tr`Подтверждено ${count} из ${rows.length}.`, count !== rows.length);
            retry.hidden = !snapshot || count === rows.length;
            recheck.hidden = Boolean(snapshot);
        }
        recheck.addEventListener("click", () => checkReceipts(toolView, true));
        confirm.addEventListener("click", record);
        retry.addEventListener("click", record);
    });
}
