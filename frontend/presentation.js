"use strict";

let presentation = false;
let latestDashboard = null;
let brands = [];
const brandPicker = document.getElementById("subscription-brand");
const sourceInput = document.getElementById("subscription-source");
const trialInput = document.getElementById("subscription-trial");

function neutralName(id) {
    return tr`Подписка №${id}`;
}

// Mask before building rows, dialogs, links and accessible names.
function visibleSubscription(item) {
    if (!presentation) return item;
    return {
        ...item, name: neutralName(item.id), category: tr("Категория скрыта"),
        brand_key: null, brand_mode: "none", payment_source: null,
    };
}

function visiblePayment(item) {
    if (!presentation) return item;
    return { ...item, subscription_name: neutralName(item.subscription_id), category: tr("Категория скрыта"), brand_key: null };
}

function visibleSummary(summary) {
    if (!presentation) return summary;
    return {
        ...summary,
        upcoming_rows: summary.upcoming_rows?.map(visibleSubscription),
        paid_rows: summary.paid_rows?.map(visiblePayment),
        subscription_details: summary.subscription_details?.map((info) => ({
            ...info, renewal: info.renewal && { ...info.renewal, note: "" },
        })),
    };
}

function showIdentity() {
    const email = byId("account-email");
    email.textContent = presentation ? tr("Личный кабинет") : session.email;
    if (presentation) email.removeAttribute("title");
    else email.title = session.email;
    byId("account-avatar").textContent = presentation ? "•" : session.email.slice(0, 1).toUpperCase();
}

function setPresentation(active) {
    presentation = active;
    byId("presentation-toggle").setAttribute("aria-pressed", String(active));
    byId("balance-dialog-title").textContent = "";
    byId("brand-preview").replaceChildren();
    brandPicker.replaceChildren(new Option(tr("По названию"), "auto"), new Option(tr("Без логотипа"), "none"));
    if (!active) for (const brand of brands) brandPicker.add(new Option(brand.name, brand.key));
    if (!session) return;
    showIdentity();
    if (byId("hours-result").hidden) byId("hours-list").replaceChildren();
    if (latestDashboard) {
        const { subscriptions, payments, summary } = latestDashboard;
        renderDashboard(subscriptions, payments, summary);
    }
}

function brandMark(key) {
    const mark = createElement("span", "record-mark brand-icon");
    mark.setAttribute("aria-hidden", "true");
    const brand = !presentation && brands.find((entry) => entry.key === key);
    if (!brand) {
        mark.classList.add("brand-fallback");
        return mark;
    }
    const image = new Image(24, 24);
    image.alt = "";
    image.dataset.brand = key;
    image.addEventListener("error", () => {
        image.remove();
        mark.classList.add("brand-fallback");
    }, { once: true });
    image.src = brand.icon;
    mark.append(image);
    return mark;
}

function previewBrand() {
    const preview = byId("brand-preview");
    preview.replaceChildren();
    if (presentation) return;
    const normalize = (value) => value.trim().toLowerCase().replace(/\s+/g, " ");
    const name = normalize(nameInput.value);
    const auto = brandPicker.value === "auto";
    const brand = brands.find((item) => auto
        ? [item.name, ...item.aliases].some((alias) => normalize(alias) === name)
        : item.key === brandPicker.value);
    if (brand) preview.append(brandMark(brand.key), brand.name);
    else if (!brands.length) preview.textContent = tr("Справочник временно недоступен.");
    else if (name) preview.textContent = tr("Нейтральный значок");
}

function configureExtras(subscription) {
    const editing = presentation && Boolean(subscription);
    nameInput.readOnly = categoryInput.readOnly = editing;
    for (const field of [brandPicker, sourceInput]) field.parentElement.hidden = presentation;
    brandPicker.value = subscription?.brand_mode === "manual" ? subscription.brand_key : subscription?.brand_mode ?? "auto";
    sourceInput.value = subscription?.payment_source ?? "";
    trialInput.checked = Boolean(subscription?.is_trial);
    previewBrand();
}

function appendExtraValues(body) {
    const old = currentAction.subscription;
    if (trialInput.checked !== Boolean(old?.is_trial)) body.is_trial = trialInput.checked;
    if (presentation) return;
    const source = sourceInput.value.trim() || null;
    if (source !== (old?.payment_source ?? null)) body.payment_source = source;
    const selection = brandPicker.value;
    if (!selection) return;
    const mode = ["auto", "none"].includes(selection) ? selection : "manual";
    if (mode !== (old?.brand_mode ?? "auto") || (mode === "manual" && selection !== old?.brand_key)) {
        body.brand_mode = mode;
        if (mode === "manual") body.brand_key = selection;
    }
}

function trialInfo(subscription, today) {
    const days = (Date.parse(subscription.next_payment_date) - Date.parse(today)) / 86400000;
    const unit = { one: tr("день"), few: tr("дня") }[pluralRules.select(days)] || tr("дней");
    const when = days < 0 ? tr("срок прошёл") : days ? tr`через ${days} ${unit}` : tr("сегодня");
    const label = createElement("span", "trial-info", tr`Первая оплата ${when} · ${formatDate(subscription.next_payment_date, tableDateFormat)} · ${formatMoney(subscription.monthly_cost)}`);
    label.id = `trial-${subscription.id}`;
    return label;
}

async function installPresentation() {
    brandPicker.addEventListener("change", previewBrand);
    nameInput.addEventListener("input", previewBrand);
    byId("presentation-toggle").addEventListener("click", () => {
        if (!session || dialog.open || toolView) return;
        setDashboardStatus();
        announce("dialog-announcement");
        paymentOutcome = null;
        setPresentation(!presentation);
        announce("app-announcement", presentation ? tr("Режим показа включён.") : tr("Режим показа выключен."));
    });
    try {
        const response = await fetch("/brands/catalog.json");
        if (!response.ok) return;
        brands = await response.json();
        if (presentation) return;
        for (const brand of brands) brandPicker.add(new Option(brand.name, brand.key));
        if (currentAction?.subscription?.brand_mode === "manual" && !brandPicker.value) {
            brandPicker.value = currentAction.subscription.brand_key;
        }
        if (dialog.open) previewBrand();
        if (latestDashboard) {
            const { subscriptions, payments, summary } = latestDashboard;
            renderDashboard(subscriptions, payments, summary);
        }
    } catch {
        // A missing optional catalog must not block the ledger.
    }
}
