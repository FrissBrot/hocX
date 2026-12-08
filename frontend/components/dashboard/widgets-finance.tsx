"use client";

import { forwardRef, useId, useState, type FormEvent } from "react";
import { useLocale, useTranslations } from "next-intl";

import { todayIso } from "@/components/mobile/mobile-utils";
import { DateInput } from "@/components/ui/date-input";
import { FilterTabs } from "@/components/ui/filter-tabs";
import { Select } from "@/components/ui/select";
import { useToast } from "@/contexts/toast-context";
import { browserApiFetch } from "@/lib/api/client";
import { fineTypeLabels } from "@/lib/constants/fine-types";
import { markInboxSubjectSeen, notifyInboxChanged } from "@/lib/inbox/inbox-store";
import { formatDate, formatMoney } from "@/lib/utils/format";
import type { AttendanceFineListItem } from "@/types/api";

import type { CashData, ChartData, DashboardWidget, FinesData, MyFinesData, TxData } from "./dashboard-types";
import { WidgetEmpty } from "./widget-frame";

function totalLabel(totals: { currency_label: string; amount: number }[], locale: string): string {
  return totals.map((total) => formatMoney(total.amount, total.currency_label, locale, { currencyFirst: true })).join(" · ");
}

// ── Kasse: Kontostände und Buchung erfassen ──

/** Betrag aus der Eingabe (1'234.50, 12,5); null = ungültig. */
export function parseAmountInput(value: string): number | null {
  const normalized = value.replace(/['’\s]/g, "").replace(",", ".");
  if (!/^\d+(\.\d{1,2})?$/.test(normalized)) return null;
  const amount = Number(normalized);
  return amount > 0 ? amount : null;
}

export const CashWidgetBody = forwardRef<HTMLInputElement, { widget: DashboardWidget; onChanged: () => void }>(function CashWidgetBody(
  { widget, onChanged },
  amountRef,
) {
  const t = useTranslations("dashboard");
  const locale = useLocale();
  const showToast = useToast();
  const data = widget.data as CashData;
  const canBook = widget.actions.includes("create_transaction");
  const [kind, setKind] = useState<"expense" | "income">("expense");
  const [amount, setAmount] = useState("");
  const [description, setDescription] = useState("");
  const [date, setDate] = useState(todayIso());
  const [accountId, setAccountId] = useState(data.accounts[0]?.id ?? "");
  const [saving, setSaving] = useState(false);
  const [invalid, setInvalid] = useState(false);
  const formId = useId();

  const byCurrency = new Map<string, number>();
  for (const account of data.accounts) byCurrency.set(account.currency_label, (byCurrency.get(account.currency_label) ?? 0) + Number(account.balance));
  const totals = [...byCurrency.entries()].map(([currency_label, value]) => ({ currency_label, amount: value }));

  async function submit(event: FormEvent) {
    event.preventDefault();
    const value = parseAmountInput(amount);
    if (value === null || !description.trim() || !accountId || !date) {
      setInvalid(true);
      return;
    }
    setSaving(true);
    try {
      await browserApiFetch(`/api/finance/accounts/${accountId}/transactions`, {
        method: "POST",
        body: JSON.stringify({ amount: kind === "expense" ? -value : value, description: description.trim(), transaction_date: date }),
      });
      const account = data.accounts.find((item) => item.id === accountId);
      showToast(t("cashForm.saved", { amount: formatMoney(kind === "expense" ? -value : value, account?.currency_label ?? "", locale, { currencyFirst: true }) }), "success");
      setAmount("");
      setDescription("");
      setInvalid(false);
      onChanged();
    } catch (error) {
      showToast(error instanceof Error ? error.message : t("cashForm.failed"), "error");
    } finally {
      setSaving(false);
    }
  }

  if (data.accounts.length === 0) return <WidgetEmpty id="cash" />;
  return (
    <div className="dash-cash">
      <div className="dash-total">
        <span className="dash-total-value num">{totalLabel(totals, locale)}</span>
        <span className="muted">{t("onAccounts", { count: data.accounts.length })}</span>
      </div>
      <ul className="dash-list">
        {data.accounts.map((account) => (
          <li key={account.id} className="dash-row">
            <span className="dash-row-text">
              <span className="dash-row-title">{account.name}</span>
              {account.description ? <span className="dash-row-sub">{account.description}</span> : null}
            </span>
            <span className={`dash-row-amount${Number(account.balance) < 0 ? " dash-amount-negative" : ""}`}>
              {formatMoney(account.balance, account.currency_label, locale, { currencyFirst: true })}
            </span>
          </li>
        ))}
      </ul>
      {canBook ? (
        <form className="dash-cash-form" aria-labelledby={`${formId}-title`} onSubmit={(event) => void submit(event)} noValidate>
          <h3 id={`${formId}-title`} className="dash-subtitle">
            {t("cashForm.title")}
          </h3>
          <FilterTabs
            options={[
              { value: "expense", label: t("cashForm.expense") },
              { value: "income", label: t("cashForm.income") },
            ]}
            value={kind}
            onChange={(value) => setKind(value)}
          />
          <div className="dash-cash-fields">
            <label className="field-stack">
              <span className="field-label">{t("cashForm.amount")}</span>
              <input
                ref={amountRef}
                inputMode="decimal"
                value={amount}
                aria-invalid={invalid && parseAmountInput(amount) === null}
                aria-describedby={invalid ? `${formId}-error` : undefined}
                onChange={(event) => {
                  setAmount(event.target.value);
                  setInvalid(false);
                }}
              />
            </label>
            <label className="field-stack dash-cash-description">
              <span className="field-label">{t("cashForm.description")}</span>
              <input
                value={description}
                maxLength={500}
                aria-invalid={invalid && !description.trim()}
                aria-describedby={invalid ? `${formId}-error` : undefined}
                onChange={(event) => {
                  setDescription(event.target.value);
                  setInvalid(false);
                }}
              />
            </label>
            <label className="field-stack">
              <span className="field-label">{t("cashForm.date")}</span>
              <DateInput value={date} onChange={(value) => setDate(value)} />
            </label>
            <label className="field-stack">
              <span className="field-label">{t("cashForm.account")}</span>
              <Select value={accountId} onChange={(event) => setAccountId(event.target.value)}>
                {data.accounts.map((account) => (
                  <option key={account.id} value={account.id}>
                    {account.name}
                  </option>
                ))}
              </Select>
            </label>
          </div>
          {invalid ? (
            <p id={`${formId}-error`} className="field-error" role="alert">
              {t("cashForm.invalid")}
            </p>
          ) : null}
          <div className="dash-form-actions">
            <button type="submit" className="button-primary" disabled={saving}>
              {t("cashForm.save")}
            </button>
          </div>
        </form>
      ) : null}
    </div>
  );
});

// ── Offene Bussen (alle, mit Einkassieren) ──

export function FinesWidgetBody({ widget, onChanged }: { widget: DashboardWidget; onChanged: () => void }) {
  const t = useTranslations("dashboard");
  const locale = useLocale();
  const showToast = useToast();
  const fineTypeLabel = fineTypeLabels(useTranslations("finances"));
  const data = widget.data as FinesData;
  const canCollect = widget.actions.includes("collect");
  const [collected, setCollected] = useState<Record<string, boolean>>({});
  const [busy, setBusy] = useState<Record<string, boolean>>({});

  async function collect(fine: AttendanceFineListItem) {
    setBusy((current) => ({ ...current, [fine.id]: true }));
    try {
      // Gleiche Route wie die Bussen-Seite; der Server markiert die Benachrichtigungen zur Busse
      // als erledigt bzw. für dich gelesen (inbox.resolve_subject).
      await browserApiFetch(`/api/fines/${fine.id}/collect`, { method: "POST", body: JSON.stringify({}) });
      setCollected((current) => ({ ...current, [fine.id]: true }));
      markInboxSubjectSeen("fine", fine.id);
      notifyInboxChanged();
      showToast(t("fineCollected", { name: fine.participant_name_snapshot }), "success");
      onChanged();
    } catch (error) {
      showToast(error instanceof Error ? error.message : t("statusChangeFailed"), "error");
    } finally {
      setBusy((current) => ({ ...current, [fine.id]: false }));
    }
  }

  if (!data.summary.count) return <WidgetEmpty id="fines" />;
  const totals = data.summary.totals.map((total) => ({ currency_label: total.currency_label, amount: Number(total.amount) }));
  return (
    <div className="dash-fines">
      <div className="dash-total">
        <span className="dash-total-value num">{totalLabel(totals, locale)}</span>
        <span className="muted">{t("finePeople", { count: data.summary.people })}</span>
      </div>
      <ul className="dash-list">
        {data.items
          .filter((fine) => !collected[fine.id])
          .map((fine) => (
            <li key={fine.id} className="dash-row">
              <span className="dash-initials" aria-hidden="true">
                {fine.participant_name_snapshot
                  .split(/\s+/)
                  .slice(0, 2)
                  .map((part) => part[0]?.toUpperCase() ?? "")
                  .join("")}
              </span>
              <span className="dash-row-text">
                <span className="dash-row-title">{fine.participant_name_snapshot}</span>
                <span className="dash-row-sub">{[fineTypeLabel[fine.fine_type] ?? fine.fine_type, fine.protocol_number].filter(Boolean).join(" · ")}</span>
              </span>
              <span className="dash-row-amount">{formatMoney(fine.amount, fine.currency_label ?? "", locale, { currencyFirst: true })}</span>
              {canCollect ? (
                <button
                  type="button"
                  className="button-secondary dash-row-action"
                  disabled={busy[fine.id]}
                  aria-label={t("fineCollectAria", { name: fine.participant_name_snapshot })}
                  onClick={() => void collect(fine)}
                >
                  {t("fineCollect")}
                </button>
              ) : null}
            </li>
          ))}
      </ul>
    </div>
  );
}

// ── Meine Bussen ──

export function MyFinesWidgetBody({ widget }: { widget: DashboardWidget }) {
  const t = useTranslations("dashboard");
  const locale = useLocale();
  const fineTypeLabel = fineTypeLabels(useTranslations("finances"));
  const data = widget.data as MyFinesData;
  if (data.count === 0) return <WidgetEmpty id="myfines" />;
  return (
    <div>
      <div className="dash-total">
        <span className="dash-total-value num">{totalLabel(data.totals, locale)}</span>
        <span className="muted">{t("myFinesHint", { count: data.count })}</span>
      </div>
      <ul className="dash-list">
        {data.items.map((fine) => (
          <li key={fine.id} className="dash-row">
            <span className="dash-row-text">
              <span className="dash-row-title">{fineTypeLabel[fine.fine_type] ?? fine.fine_type}</span>
              <span className="dash-row-sub">{[fine.protocol_number, formatDate(fine.protocol_date)].filter(Boolean).join(" · ")}</span>
            </span>
            <span className="dash-row-amount">{formatMoney(fine.amount, fine.currency_label ?? "", locale, { currencyFirst: true })}</span>
          </li>
        ))}
      </ul>
    </div>
  );
}

// ── Letzte Buchungen ──

export function TxWidgetBody({ widget }: { widget: DashboardWidget }) {
  const locale = useLocale();
  const data = widget.data as TxData;
  if (data.items.length === 0) return <WidgetEmpty id="tx" />;
  return (
    <ul className="dash-list">
      {data.items.map((item) => (
        <li key={item.id} className="dash-row">
          <span className="dash-row-text">
            <span className="dash-row-title">{item.description}</span>
            <span className="dash-row-sub">{[formatDate(item.transaction_date), item.account_name].join(" · ")}</span>
          </span>
          <span className={`dash-row-amount${Number(item.amount) < 0 ? " dash-amount-negative" : " dash-amount-positive"}`}>
            {formatMoney(item.amount, item.currency_label, locale, { currencyFirst: true, sign: true })}
          </span>
        </li>
      ))}
    </ul>
  );
}

// ── Einnahmen und Ausgaben ──

export function ChartWidgetBody({ widget }: { widget: DashboardWidget }) {
  const t = useTranslations("dashboard");
  const locale = useLocale();
  const data = widget.data as ChartData;
  const summaryId = useId();
  if (data.months.every((month) => month.income === 0 && month.expense === 0)) return <WidgetEmpty id="chart" />;
  const max = Math.max(1, ...data.months.flatMap((month) => [month.income, month.expense]));
  const income = data.months.reduce((sum, month) => sum + month.income, 0);
  const expense = data.months.reduce((sum, month) => sum + month.expense, 0);
  // Geschäftsjahr: bis 13 Monate - dann schmalere Balken und Monatsinitialen
  const dense = data.months.length > 8;
  const monthDate = (month: string) => new Date(`${month}-15T12:00:00Z`);
  const monthLabel = (month: string) => new Intl.DateTimeFormat(locale, { month: dense ? "narrow" : "short", timeZone: "UTC" }).format(monthDate(month));
  const monthYear = (month: string) => new Intl.DateTimeFormat(locale, { month: "short", year: "numeric", timeZone: "UTC" }).format(monthDate(month));
  const dayLabel = (value: string) => new Intl.DateTimeFormat(locale, { day: "numeric", month: "numeric", year: "numeric", timeZone: "UTC" }).format(new Date(`${value}T12:00:00Z`));
  const period =
    data.basis === "cycle" && data.period_start && data.period_end
      ? t("chartPeriodCycle", { name: data.cycle_name || t("chartFiscalYear"), start: dayLabel(data.period_start), end: dayLabel(data.period_end) })
      : t("chartPeriodRolling");
  const money = (value: number) => formatMoney(value, data.currency_label, locale, { currencyFirst: true });
  const width = 320;
  const plot = 130;
  const slot = (width - 16) / data.months.length;
  const bar = Math.min(12, Math.max(4, Math.floor(slot / 2) - 2));
  return (
    <div className="dash-chart">
      <p className="dash-chart-period muted">{period}</p>
      <ul className="dash-chart-legend">
        <li>
          <span className="dash-chart-swatch dash-chart-swatch-income" aria-hidden="true" />
          {t("chartIncome")} <strong>{money(income)}</strong>
        </li>
        <li>
          <span className="dash-chart-swatch dash-chart-swatch-expense" aria-hidden="true" />
          {t("chartExpense")} <strong>{money(expense)}</strong>
        </li>
      </ul>
      <svg viewBox={`0 0 ${width} 160`} className="dash-chart-svg" role="img" aria-describedby={summaryId}>
        <line x1="8" x2={width - 8} y1={plot} y2={plot} className="dash-chart-axis" />
        {data.months.map((month, index) => {
          const x = 8 + index * slot + slot / 2;
          const incomeHeight = (month.income / max) * (plot - 8);
          const expenseHeight = (month.expense / max) * (plot - 8);
          return (
            <g key={month.month}>
              <rect x={x - bar - 1} y={plot - incomeHeight} width={bar} height={incomeHeight} rx="3" className="dash-chart-bar-income">
                <title>{`${monthYear(month.month)} · ${t("chartIncome")} ${money(month.income)}`}</title>
              </rect>
              <rect x={x + 1} y={plot - expenseHeight} width={bar} height={expenseHeight} rx="3" className="dash-chart-bar-expense">
                <title>{`${monthYear(month.month)} · ${t("chartExpense")} ${money(month.expense)}`}</title>
              </rect>
              <text x={x} y="152" textAnchor="middle" className="dash-chart-label">
                {monthLabel(month.month)}
              </text>
            </g>
          );
        })}
      </svg>
      <p id={summaryId} className="visually-hidden">
        {t("chartSummary", { period, income: money(income), expense: money(expense) })}
      </p>
      <details className="dash-chart-table">
        <summary>{t("chartTable")}</summary>
        <table className="data-table">
          <thead>
            <tr>
              <th scope="col">{t("chartMonth")}</th>
              <th scope="col">{t("chartIncome")}</th>
              <th scope="col">{t("chartExpense")}</th>
            </tr>
          </thead>
          <tbody>
            {data.months.map((month) => (
              <tr key={month.month}>
                <td>{monthYear(month.month)}</td>
                <td>{money(month.income)}</td>
                <td>{money(month.expense)}</td>
              </tr>
            ))}
          </tbody>
        </table>
      </details>
    </div>
  );
}
