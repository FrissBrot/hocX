"use client";

import type { Route } from "next";
import Link from "next/link";
import { useLocale, useTranslations } from "next-intl";

import { DocumentExportButton } from "@/components/documents/export-dialog";
import { DataTable } from "@/components/ui/data-table";
import { EmptyState } from "@/components/ui/empty-state";
import { HelpPopover } from "@/components/ui/help-popover";
import { formatDate, formatMoney } from "@/lib/utils/format";
import { categoryLabel } from "./ledger-labels";
import { eventOptionLabel } from "./booking-event-select";
import type { EventSettlement, LedgerCategory } from "@/types/api";

type Props = {
  settlement: EventSettlement;
  categories: LedgerCategory[];
};

/**
 * Abrechnung je Termin (1.16): Einnahmen, Ausgaben und Saldo je Währung, darunter je Konto die
 * Buchungen (Belege) mit Kategorie. Nur lesend (auch am Smartphone); Export über das Document
 * Studio (Dokumenttyp «Buchungen» mit Termin), CSV/Excel standardmässig verschlüsselt.
 */
export function EventSettlementView({ settlement, categories }: Props) {
  const t = useTranslations("finances");
  const locale = useLocale();
  const categoryById = new Map(categories.map((category) => [category.id, category]));
  const money = (amount: number, currency: string) => formatMoney(amount, currency, locale, { currencyFirst: true });
  const { event } = settlement;

  return (
    <div className="grid kasse finance-settlement">
      <div className="page-header">
        <div>
          <p className="muted finance-settlement-back">
            <Link href="/finances">{t("events.backToKasse")}</Link>
          </p>
          <h1 className="page-title">
            {t("events.settlementTitle", { event: event.title })}{" "}
            <HelpPopover topic={t("events.settlementHelpTopic")} docs={{ page: "finanzen", anchor: "abrechnung-je-termin" }}>{t("events.settlementHelp")}</HelpPopover>
          </h1>
          <p className="muted">
            {eventOptionLabel(event)}
            {event.is_cancelled ? <> · {t("events.cancelled")}</> : null}
          </p>
        </div>
        <div className="finance-main-actions">
          <DocumentExportButton
            label={t("exportButton")}
            context={{ documentType: "transactions", params: { event_id: event.id } }}
          />
        </div>
      </div>

      {settlement.transaction_count === 0 ? (
        <EmptyState title={t("events.settlementEmptyTitle")} description={t("events.settlementEmptyDescription")} />
      ) : (
        <>
          <section className="section-card finance-settlement-totals" aria-label={t("events.totalsLabel")}>
            {settlement.totals.map((total) => (
              <dl key={total.currency_label} className="finance-period-totals">
                {settlement.totals.length > 1 ? (
                  <div><dt>{t("events.currency")}</dt><dd>{total.currency_label}</dd></div>
                ) : null}
                <div><dt>{t("periodIncome")}</dt><dd className="finance-amount-pos">{money(total.income, total.currency_label)}</dd></div>
                <div><dt>{t("periodExpenses")}</dt><dd className="finance-amount-neg">{money(total.expenses, total.currency_label)}</dd></div>
                <div><dt>{t("events.net")}</dt><dd className={total.net < 0 ? "finance-balance-negative" : undefined}>{money(total.net, total.currency_label)}</dd></div>
              </dl>
            ))}
            <p className="muted finance-settlement-count">{t("transactionCount", { count: settlement.transaction_count })}</p>
          </section>

          {settlement.accounts.map((account) => (
            <section key={account.account_id} className="section-card finance-settlement-account" aria-labelledby={`settlement-${account.account_id}`}>
              <div className="finance-settlement-account-head">
                <h2 className="finance-section-title" id={`settlement-${account.account_id}`}>{account.account_name}</h2>
                <span className={account.net < 0 ? "finance-balance-negative" : undefined}>{money(account.net, account.currency_label)}</span>
              </div>
              <DataTable
                columns={[
                  t("colDate"),
                  t("colDescription"),
                  t("categories.fieldLabel"),
                  { key: "amount", label: t("colAmount"), numeric: true },
                ]}
              >
                {account.transactions.map((tx) => (
                  <tr key={tx.id}>
                    <td className="finance-tx-date">{formatDate(tx.transaction_date)}</td>
                    <td>
                      {tx.description}
                      {tx.reversal_of_id ? <span className="finance-tx-reversal">{t("reversal.badge")}</span> : null}
                    </td>
                    <td>{tx.category_id && categoryById.get(tx.category_id) ? categoryLabel(categoryById.get(tx.category_id)!, t) : t(tx.amount < 0 ? "categories.noneExpense" : "categories.noneIncome")}</td>
                    <td className={`num num-end ${tx.amount < 0 ? "finance-amount-neg" : "finance-amount-pos"}`}>
                      {tx.amount > 0 ? "+" : ""}{money(tx.amount, account.currency_label)}
                    </td>
                  </tr>
                ))}
              </DataTable>
            </section>
          ))}
        </>
      )}
    </div>
  );
}
