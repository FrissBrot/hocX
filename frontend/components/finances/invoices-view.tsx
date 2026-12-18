"use client";

import "@/app/styles/invoices.css";

import { useState } from "react";
import { useLocale, useTranslations } from "next-intl";
import { useSearchParams } from "next/navigation";

import { KasseHeader } from "@/components/finances/kasse-header";
import { InvoiceEditor } from "@/components/finances/invoice-editor";
import { InvoiceDetail } from "@/components/finances/invoice-detail";
import { InvoiceSettingsModal } from "@/components/finances/invoice-settings-modal";
import { InvoiceStatusBadge } from "@/components/finances/invoice-status";
import { RemindersPanel } from "@/components/finances/reminders-panel";
import { financeErrorMessage } from "@/components/finances/finance-errors";
import { DataTable, DataToolbar } from "@/components/ui/data-table";
import { FilterTabs } from "@/components/ui/filter-tabs";
import { StatTile } from "@/components/ui/stat-tile";
import { browserApiFetch } from "@/lib/api/client";
import { withBook } from "@/lib/finances/book";
import { useToast } from "@/contexts/toast-context";
import { formatDate, formatMoney } from "@/lib/utils/format";
import type { FinanceBook, InvoiceListResponse, InvoiceRead, InvoiceStatus } from "@/types/api";

type Filter = "all" | "overdue" | InvoiceStatus;
type View = { kind: "list" } | { kind: "editor"; invoice: InvoiceRead | null } | { kind: "detail"; invoice: InvoiceRead };

/**
 * Kasse › Rechnungen (F4, 1.18): Liste mit Status und Summen, Editor für Entwürfe, Detailansicht
 * mit Verlauf und die Einstellungen je Buch. Alle Abrufe laufen im aktiven Buch (`bk`).
 */
export function InvoicesView({
  books,
  initialList,
  currency,
  canWrite,
  openFineCount,
}: {
  books: FinanceBook[];
  initialList: InvoiceListResponse;
  currency: string;
  canWrite: boolean;
  openFineCount: number | null;
}) {
  const t = useTranslations("finances");
  const locale = useLocale();
  const showToast = useToast();
  const bookQ = useSearchParams()?.get("book") ?? null;
  const bk = (path: string) => withBook(path, bookQ);
  const money = (rp: number | null | undefined) => (rp == null ? "–" : formatMoney(rp / 100, currency, locale, { currencyFirst: true }));

  const [list, setList] = useState<InvoiceListResponse>(initialList);
  const [filter, setFilter] = useState<Filter>("all");
  const [view, setView] = useState<View>({ kind: "list" });
  const [settingsOpen, setSettingsOpen] = useState(false);
  const [loading, setLoading] = useState(false);
  const [mode, setMode] = useState<"invoices" | "reminders">("invoices");

  async function reload(next: Filter = filter) {
    setLoading(true);
    try {
      const params = new URLSearchParams();
      if (next === "overdue") params.set("overdue", "true");
      else if (next !== "all") params.set("status", next);
      const query = params.toString();
      const data = await browserApiFetch<InvoiceListResponse>(bk(`/api/finance/invoices${query ? `?${query}` : ""}`));
      if (data) setList(data);
    } catch (error) {
      showToast(financeErrorMessage(error, t, "invoices.loadFailed"), "error");
    } finally {
      setLoading(false);
    }
  }

  function changeFilter(next: Filter) {
    setFilter(next);
    void reload(next);
  }

  async function openDetail(id: string) {
    try {
      const invoice = await browserApiFetch<InvoiceRead>(`/api/finance/invoices/${id}`);
      if (invoice) setView({ kind: "detail", invoice });
    } catch (error) {
      showToast(financeErrorMessage(error, t, "invoices.loadFailed"), "error");
    }
  }

  const lead = t("invoices.lead");

  if (view.kind === "editor") {
    return (
      <div className="finance-invoices">
        <KasseHeader active="/finances/invoices" showAccountsTab openCount={openFineCount} lead={lead} books={books} />
        <InvoiceEditor
          bk={bk}
          currency={currency}
          invoice={view.invoice}
          onCancel={() => {
            setView({ kind: "list" });
            void reload();
          }}
          onSaved={(saved) => setView({ kind: "detail", invoice: saved })}
        />
      </div>
    );
  }

  if (view.kind === "detail") {
    return (
      <div className="finance-invoices">
        <KasseHeader active="/finances/invoices" showAccountsTab openCount={openFineCount} lead={lead} books={books} />
        <InvoiceDetail
          bk={bk}
          currency={currency}
          invoice={view.invoice}
          canWrite={canWrite}
          onBack={() => {
            setView({ kind: "list" });
            void reload();
          }}
          onEdit={(invoice) => setView({ kind: "editor", invoice })}
          onChanged={(updated) => setView({ kind: "detail", invoice: updated })}
        />
      </div>
    );
  }

  const summary = list.summary;

  return (
    <div className="finance-invoices">
      <KasseHeader
        active="/finances/invoices"
        showAccountsTab
        openCount={openFineCount}
        lead={lead}
        books={books}
        actions={
          canWrite ? (
            <button type="button" className="button-primary" onClick={() => setView({ kind: "editor", invoice: null })} data-help-id="finances.invoices.new">
              {t("invoices.new")}
            </button>
          ) : undefined
        }
      />

      <FilterTabs<"invoices" | "reminders">
        options={[
          { value: "invoices", label: t("invoices.title") },
          { value: "reminders", label: t("reminders.tab") },
        ]}
        value={mode}
        onChange={setMode}
        variant="chips"
        ariaLabel={t("reminders.tabsAria")}
      />

      {mode === "reminders" ? (
        <RemindersPanel bk={bk} money={money} canWrite={canWrite} />
      ) : (
      <>
      <section className="finance-invoices-tiles" aria-label={t("invoices.summaryAria")}>
        <StatTile label={t("invoices.open")} value={money(summary.open_rappen)} hint={t("invoices.countInvoices", { count: summary.open_count })} />
        <StatTile label={t("invoices.overdue")} value={money(summary.overdue_rappen)} hint={t("invoices.countInvoices", { count: summary.overdue_count })} />
        <StatTile label={t("invoices.paid")} value={money(summary.paid_rappen)} hint={t("invoices.countInvoices", { count: summary.paid_count })} />
      </section>

      <section className="panel">
        <p className="muted">{t("invoices.lockedHint")}</p>
        <DataToolbar
          title={t("invoices.title")}
          actions={
            <>
              <FilterTabs<Filter>
                options={[
                  { value: "all", label: t("invoices.filterAll") },
                  { value: "overdue", label: t("invoices.overdue") },
                  { value: "draft", label: t("invoices.status.draft") },
                  { value: "issued", label: t("invoices.status.issued") },
                  { value: "partially_paid", label: t("invoices.status.partially_paid") },
                  { value: "paid", label: t("invoices.status.paid") },
                  { value: "cancelled", label: t("invoices.status.cancelled") },
                ]}
                value={filter}
                onChange={changeFilter}
                variant="chips"
                ariaLabel={t("invoices.filterAria")}
              />
              <button type="button" className="button-secondary button-ghost" onClick={() => setSettingsOpen(true)} data-help-id="finances.invoices.settings">
                {t("invoices.settings")}
              </button>
            </>
          }
        />
        <DataTable
          columns={[
            t("invoices.colNumber"),
            t("invoices.colRecipient"),
            t("invoices.colDate"),
            { key: "total", label: t("invoices.colTotal"), numeric: true },
            { key: "open", label: t("invoices.colOpen"), numeric: true },
            t("invoices.colDue"),
            t("invoices.colStatus"),
          ]}
          emptyMessage={loading ? t("invoices.loading") : t("invoices.empty")}
        >
          {list.invoices.map((invoice) => (
            <tr key={invoice.id}>
              <td>
                <button type="button" className="table-row-link" onClick={() => openDetail(invoice.id)}>
                  {invoice.number ?? t("invoices.draftLabel")}
                </button>
              </td>
              <td>{invoice.recipient_name}</td>
              <td className="num">{invoice.issue_date ? formatDate(invoice.issue_date) : "–"}</td>
              <td className="num num-end">{money(invoice.total_rappen)}</td>
              <td className="num num-end">{money(invoice.open_rappen)}</td>
              <td className="num">{invoice.due_date ? formatDate(invoice.due_date) : "–"}</td>
              <td>
                <InvoiceStatusBadge status={invoice.status} overdue={invoice.overdue} />
              </td>
            </tr>
          ))}
        </DataTable>
      </section>
      </>
      )}

      <InvoiceSettingsModal bk={bk} open={settingsOpen} canWrite={canWrite} onClose={() => setSettingsOpen(false)} />
    </div>
  );
}
