"use client";

import "@/app/styles/invoices.css";

import { useEffect, useMemo, useState } from "react";
import { useLocale, useTranslations } from "next-intl";
import { useSearchParams } from "next/navigation";

import { KasseHeader } from "@/components/finances/kasse-header";
import { InvoiceEditor } from "@/components/finances/invoice-editor";
import { InvoiceDetail } from "@/components/finances/invoice-detail";
import { InvoiceSettingsModal } from "@/components/finances/invoice-settings-modal";
import { InvoiceStatusBadge } from "@/components/finances/invoice-status";
import { RemindersPanel } from "@/components/finances/reminders-panel";
import { CreditBalancesPanel } from "@/components/finances/credit-balances-panel";
import { VatReportPanel } from "@/components/finances/vat-report-panel";
import { financeErrorMessage } from "@/components/finances/finance-errors";
import { ActionMenu, type ActionMenuItem } from "@/components/ui/action-menu";
import { DataTable, DataToolbar } from "@/components/ui/data-table";
import { FilterTabs } from "@/components/ui/filter-tabs";
import { SearchInput } from "@/components/ui/search-input";
import { StatTile } from "@/components/ui/stat-tile";
import { browserApiFetch } from "@/lib/api/client";
import { getAndDownload } from "@/lib/download";
import { withBook } from "@/lib/finances/book";
import { useToast } from "@/contexts/toast-context";
import { formatDate, formatMoney } from "@/lib/utils/format";
import type { FinanceBook, InvoiceListItem, InvoiceListResponse, InvoiceRead, InvoiceStatus } from "@/types/api";
import { daysOverdue } from "@/lib/invoices/overdue";

type Filter = "all" | "draft" | "issued" | "partially_paid" | "paid" | "cancelled_credited";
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
  showProjects = false,
  showPartners = false,
}: {
  books: FinanceBook[];
  initialList: InvoiceListResponse;
  currency: string;
  canWrite: boolean;
  openFineCount: number | null;
  /** Feld «Projekt» im Rechnungs-Editor (projects.read + Feature projects, 1.19 Brief 67) */
  showProjects?: boolean;
  /** Empfängerweg «Geschäftspartner» im Editor (partners.read + Feature business_partners, 1.19 Brief 54) */
  showPartners?: boolean;
}) {
  const t = useTranslations("finances");
  const locale = useLocale();
  const showToast = useToast();
  const bookQ = useSearchParams()?.get("book") ?? null;
  const bk = (path: string) => withBook(path, bookQ);
  const money = (rp: number | null | undefined) => (rp == null ? "–" : formatMoney(rp / 100, currency, locale, { currencyFirst: true }));

  const [list, setList] = useState<InvoiceListResponse>(initialList);
  const [filter, setFilter] = useState<Filter>("all");
  const [search, setSearch] = useState("");
  const [view, setView] = useState<View>({ kind: "list" });
  const [settingsOpen, setSettingsOpen] = useState(false);
  const [loading, setLoading] = useState(false);
  const [mode, setMode] = useState<"invoices" | "reminders" | "credits" | "vat">("invoices");

  async function reload(next: Filter = filter) {
    setLoading(true);
    try {
      const params = new URLSearchParams();
      // Einzelstatus serverseitig filtern; «Storniert/Gutgeschrieben» fasst zwei Status zusammen
      // und wird serverseitig über ?closed=true gefiltert (sonst fiele bei >500 Rechnungen ein Teil
      // aus dem 500er-Fenster).
      if (next === "cancelled_credited") params.set("closed", "true");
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

  const visibleInvoices = useMemo(() => {
    // Status-Filter läuft serverseitig (inkl. ?closed für Storniert/Gutgeschrieben); hier nur die Suche.
    const term = search.trim().toLowerCase();
    if (!term) return list.invoices;
    return list.invoices.filter(
      (inv) => (inv.number ?? "").toLowerCase().includes(term) || inv.recipient_name.toLowerCase().includes(term)
    );
  }, [list.invoices, search]);

  async function openDetail(id: string) {
    try {
      const invoice = await browserApiFetch<InvoiceRead>(`/api/finance/invoices/${id}`);
      if (invoice) setView({ kind: "detail", invoice });
    } catch (error) {
      showToast(financeErrorMessage(error, t, "invoices.loadFailed"), "error");
    }
  }

  async function downloadPdf(invoice: InvoiceListItem) {
    try {
      await getAndDownload(`/api/finance/invoices/${invoice.id}/pdf`, `${(invoice.number ?? "Rechnung").replace("/", "-")}.pdf`);
    } catch (error) {
      showToast(error instanceof Error ? error.message : t("invoices.pdfFailed"), "error");
    }
  }

  function dispatchLabel(invoice: InvoiceListItem) {
    if (invoice.status === "draft" || !invoice.delivery_channel) return <span className="muted">–</span>;
    return <span className="invoice-dispatch">{t(`invoices.dispatch.${invoice.delivery_channel}`)}</span>;
  }

  function rowActions(invoice: InvoiceListItem): ActionMenuItem[] {
    const items: ActionMenuItem[] = [{ label: t("invoices.actionOpen"), onClick: () => void openDetail(invoice.id) }];
    if (invoice.status !== "draft") {
      items.push({ label: t("invoices.downloadPdf"), onClick: () => void downloadPdf(invoice) });
    }
    return items;
  }

  // Direkt öffnen (?invoice=…), z. B. nach «Verrechnen» aus dem Projekt (1.19 P8)
  const invoiceQ = useSearchParams()?.get("invoice") ?? null;
  useEffect(() => {
    if (invoiceQ) void openDetail(invoiceQ);
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [invoiceQ]);

  const lead = t("invoices.lead");

  if (view.kind === "editor") {
    return (
      <div className="finance-invoices">
        <KasseHeader active="/finances/invoices" showAccountsTab openCount={openFineCount} lead={lead} books={books} />
        <InvoiceEditor
          bk={bk}
          currency={currency}
          invoice={view.invoice}
          canWrite={canWrite}
          showProjects={showProjects}
          showPartners={showPartners}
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

      <FilterTabs<"invoices" | "reminders" | "credits" | "vat">
        options={[
          { value: "invoices", label: t("invoices.title") },
          { value: "reminders", label: t("reminders.tab") },
          { value: "credits", label: t("credits.tab") },
          // MWST-Auswertung (1.19) nur für Bücher mit MWST - sonst bleibt alles unsichtbar
          ...(list.summary.vat_report_available ? [{ value: "vat" as const, label: t("invoices.vatReport.tab") }] : []),
        ]}
        value={mode}
        onChange={setMode}
        variant="chips"
        ariaLabel={t("reminders.tabsAria")}
      />

      {mode === "vat" ? (
        <VatReportPanel bk={bk} currency={currency} />
      ) : mode === "reminders" ? (
        <RemindersPanel bk={bk} money={money} canWrite={canWrite} />
      ) : mode === "credits" ? (
        <CreditBalancesPanel bk={bk} money={money} canWrite={canWrite} />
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
                  { value: "all", label: t("invoices.filterAll"), count: summary.all_count },
                  { value: "draft", label: t("invoices.status.draft"), count: summary.status_counts?.draft ?? 0 },
                  { value: "issued", label: t("invoices.status.issued"), count: summary.status_counts?.issued ?? 0 },
                  { value: "partially_paid", label: t("invoices.status.partially_paid"), count: summary.status_counts?.partially_paid ?? 0 },
                  { value: "paid", label: t("invoices.status.paid"), count: summary.status_counts?.paid ?? 0 },
                  {
                    value: "cancelled_credited",
                    label: t("invoices.filterCancelledCredited"),
                    count: (summary.status_counts?.cancelled ?? 0) + (summary.status_counts?.credited ?? 0) + (summary.status_counts?.written_off ?? 0),
                  },
                ]}
                value={filter}
                onChange={changeFilter}
                variant="chips"
                ariaLabel={t("invoices.filterAria")}
              />
              <SearchInput
                value={search}
                onChange={setSearch}
                placeholder={t("invoices.searchPlaceholder")}
                clearLabel={t("invoices.searchClear")}
                className="invoice-search"
              />
              <button type="button" className="button-secondary button-ghost" onClick={() => setSettingsOpen(true)} data-help-id="finances.invoices.settings" data-search-opener="invoice-settings-dialog">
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
            t("invoices.colDue"),
            { key: "total", label: t("invoices.colTotal"), numeric: true },
            { key: "open", label: t("invoices.colOpen"), numeric: true },
            t("invoices.colStatus"),
            t("invoices.colDispatch"),
            { key: "actions", label: t("invoices.colActions"), header: <span className="sr-only">{t("invoices.colActions")}</span> },
          ]}
          emptyMessage={loading ? t("invoices.loading") : t("invoices.empty")}
        >
          {visibleInvoices.map((invoice) => (
            <tr key={invoice.id}>
              <td>
                <button type="button" className="table-row-link" onClick={() => openDetail(invoice.id)}>
                  {invoice.number ?? t("invoices.draftLabel")}
                </button>
              </td>
              <td>{invoice.recipient_name}</td>
              <td className="num">{invoice.issue_date ? formatDate(invoice.issue_date) : "–"}</td>
              <td className="num">
                {invoice.due_date ? formatDate(invoice.due_date) : "–"}
                {invoice.overdue && invoice.due_date ? (
                  <span className="invoice-overdue-note">{t("invoices.overdueSince", { days: daysOverdue(invoice.due_date) })}</span>
                ) : null}
              </td>
              <td className="num num-end">{money(invoice.total_rappen)}</td>
              <td className="num num-end">{money(invoice.open_rappen)}</td>
              <td>
                <InvoiceStatusBadge status={invoice.status} overdue={invoice.overdue} />
              </td>
              <td>{dispatchLabel(invoice)}</td>
              <td>
                <ActionMenu items={rowActions(invoice)} ariaLabel={t("invoices.rowActionsAria", { number: invoice.number ?? t("invoices.draftLabel") })} />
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
