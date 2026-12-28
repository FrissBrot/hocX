"use client";

import "@/app/styles/supplier-invoices.css";

import { useEffect, useRef, useState } from "react";
import { useLocale, useTranslations } from "next-intl";
import { useSearchParams } from "next/navigation";

import { EventPicker } from "@/components/finances/booking-event-select";
import { ProjectPicker } from "@/components/finances/booking-project-select";
import { financeErrorMessage } from "@/components/finances/finance-errors";
import { KasseHeader } from "@/components/finances/kasse-header";
import { categoryLabel } from "@/components/finances/ledger-labels";
import { PostingAccountsHint } from "@/components/finances/posting-accounts-hint";
import { ActionMenu, type ActionMenuItem } from "@/components/ui/action-menu";
import { Badge } from "@/components/ui/badge";
import { DataTable, DataToolbar } from "@/components/ui/data-table";
import { DateInput } from "@/components/ui/date-input";
import { FilterTabs } from "@/components/ui/filter-tabs";
import { Modal, ModalSaveForm } from "@/components/ui/modal";
import { useReasonDialog } from "@/components/ui/reason-dialog";
import { SearchInput } from "@/components/ui/search-input";
import { SearchableSelect } from "@/components/ui/searchable-select";
import { SegmentedControl } from "@/components/ui/segmented-control";
import { Select } from "@/components/ui/select";
import { StatTile } from "@/components/ui/stat-tile";
import { StatusBanner } from "@/components/ui/status-banner";
import { Switch } from "@/components/ui/switch";
import { useToast } from "@/contexts/toast-context";
import { browserApiBaseUrl, browserApiFetch, LONG_RUNNING_TIMEOUT_MS } from "@/lib/api/client";
import { withBook } from "@/lib/finances/book";
import { loadPostingAccounts } from "@/lib/finances/posting-accounts";
import { parseDiscountBp } from "@/lib/finances/supplier-discount";
import { swissTodayIso } from "@/lib/submissions/outstanding";
import { parseAmountToRappen } from "@/lib/utils/amount";
import { formatDate, formatMoney } from "@/lib/utils/format";
import type {
  FinanceAccount,
  InputVatReport,
  FinanceBook,
  FinanceReceipt,
  LedgerAccountNode,
  PaymentOrderListResponse,
  PaymentReferenceType,
  PaymentTakeoverCheck,
  PaymentTakeoverResult,
  SupplierInvoice,
  SupplierInvoiceListItem,
  SupplierInvoiceListResponse,
  SupplierInvoiceScanResult,
  SupplierInvoiceSettingsRead,
  SupplierInvoiceStatus,
  SupplierInvoiceWrite,
} from "@/types/api";

type TFunc = (key: string, values?: Record<string, string | number>) => string;
type Filter = "open" | "in_order" | "to_approve" | "paid" | "draft" | "cancelled" | "all";
type View = { kind: "list" } | { kind: "editor"; invoice: SupplierInvoice | null } | { kind: "detail"; invoice: SupplierInvoice };
type PartnerOption = { id: string; display_name: string; number: number };

/** Codes der Lieferantenrechnungen, die das Frontend eigens übersetzt (`supplierInvoices.errors.<code>`). */
const SUPPLIER_CODES = new Set([
  "duplicate", "not_draft", "stale", "no_lines", "line_amount", "line_description_required", "expense_account_invalid",
  "expense_account_not_found", "partner_not_found", "partner_not_supplier", "partner_archived", "invoice_date_required",
  "due_date_required", "due_before_invoice_date", "reference_needs_iban", "bad_iban", "bad_qrr", "bad_scor", "qrr_needs_qr_iban",
  "qr_iban_needs_qrr", "non_has_reference", "vat_rate_not_valid", "vat_not_enabled", "no_payables", "amount_exceeds_open",
  "not_payable", "not_cancellable", "in_payment_order", "four_eyes_self", "already_approved", "order_exported",
  "issue_not_open", "issue_in_order", "issue_not_approved", "issue_iban_missing", "issue_address_incomplete",
  "issue_contact_details_required", "book_mismatch", "already_reversed", "year_closed", "bank_payment", "order_fields_required",
  "fiscal_year_closed", "finance_account_not_found",
  // 1.19 GP6b: Vorsteuer laut Beleg, Skonto, Abschreibung
  "vat_declared_invalid", "vat_declared_out_of_range", "discount_terms_incomplete", "discount_invalid", "discount_not_rest",
  "write_off_not_rest", "reason_required", "date_in_future", "date_before_invoice",
  // 1.19 (2230): MWST-Periode schon abgerechnet («MWST abgerechnet bis»)
  "vat_period_settled",
]);

export function supplierErrorMessage(error: unknown, t: TFunc, fallbackKey: string): string {
  const detail = (error ?? {}) as { detail?: { code?: string } };
  const code = detail.detail && typeof detail.detail === "object" ? String(detail.detail.code ?? "") : "";
  if (SUPPLIER_CODES.has(code)) return t(`supplierInvoices.errors.${code}`);
  return financeErrorMessage(error, t, fallbackKey);
}

function daysBetween(fromIso: string, toIso: string): number {
  const a = new Date(`${fromIso}T00:00:00Z`).getTime();
  const b = new Date(`${toIso}T00:00:00Z`).getTime();
  return Math.round((b - a) / 86_400_000);
}

/** Tag nach einem ISO-Datum (JJJJ-MM-TT), ohne Zeitzonen-Verschiebung. */
function nextDayIso(iso: string): string {
  const [y, m, d] = iso.split("-").map(Number);
  const next = new Date(Date.UTC(y, m - 1, d + 1));
  return next.toISOString().slice(0, 10);
}

/** Heute als Schweizer Kalendertag (nicht der UTC-Tag, der nach Mitternacht noch der Vortag ist). */
export function todayIso(now: Date = new Date()): string {
  return swissTodayIso(now);
}

export function SupplierStatusBadge({ status, inOrder, approved, fourEyes }: {
  status: SupplierInvoiceStatus; inOrder?: boolean; approved?: boolean; fourEyes?: boolean;
}) {
  const t = useTranslations("finances");
  if ((status === "open" || status === "partially_paid") && inOrder) {
    return <Badge variant="info" dot>{t("supplierInvoices.status.in_order")}</Badge>;
  }
  if (status === "open" && fourEyes && !approved) return <Badge variant="warning">{t("supplierInvoices.status.to_approve")}</Badge>;
  const variant = status === "paid" ? "success" : status === "partially_paid" ? "warning" : status === "open" ? "info" : "neutral";
  return <Badge variant={variant} dot={status === "paid"}>{t(`supplierInvoices.status.${status}`)}</Badge>;
}

function DueCell({ due, status, t }: { due: string | null; status: SupplierInvoiceStatus; t: TFunc }) {
  if (!due) return <>–</>;
  const open = status === "open" || status === "partially_paid";
  const days = daysBetween(todayIso(), due);
  const overdue = open && days < 0;
  const soon = open && !overdue && days <= 6;
  return (
    <>
      {formatDate(due)}
      {overdue ? <span className="si-due si-due-overdue">{t("supplierInvoices.dueSince", { days: -days })}</span> : null}
      {soon ? <span className="si-due si-due-soon">{t("supplierInvoices.dueIn", { days })}</span> : null}
    </>
  );
}

/**
 * Kasse › Lieferantenrechnungen (Kreditoren, 1.19 GP6, Mockup-Briefs Nr. 59-61): offene Posten mit Kacheln, Filtern und
 * Mehrfachauswahl «Zur Zahlung übernehmen», Erfassen mit Beleg und Vorschlag aus der Texterkennung, Detail mit Zahlungen.
 * Alle Abrufe laufen im aktiven Buch (`?book=`); das Backend prüft Rechte, Features und Regeln selbst.
 */
export function SupplierInvoicesView({
  books, initialList, accounts, currency, canWrite, canSettings,
}: {
  books: FinanceBook[];
  initialList: SupplierInvoiceListResponse;
  accounts: FinanceAccount[];
  currency: string;
  canWrite: boolean;
  canSettings: boolean;
}) {
  const t = useTranslations("finances");
  const locale = useLocale();
  const showToast = useToast();
  const bookQ = useSearchParams()?.get("book") ?? null;
  const bk = (path: string) => withBook(path, bookQ);
  const money = (rp: number) => formatMoney(rp / 100, currency, locale, { currencyFirst: true });

  const [list, setList] = useState(initialList);
  const [filter, setFilter] = useState<Filter>("open");
  const [search, setSearch] = useState("");
  const [view, setView] = useState<View>({ kind: "list" });
  const [selected, setSelected] = useState<Set<string>>(new Set());
  const [takeover, setTakeover] = useState<string[] | null>(null);
  const [settingsOpen, setSettingsOpen] = useState(false);
  const [vatOpen, setVatOpen] = useState(false);
  const [loading, setLoading] = useState(false);

  async function reload(nextFilter: Filter = filter, q: string = search) {
    setLoading(true);
    try {
      const params = new URLSearchParams({ filter: nextFilter });
      if (q.trim()) params.set("q", q.trim());
      setList(await browserApiFetch<SupplierInvoiceListResponse>(bk(`/api/finance/supplier-invoices?${params.toString()}`)));
    } catch (error) {
      showToast(supplierErrorMessage(error, t, "supplierInvoices.loadFailed"), "error");
    } finally {
      setLoading(false);
    }
  }

  useEffect(() => {
    const handle = setTimeout(() => void reload(filter, search), 250);
    return () => clearTimeout(handle);
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [search]);

  async function open(id: string, kind: "detail" | "editor") {
    try {
      const invoice = await browserApiFetch<SupplierInvoice>(`/api/finance/supplier-invoices/${id}`);
      setView(kind === "editor" && invoice.status === "draft" ? { kind: "editor", invoice } : { kind: "detail", invoice });
    } catch (error) {
      showToast(supplierErrorMessage(error, t, "supplierInvoices.loadFailed"), "error");
    }
  }

  function back() {
    setView({ kind: "list" });
    void reload();
  }

  if (view.kind === "editor") {
    return <SupplierInvoiceEditor invoice={view.invoice} bk={bk} money={money} onBack={back}
      onSaved={(invoice) => setView(invoice.status === "draft" ? { kind: "editor", invoice } : { kind: "detail", invoice })} />;
  }
  if (view.kind === "detail") {
    return <SupplierInvoiceDetail invoice={view.invoice} accounts={accounts} money={money} canWrite={canWrite}
      fourEyes={list.four_eyes} onBack={back} onChange={(invoice) => setView({ kind: "detail", invoice })}
      onPay={(id) => setTakeover([id])} onEdit={() => setView({ kind: "editor", invoice: view.invoice })} />;
  }

  const payable = (item: SupplierInvoiceListItem) =>
    (item.status === "open" || item.status === "partially_paid") && !item.in_payment_order && (!list.four_eyes || item.approved);
  const selectedItems = list.items.filter((item) => selected.has(item.id));
  const selectedTotal = selectedItems.reduce((sum, item) => sum + item.open_rappen, 0);
  const s = list.summary;

  function toggle(id: string) {
    setSelected((cur) => {
      const next = new Set(cur);
      if (next.has(id)) next.delete(id); else next.add(id);
      return next;
    });
  }

  function rowActions(item: SupplierInvoiceListItem): ActionMenuItem[] {
    const items: ActionMenuItem[] = [{ label: t("supplierInvoices.open"), onClick: () => void open(item.id, "detail") }];
    if (canWrite && item.status === "draft") items.push({ label: t("supplierInvoices.edit"), onClick: () => void open(item.id, "editor") });
    if (canWrite && payable(item)) items.push({ label: t("supplierInvoices.takeover"), onClick: () => setTakeover([item.id]) });
    return items;
  }

  return (
    <div className="si-page">
      <KasseHeader
        active="/finances/supplier-invoices"
        showAccountsTab
        openCount={null}
        books={books}
        lead={t("supplierInvoices.pageDescription")}
        actions={canWrite ? (
          <button type="button" className="button-primary" onClick={() => setView({ kind: "editor", invoice: null })}
                  data-help-id="finances.supplier_invoices.new">
            {t("supplierInvoices.new")}
          </button>
        ) : undefined}
      />

      <section className="si-tiles" aria-label={t("supplierInvoices.summaryAria")}>
        <StatTile label={t("supplierInvoices.tileOpen")} value={money(s.open_rappen)} hint={t("supplierInvoices.count", { count: s.open_count })} />
        <StatTile label={t("supplierInvoices.tileDueWeek")} value={money(s.due_week_rappen)} hint={t("supplierInvoices.count", { count: s.due_week_count })} />
        <StatTile label={t("supplierInvoices.tileOverdue")} value={money(s.overdue_rappen)} hint={t("supplierInvoices.count", { count: s.overdue_count })} />
        <StatTile label={t("supplierInvoices.tilePaidYear")} value={money(s.paid_year_rappen)} hint={t("supplierInvoices.count", { count: s.paid_year_count })} />
      </section>

      {list.four_eyes && s.to_approve_count > 0 ? (
        <StatusBanner tone="warning" message={t("supplierInvoices.toApproveBanner", { count: s.to_approve_count })} />
      ) : null}

      <section className="panel">
        <DataToolbar
          title={t("supplierInvoices.pageTitle")}
          actions={
            <>
              <FilterTabs<Filter>
                options={[
                  { value: "open", label: t("supplierInvoices.filter.open") },
                  { value: "in_order", label: t("supplierInvoices.filter.in_order") },
                  ...(list.four_eyes ? [{ value: "to_approve" as const, label: t("supplierInvoices.filter.to_approve"), count: s.to_approve_count }] : []),
                  { value: "paid", label: t("supplierInvoices.filter.paid") },
                  { value: "draft", label: t("supplierInvoices.filter.draft") },
                  { value: "cancelled", label: t("supplierInvoices.filter.cancelled") },
                  { value: "all", label: t("supplierInvoices.filter.all") },
                ]}
                value={filter}
                onChange={(value) => { setFilter(value); setSelected(new Set()); void reload(value); }}
                variant="chips"
                ariaLabel={t("supplierInvoices.filterAria")}
              />
              <SearchInput value={search} onChange={setSearch} placeholder={t("supplierInvoices.searchPlaceholder")}
                           clearLabel={t("supplierInvoices.searchClear")} className="si-search" />
              <button type="button" className="button-secondary button-ghost" onClick={() => setVatOpen(true)}
                      data-help-id="finances.supplier_invoices.vat_report">
                {t("supplierInvoices.vatReport")}
              </button>
              {canSettings ? (
                <button type="button" className="button-secondary button-ghost" onClick={() => setSettingsOpen(true)}
                        data-help-id="finances.supplier_invoices.settings">
                  {t("supplierInvoices.settings")}
                </button>
              ) : null}
            </>
          }
        />
        <DataTable
          columns={[
            ...(canWrite ? [{ key: "select", label: t("supplierInvoices.colSelect"), header: <span className="sr-only">{t("supplierInvoices.colSelect")}</span> }] : []),
            t("supplierInvoices.colSupplier"),
            t("supplierInvoices.colReference"),
            t("supplierInvoices.colDate"),
            t("supplierInvoices.colDue"),
            { key: "total", label: t("supplierInvoices.colTotal"), numeric: true },
            { key: "open", label: t("supplierInvoices.colOpen"), numeric: true },
            t("supplierInvoices.colStatus"),
            { key: "actions", label: t("supplierInvoices.colActions"), header: <span className="sr-only">{t("supplierInvoices.colActions")}</span> },
          ]}
          emptyMessage={loading ? t("supplierInvoices.loading") : t("supplierInvoices.empty")}
        >
          {list.items.map((item) => (
            <tr key={item.id}>
              {canWrite ? (
                <td>
                  <input type="checkbox" checked={selected.has(item.id)} disabled={!payable(item)} onChange={() => toggle(item.id)}
                         aria-label={t("supplierInvoices.selectAria", { name: item.partner_name ?? "", number: item.number ?? "" })} />
                </td>
              ) : null}
              <td>
                <button type="button" className="table-row-link" onClick={() => void open(item.id, item.status === "draft" && canWrite ? "editor" : "detail")}>
                  {item.partner_name ?? "–"}
                </button>
                {item.receipt_count > 0 ? <span className="si-receipt-mark" title={t("supplierInvoices.hasReceipt")}>{t("supplierInvoices.receiptShort")}</span> : null}
              </td>
              <td>{item.supplier_reference ?? "–"}{item.number ? <span className="muted si-own-number"> · {item.number}</span> : null}</td>
              <td className="num">{item.invoice_date ? formatDate(item.invoice_date) : "–"}</td>
              <td className="num"><DueCell due={item.due_date} status={item.status} t={t} /></td>
              <td className="num num-end">{money(item.total_rappen)}</td>
              <td className="num num-end">{money(item.open_rappen)}</td>
              <td><SupplierStatusBadge status={item.status} inOrder={item.in_payment_order} approved={item.approved} fourEyes={list.four_eyes} /></td>
              <td><ActionMenu items={rowActions(item)} ariaLabel={t("supplierInvoices.rowActionsAria", { name: item.partner_name ?? "" })} /></td>
            </tr>
          ))}
        </DataTable>
        {list.items.length > 0 ? (
          <p className="si-sum-row num">
            {t("supplierInvoices.sumRow", { count: list.items.length })}: {money(list.items.reduce((sum, item) => sum + item.open_rappen, 0))}
          </p>
        ) : null}
      </section>

      {canWrite && selectedItems.length > 0 ? (
        <div className="si-bulk-bar" role="region" aria-label={t("supplierInvoices.bulkAria")}>
          <span className="num">{t("supplierInvoices.bulkSelected", { count: selectedItems.length })} · {money(selectedTotal)}</span>
          <button type="button" className="button-primary" onClick={() => setTakeover(selectedItems.map((item) => item.id))}
                  data-help-id="finances.supplier_invoices.pay">
            {t("supplierInvoices.takeover")}
          </button>
        </div>
      ) : null}

      {takeover ? (
        <PaymentTakeoverModal ids={takeover} accounts={accounts} money={money} bk={bk}
          onClose={() => setTakeover(null)}
          onDone={(result) => {
            setTakeover(null);
            setSelected(new Set());
            showToast(t("supplierInvoices.takeoverDone", { count: result.added, title: result.order_title }), "success");
            void reload();
          }} />
      ) : null}
      {vatOpen ? <InputVatModal bk={bk} money={money} onClose={() => setVatOpen(false)} /> : null}
      {settingsOpen ? <SettingsModal bk={bk} onClose={() => { setSettingsOpen(false); void reload(); }} /> : null}
    </div>
  );
}

// --- Einstellungen (Vier-Augen) -------------------------------------------------------------------

function SettingsModal({ bk, onClose }: { bk: (path: string) => string; onClose: () => void }) {
  const t = useTranslations("finances");
  const showToast = useToast();
  const [fourEyes, setFourEyes] = useState<boolean | null>(null);
  useEffect(() => {
    browserApiFetch<SupplierInvoiceSettingsRead>(bk("/api/finance/supplier-invoices/settings"))
      .then((data) => setFourEyes(data.four_eyes)).catch(() => setFourEyes(false));
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, []);
  async function save(next: boolean) {
    setFourEyes(next);
    try {
      await browserApiFetch(bk("/api/finance/supplier-invoices/settings"), { method: "PUT", body: JSON.stringify({ four_eyes: next }) });
      showToast(t("supplierInvoices.settingsSaved"), "success");
    } catch (error) {
      setFourEyes(!next);
      showToast(supplierErrorMessage(error, t, "supplierInvoices.saveFailed"), "error");
    }
  }
  return (
    <Modal open title={t("supplierInvoices.settingsTitle")} onClose={onClose}>
      <Switch checked={!!fourEyes} disabled={fourEyes === null} onChange={(value) => void save(value)}
              label={t("supplierInvoices.fourEyesLabel")} help={t("supplierInvoices.fourEyesHelp")} />
    </Modal>
  );
}

// --- Vorsteuer je Satz (Auswertung, keine MWST-Abrechnung) ---------------------------------------------------

function InputVatModal({ bk, money, onClose }: { bk: (path: string) => string; money: (rp: number) => string; onClose: () => void }) {
  const t = useTranslations("finances");
  const year = new Date().getFullYear();
  const [from, setFrom] = useState(`${year}-01-01`);
  const [to, setTo] = useState(`${year}-12-31`);
  const [report, setReport] = useState<InputVatReport | null>(null);
  const [failed, setFailed] = useState(false);
  useEffect(() => {
    if (!from || !to) return;
    const params = new URLSearchParams({ date_from: from, date_to: to });
    browserApiFetch<InputVatReport>(bk(`/api/finance/supplier-invoices-vat-report?${params.toString()}`))
      .then((data) => { setReport(data); setFailed(false); })
      .catch(() => setFailed(true));
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [from, to]);
  return (
    <Modal open title={t("supplierInvoices.vatReportTitle")} onClose={onClose}>
      <p className="muted">{t("supplierInvoices.vatReportHint")}</p>
      <div className="si-form-grid">
        <label className="field-stack">
          <span className="field-label">{t("supplierInvoices.vatReportFrom")}</span>
          <DateInput value={from} onChange={setFrom} />
        </label>
        <label className="field-stack">
          <span className="field-label">{t("supplierInvoices.vatReportTo")}</span>
          <DateInput value={to} onChange={setTo} />
        </label>
      </div>
      {failed ? <StatusBanner tone="error" message={t("supplierInvoices.loadFailed")} /> : null}
      <DataTable
        columns={[t("supplierInvoices.vatReportRate"), { key: "captured", label: t("supplierInvoices.vatReportCaptured"), numeric: true },
          { key: "reduced", label: t("supplierInvoices.vatReportReduced"), numeric: true }, { key: "vat", label: t("supplierInvoices.inputVat"), numeric: true }]}
        emptyMessage={t("supplierInvoices.vatReportEmpty")}
      >
        {(report?.rows ?? []).map((row) => (
          <tr key={row.rate_bp}>
            <td className="num">{(row.rate_bp / 100).toFixed(1)} %</td>
            <td className="num num-end">{money(row.captured_vat_rappen)}</td>
            <td className="num num-end">{money(row.reduced_vat_rappen)}</td>
            <td className="num num-end">{money(row.vat_rappen)}</td>
          </tr>
        ))}
      </DataTable>
      {report && report.rows.length > 0 ? <p className="si-sum-row num">{t("supplierInvoices.vatReportTotal")}: {money(report.vat_rappen)}</p> : null}
    </Modal>
  );
}

// --- Erfassen (Entwurf) ---------------------------------------------------------------------------

type LineDraft = { key: string; description: string; amount: string; account: string; vat: string; event: string | null; project: string | null };

let lineCounter = 0;
function newLine(partial?: Partial<LineDraft>): LineDraft {
  lineCounter += 1;
  return { key: `l${lineCounter}`, description: "", amount: "", account: "", vat: "", event: null, project: null, ...partial };
}

type Suggested = Partial<Record<"partner" | "reference" | "invoiceDate" | "dueDate" | "amount" | "iban" | "payRef", boolean>>;

function SupplierInvoiceEditor({ invoice, bk, money, onBack, onSaved }: {
  invoice: SupplierInvoice | null;
  bk: (path: string) => string;
  money: (rp: number) => string;
  onBack: () => void;
  onSaved: (invoice: SupplierInvoice) => void;
}) {
  const t = useTranslations("finances");
  const showToast = useToast();
  const fileInput = useRef<HTMLInputElement | null>(null);
  const [partners, setPartners] = useState<PartnerOption[]>([]);
  const [accountsChart, setAccountsChart] = useState<LedgerAccountNode[]>([]);
  const [accountsState, setAccountsState] = useState<"error" | "empty" | null>(null);
  const [settings, setSettings] = useState<SupplierInvoiceSettingsRead | null>(null);
  const [receipts, setReceipts] = useState<FinanceReceipt[]>([]);
  const [file, setFile] = useState<File | null>(null);
  const [preview, setPreview] = useState<string | null>(null);
  const [scanState, setScanState] = useState<"idle" | "busy" | "done" | "nothing" | "unavailable" | "failed">("idle");
  const [scanCount, setScanCount] = useState(0);
  const [suggested, setSuggested] = useState<Suggested>({});
  const [vendorHint, setVendorHint] = useState<string | null>(null);
  const [tab, setTab] = useState<"receipt" | "form">("form");

  const [partner, setPartner] = useState<string>(invoice?.partner_id ?? "");
  const [reference, setReference] = useState(invoice?.supplier_reference ?? "");
  const [invoiceDate, setInvoiceDate] = useState(invoice?.invoice_date ?? todayIso());
  const [dueDate, setDueDate] = useState(invoice?.due_date ?? "");
  const [amount, setAmount] = useState(invoice ? (invoice.total_rappen / 100).toFixed(2) : "");
  const [iban, setIban] = useState(invoice?.creditor_iban ?? "");
  const [refType, setRefType] = useState<PaymentReferenceType>(invoice?.reference_type ?? "NON");
  const [payRef, setPayRef] = useState(invoice?.reference ?? "");
  const [message, setMessage] = useState(invoice?.message ?? "");
  const [note, setNote] = useState(invoice?.note ?? "");
  // Skonto-Bedingung (Prozent als Text, z. B. «2») und «Vorsteuer laut Beleg» je Satz-Code (CHF als Text; leer = berechnet)
  const [discountPct, setDiscountPct] = useState(invoice?.discount_bp ? (invoice.discount_bp / 100).toString() : "");
  const [discountUntil, setDiscountUntil] = useState(invoice?.discount_until ?? "");
  const [declared, setDeclared] = useState<Record<string, string>>(
    Object.fromEntries((invoice?.vat_declared ?? []).map((d) => [d.code, (d.vat_rappen / 100).toFixed(2)])),
  );
  const [lines, setLines] = useState<LineDraft[]>(invoice && invoice.lines.length
    ? invoice.lines.map((l) => newLine({ description: l.description, amount: (l.amount_rappen / 100).toFixed(2), account: l.expense_account_id ?? "",
      vat: l.vat_code ?? "", event: l.event_id, project: l.project_id }))
    : [newLine()]);
  const [saving, setSaving] = useState(false);
  const [current, setCurrent] = useState<SupplierInvoice | null>(invoice);
  // Privatperson ohne Kontaktdaten-Recht: Zahlungsangaben gesperrt (der Server lässt sie unverändert)
  const paymentLocked = !!current?.address_hidden;

  useEffect(() => {
    browserApiFetch<{ items: PartnerOption[] }>("/api/partners?status=active&limit=200&role=supplier")
      .then(async (sup) => {
        const cred = await browserApiFetch<{ items: PartnerOption[] }>("/api/partners?status=active&limit=200&role=creditor").catch(() => ({ items: [] }));
        const merged = new Map<string, PartnerOption>();
        [...(sup.items ?? []), ...(cred.items ?? [])].forEach((p) => merged.set(p.id, p));
        setPartners([...merged.values()].sort((a, b) => a.display_name.localeCompare(b.display_name)));
      })
      .catch(() => setPartners([]));
    // Ohne Buchhaltung (nur Kassenbuch) die Aufwand-Kategorien des Buchs (1.19: vorher 403 → «Keine Ergebnisse»)
    loadPostingAccounts(bk)
      .then((accounts) => {
        const usable = accounts.filter((a) => !a.is_group && !a.is_archived && !a.is_money_account
          && (a.kind === "expense" || a.kind === "asset" || a.kind === "clearing")
          && !["receivables", "payables", "equity", "opening", "vat_input", "vat_payable", "rounding_difference"].includes(a.template_key ?? ""));
        setAccountsChart(usable);
        setAccountsState(usable.some((a) => a.kind === "expense") ? null : "empty");
      })
      .catch(() => {
        setAccountsChart([]);
        setAccountsState("error");
      });
    browserApiFetch<SupplierInvoiceSettingsRead>(bk("/api/finance/supplier-invoices/settings")).then(setSettings).catch(() => setSettings(null));
    if (invoice) {
      browserApiFetch<FinanceReceipt[]>(`/api/finance/supplier-invoices/${invoice.id}/receipts`).then(setReceipts).catch(() => setReceipts([]));
    }
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, []);

  useEffect(() => () => { if (preview) URL.revokeObjectURL(preview); }, [preview]);

  const lineSum = lines.reduce((sum, line) => sum + (parseAmountToRappen(line.amount) ?? 0), 0);
  const total = parseAmountToRappen(amount);
  const sumMatches = total !== null && total === lineSum;
  const accountLabel = (a: LedgerAccountNode) => `${a.number ? `${a.number} ` : ""}${categoryLabel(a, t)}`;
  const vatRates = settings?.vat_enabled ? settings.vat_rates : [];

  async function pickFile(next: File | null) {
    if (!next) return;
    setFile(next);
    setPreview(next.type.startsWith("image/") ? URL.createObjectURL(next) : null);
    setScanState("busy");
    try {
      const body = new FormData();
      body.append("file", next);
      const result = await browserApiFetch<SupplierInvoiceScanResult>("/api/finance/supplier-invoices/scan", {
        method: "POST", body, timeoutMs: LONG_RUNNING_TIMEOUT_MS,
      });
      if (!result.available) { setScanState("unavailable"); return; }
      applySuggestion(result);
    } catch {
      setScanState("failed");
    }
  }

  function applySuggestion(result: SupplierInvoiceScanResult) {
    const marks: Suggested = {};
    if (result.partner_id && !partner) { setPartner(result.partner_id); marks.partner = true; }
    if (!result.partner_id && result.vendor) setVendorHint(result.vendor);
    if (result.supplier_reference && !reference) { setReference(result.supplier_reference); marks.reference = true; }
    if (result.invoice_date) { setInvoiceDate(result.invoice_date); marks.invoiceDate = true; }
    if (result.due_date && !dueDate) { setDueDate(result.due_date); marks.dueDate = true; }
    if (result.amount_rappen && !amount) {
      const value = (result.amount_rappen / 100).toFixed(2);
      setAmount(value);
      marks.amount = true;
      if (lines.length === 1 && !lines[0].amount) setLines([{ ...lines[0], amount: value }]);
    }
    if (result.iban && !iban) { setIban(result.iban); marks.iban = true; }
    if (result.reference && result.reference_type && !payRef) { setRefType(result.reference_type); setPayRef(result.reference); marks.payRef = true; }
    if (result.message && !message) setMessage(result.message);
    const count = Object.values(marks).filter(Boolean).length;
    setSuggested(marks);
    setScanCount(count);
    setScanState(count > 0 ? "done" : "nothing");
  }

  function discardSuggestions() {
    if (suggested.partner) setPartner("");
    if (suggested.reference) setReference("");
    if (suggested.invoiceDate) setInvoiceDate(todayIso());
    if (suggested.dueDate) setDueDate("");
    if (suggested.amount) setAmount("");
    if (suggested.iban) setIban("");
    if (suggested.payRef) { setRefType("NON"); setPayRef(""); }
    setSuggested({});
    setScanState("idle");
  }

  const parsedDiscount = parseDiscountBp(discountPct);
  const discountInvalid = parsedDiscount === undefined;
  const discountBp = parsedDiscount ?? null;
  // Berechnete Vorsteuer je Satz-Code wie der Server (Brutto × Satz / (100 % + Satz), kaufmännisch auf den Rappen)
  const vatCodes = [...new Set(lines.map((line) => line.vat).filter(Boolean))];
  const computedVat = (code: string): number | null => {
    const rate = vatRates.find((r) => r.code === code);
    if (!rate) return null;
    const gross = lines.filter((line) => line.vat === code).reduce((sum, line) => sum + (parseAmountToRappen(line.amount) ?? 0), 0);
    return Math.floor((2 * gross * rate.rate_bp + (10_000 + rate.rate_bp)) / (2 * (10_000 + rate.rate_bp)));
  };

  function payload(): SupplierInvoiceWrite {
    return {
      partner_id: partner,
      supplier_reference: reference.trim() || null,
      invoice_date: invoiceDate || null,
      due_date: dueDate || null,
      iban: iban.trim() || null,
      reference_type: refType,
      reference: refType === "NON" ? null : payRef.trim() || null,
      message: refType === "NON" ? message.trim() || null : null,
      note: note.trim() || null,
      lines: lines.map((line) => ({
        description: line.description.trim(),
        amount_rappen: parseAmountToRappen(line.amount) ?? 0,
        expense_account_id: line.account,
        vat_code: line.vat || null,
        event_id: line.event,
        project_id: line.project,
      })),
      vat_declared: Object.entries(declared)
        .filter(([code, value]) => value.trim() && lines.some((line) => line.vat === code))
        .map(([code, value]) => ({ vat_code: code, vat_rappen: parseAmountToRappen(value) ?? -1 })),
      discount_bp: discountBp,
      discount_until: discountBp ? discountUntil || null : null,
      lock_version: current?.lock_version ?? null,
    };
  }

  async function save(capture: boolean) {
    setSaving(true);
    try {
      let saved = current
        ? await browserApiFetch<SupplierInvoice>(`/api/finance/supplier-invoices/${current.id}`, { method: "PUT", body: JSON.stringify(payload()) })
        : await browserApiFetch<SupplierInvoice>(bk("/api/finance/supplier-invoices"), { method: "POST", body: JSON.stringify(payload()) });
      setCurrent(saved);
      if (file) {
        const body = new FormData();
        body.append("files", file);
        await browserApiFetch(`/api/finance/supplier-invoices/${saved.id}/receipts`, { method: "POST", body, timeoutMs: LONG_RUNNING_TIMEOUT_MS })
          .then(() => setFile(null))
          .catch((error) => showToast(supplierErrorMessage(error, t, "supplierInvoices.receiptFailed"), "error"));
      }
      if (capture) {
        saved = await browserApiFetch<SupplierInvoice>(`/api/finance/supplier-invoices/${saved.id}/capture`, { method: "POST" });
        showToast(t("supplierInvoices.captured", { number: saved.number ?? "" }), "success");
      } else {
        showToast(t("supplierInvoices.draftSaved"), "success");
      }
      onSaved(saved);
    } catch (error) {
      showToast(supplierErrorMessage(error, t, "supplierInvoices.saveFailed"), "error");
    } finally {
      setSaving(false);
    }
  }

  const canSave = !!partner && lines.every((line) => line.description.trim() && line.account && (parseAmountToRappen(line.amount) ?? 0) > 0)
    && !discountInvalid && (!discountBp || !!discountUntil);
  const mark = (key: keyof Suggested) => (suggested[key] ? <Badge variant="info">{t("supplierInvoices.suggestion")}</Badge> : null);
  const updateLine = (key: string, patch: Partial<LineDraft>) => setLines((cur) => cur.map((l) => (l.key === key ? { ...l, ...patch } : l)));

  const receiptPane = (
    <section className="panel si-receipt-pane" aria-label={t("supplierInvoices.receiptTitle")}>
      <h2 className="si-section-title">{t("supplierInvoices.receiptTitle")}</h2>
      {preview ? <img className="si-receipt-preview" src={preview} alt={t("supplierInvoices.receiptPreviewAlt")} /> : null}
      {file && !preview ? <p className="si-receipt-file">{file.name}</p> : null}
      {receipts.map((receipt) => (
        <a key={receipt.id} className="si-receipt-file" href={`${browserApiBaseUrl}/api/finance/receipts/${receipt.id}/content`} target="_blank" rel="noreferrer">
          {receipt.file_name}
        </a>
      ))}
      {!file && receipts.length === 0 ? <p className="muted si-drop-hint">{t("supplierInvoices.dropHint")}</p> : null}
      <input ref={fileInput} type="file" className="sr-only" accept="application/pdf,image/*" capture="environment"
             onChange={(e) => void pickFile(e.target.files?.[0] ?? null)} tabIndex={-1} aria-hidden="true" />
      <button type="button" className="button-secondary" onClick={() => fileInput.current?.click()} data-help-id="finances.supplier_invoices.receipt">
        {file || receipts.length ? t("supplierInvoices.receiptReplace") : t("supplierInvoices.receiptChoose")}
      </button>
      {scanState === "busy" ? <StatusBanner tone="info" message={t("supplierInvoices.scanBusy")} /> : null}
      {scanState === "nothing" ? <StatusBanner tone="info" message={t("supplierInvoices.scanNothing")} /> : null}
      {scanState === "unavailable" ? <StatusBanner tone="info" message={t("supplierInvoices.scanUnavailable")} /> : null}
      {scanState === "failed" ? <StatusBanner tone="info" message={t("supplierInvoices.scanFailed")} /> : null}
    </section>
  );

  return (
    <div className="si-page">
      <div className="si-editor-head">
        <button type="button" className="button-secondary button-ghost" onClick={onBack} aria-label={t("supplierInvoices.back")}>←</button>
        <h1 className="si-editor-title">{current ? t("supplierInvoices.editTitle") : t("supplierInvoices.new")}</h1>
        {current ? <Badge variant="neutral">{t("supplierInvoices.status.draft")}</Badge> : null}
      </div>

      <div className="si-mobile-tabs">
        <SegmentedControl<"receipt" | "form">
          value={tab}
          onChange={setTab}
          options={[{ value: "receipt", label: t("supplierInvoices.tabReceipt") }, { value: "form", label: t("supplierInvoices.tabForm") }]}
          aria-label={t("supplierInvoices.tabsAria")}
        />
      </div>

      <div className="si-editor-grid" data-tab={tab}>
        {receiptPane}
        <section className="panel si-form-pane">
          {scanState === "done" ? (
            <div className="si-suggest-banner">
              <StatusBanner tone="info" message={t("supplierInvoices.suggestBanner", { count: scanCount })} />
              <button type="button" className="button-secondary button-ghost" onClick={discardSuggestions}>{t("supplierInvoices.discardSuggestions")}</button>
            </div>
          ) : null}
          {current?.duplicate_of ? (
            <StatusBanner tone="warning" message={t("supplierInvoices.duplicateWarning", { number: current.duplicate_of.number ?? "" })} />
          ) : null}
          {current?.partner_iban_differs ? <StatusBanner tone="warning" message={t("supplierInvoices.ibanDiffers")} /> : null}

          <div className="si-form-grid">
            <div className="field-stack si-span-2">
              <span className="field-label" id="si-partner-label">{t("supplierInvoices.supplierLabel")} {mark("partner")}</span>
              <SearchableSelect
                options={partners}
                getId={(p) => p.id}
                getLabel={(p) => p.display_name}
                value={partner}
                onChange={(p) => setPartner(p ? p.id : "")}
                placeholder={t("supplierInvoices.supplierPlaceholder")}
                triggerProps={{ "aria-labelledby": "si-partner-label" }}
              />
              {suggested.partner ? <span className="field-help">{t("supplierInvoices.recognizedByIban")}</span> : null}
              {vendorHint && !partner ? <span className="field-help">{t("supplierInvoices.vendorHint", { name: vendorHint })}</span> : null}
              {partners.length === 0 ? <span className="field-help">{t("supplierInvoices.noSuppliers")}</span> : null}
            </div>
            <label className="field-stack">
              <span className="field-label">{t("supplierInvoices.referenceLabel")} {mark("reference")}</span>
              <input value={reference} maxLength={60} onChange={(e) => setReference(e.target.value)} />
            </label>
            <label className="field-stack">
              <span className="field-label">{t("supplierInvoices.amountLabel")} {mark("amount")}</span>
              <input value={amount} inputMode="decimal" onChange={(e) => setAmount(e.target.value)} className="num" />
            </label>
            <label className="field-stack">
              <span className="field-label">{t("supplierInvoices.invoiceDateLabel")} {mark("invoiceDate")}</span>
              <DateInput value={invoiceDate} onChange={setInvoiceDate} />
              {settings?.locked_until && invoiceDate && invoiceDate <= settings.locked_until ? (
                <span className="field-help">
                  {t("supplierInvoices.vatDateShiftHint", { date: formatDate(nextDayIso(settings.locked_until)) })}
                </span>
              ) : null}
            </label>
            <label className="field-stack">
              <span className="field-label">{t("supplierInvoices.dueDateLabel")} {mark("dueDate")}</span>
              <DateInput value={dueDate} onChange={setDueDate} />
            </label>
            <label className="field-stack si-span-2">
              <span className="field-label">{t("supplierInvoices.ibanLabel")} {mark("iban")}</span>
              <input value={paymentLocked ? t("supplierInvoices.protectedValue") : iban} maxLength={42} autoComplete="off"
                     disabled={paymentLocked} onChange={(e) => setIban(e.target.value)} />
            </label>
            <label className="field-stack">
              <span className="field-label">{t("supplierInvoices.refTypeLabel")}</span>
              <Select value={refType} disabled={paymentLocked} onChange={(e) => setRefType(e.target.value as PaymentReferenceType)}>
                <option value="NON">{t("paymentOrders.refNON")}</option>
                <option value="QRR">{t("paymentOrders.refQRR")}</option>
                <option value="SCOR">{t("paymentOrders.refSCOR")}</option>
              </Select>
            </label>
            {refType === "NON" ? (
              <label className="field-stack">
                <span className="field-label">{t("supplierInvoices.messageLabel")}</span>
                <input value={message} maxLength={140} onChange={(e) => setMessage(e.target.value)} />
              </label>
            ) : (
              <label className="field-stack">
                <span className="field-label">{t("supplierInvoices.payReferenceLabel")} {mark("payRef")}</span>
                <input value={paymentLocked ? t("supplierInvoices.protectedValue") : payRef} maxLength={40} disabled={paymentLocked}
                       onChange={(e) => setPayRef(e.target.value)} />
              </label>
            )}
          </div>

          <h2 className="si-section-title">{t("supplierInvoices.linesTitle")}</h2>
          <div className="si-lines">
            {lines.map((line, index) => (
              <div className="si-line" key={line.key}>
                <label className="field-stack si-line-text">
                  <span className="field-label">{t("supplierInvoices.lineText")}</span>
                  <input value={line.description} maxLength={200} onChange={(e) => updateLine(line.key, { description: e.target.value })} />
                </label>
                <label className="field-stack si-line-amount">
                  <span className="field-label">{t("supplierInvoices.lineAmount")}</span>
                  <input value={line.amount} inputMode="decimal" className="num" onChange={(e) => updateLine(line.key, { amount: e.target.value })} />
                </label>
                <div className="field-stack si-line-account">
                  <span className="field-label" id={`${line.key}-acc`}>{t("supplierInvoices.lineAccount")}</span>
                  <SearchableSelect options={accountsChart} getId={(a) => a.id} getLabel={accountLabel} value={line.account}
                    onChange={(a) => updateLine(line.key, { account: a ? a.id : "" })} triggerProps={{ "aria-labelledby": `${line.key}-acc` }} />
                </div>
                {vatRates.length > 0 ? (
                  <label className="field-stack si-line-vat">
                    <span className="field-label">{t("supplierInvoices.lineVat")}</span>
                    <Select value={line.vat} onChange={(e) => updateLine(line.key, { vat: e.target.value })}>
                      <option value="">{t("supplierInvoices.noVat")}</option>
                      {vatRates.map((rate) => <option key={rate.code} value={rate.code}>{rate.label} ({(rate.rate_bp / 100).toFixed(1)} %)</option>)}
                    </Select>
                  </label>
                ) : null}
                <div className="field-stack si-line-event">
                  <span className="field-label" id={`${line.key}-ev`}>{t("supplierInvoices.lineEvent")}</span>
                  <EventPicker value={line.event} onChange={(option) => updateLine(line.key, { event: option ? option.id : null })} labelledBy={`${line.key}-ev`} nullLabel={t("supplierInvoices.none")} />
                </div>
                <div className="field-stack si-line-project">
                  <span className="field-label" id={`${line.key}-pr`}>{t("supplierInvoices.lineProject")}</span>
                  <ProjectPicker value={line.project} onChange={(option) => updateLine(line.key, { project: option ? option.id : null })} labelledBy={`${line.key}-pr`} nullLabel={t("supplierInvoices.none")} />
                </div>
                {lines.length > 1 ? (
                  <button type="button" className="button-secondary button-ghost si-line-remove" onClick={() => setLines((cur) => cur.filter((l) => l.key !== line.key))}
                          aria-label={t("supplierInvoices.removeLine", { index: index + 1 })}>
                    {t("supplierInvoices.remove")}
                  </button>
                ) : null}
              </div>
            ))}
            <button type="button" className="button-secondary" onClick={() => setLines((cur) => [...cur, newLine()])}>{t("supplierInvoices.addLine")}</button>
            <PostingAccountsHint state={accountsState} kind="expense" />
          </div>

          <p className={`si-control num ${total === null ? "" : sumMatches ? "si-control-ok" : "si-control-diff"}`} aria-live="polite">
            {total === null
              ? t("supplierInvoices.controlNoTotal", { sum: money(lineSum) })
              : sumMatches
                ? t("supplierInvoices.controlOk", { sum: money(lineSum), total: money(total) })
                : t("supplierInvoices.controlDiff", { sum: money(lineSum), total: money(total), diff: money(Math.abs(total - lineSum)) })}
          </p>

          {vatCodes.length > 0 ? (
            <div className="si-declared">
              <h2 className="si-section-title">{t("supplierInvoices.vatDeclaredTitle")}</h2>
              <p className="muted">{t("supplierInvoices.vatDeclaredHelp")}</p>
              {vatCodes.map((code) => {
                const computed = computedVat(code);
                const value = declared[code] ?? "";
                const diff = value.trim() && computed !== null ? (parseAmountToRappen(value) ?? 0) - computed : 0;
                const rate = vatRates.find((r) => r.code === code);
                return (
                  <label className="field-stack" key={code}>
                    <span className="field-label">
                      {t("supplierInvoices.vatDeclaredLabel", { rate: rate ? rate.label : code, computed: computed !== null ? money(computed) : "–" })}
                    </span>
                    <input value={value} inputMode="decimal" className="num" placeholder={computed !== null ? (computed / 100).toFixed(2) : ""}
                           onChange={(e) => setDeclared((cur) => ({ ...cur, [code]: e.target.value }))} />
                    {diff ? <span className="field-help">{t("supplierInvoices.vatDeclaredDiff", { diff: money(diff) })}</span> : null}
                  </label>
                );
              })}
            </div>
          ) : null}

          <div className="si-form-grid">
            <label className="field-stack">
              <span className="field-label">{t("supplierInvoices.discountLabel")}</span>
              <input value={discountPct} inputMode="decimal" className="num" placeholder="2" onChange={(e) => setDiscountPct(e.target.value)}
                     aria-invalid={discountInvalid || undefined} aria-describedby="si-discount-pct-help" />
              <span className={discountInvalid ? "field-error" : "field-help"} id="si-discount-pct-help">
                {discountInvalid ? t("supplierInvoices.discountInvalid") : t("supplierInvoices.discountHelp")}
              </span>
            </label>
            <label className="field-stack">
              <span className="field-label">{t("supplierInvoices.discountUntilLabel")}</span>
              <DateInput value={discountUntil} onChange={setDiscountUntil} />
            </label>
          </div>

          <label className="field-stack">
            <span className="field-label">{t("supplierInvoices.noteLabel")}</span>
            <textarea value={note} maxLength={2000} onChange={(e) => setNote(e.target.value)} />
          </label>
          {settings?.method === "double" ? <p className="muted">{t("supplierInvoices.bookingHintDouble")}</p> : <p className="muted">{t("supplierInvoices.bookingHintCash")}</p>}

          <div className="si-editor-actions">
            <button type="button" className="button-secondary" onClick={onBack}>{t("supplierInvoices.cancel")}</button>
            <button type="button" className="button-secondary" disabled={saving || !canSave} onClick={() => void save(false)}>{t("supplierInvoices.saveDraft")}</button>
            <button type="button" className="button-primary" disabled={saving || !canSave || !dueDate || !invoiceDate || (total !== null && !sumMatches)}
                    onClick={() => void save(true)} data-help-id="finances.supplier_invoices.capture">
              {t("supplierInvoices.capture")}
            </button>
          </div>
        </section>
      </div>
    </div>
  );
}

// --- Detail ---------------------------------------------------------------------------------------

function SupplierInvoiceDetail({ invoice, accounts, money, canWrite, fourEyes, onBack, onChange, onPay, onEdit }: {
  invoice: SupplierInvoice;
  accounts: FinanceAccount[];
  money: (rp: number) => string;
  canWrite: boolean;
  fourEyes: boolean;
  onBack: () => void;
  onChange: (invoice: SupplierInvoice) => void;
  onPay: (id: string) => void;
  onEdit: () => void;
}) {
  const t = useTranslations("finances");
  const showToast = useToast();
  const { requestReason, dialog } = useReasonDialog();
  const [paymentOpen, setPaymentOpen] = useState(false);
  const [receipts, setReceipts] = useState<FinanceReceipt[]>([]);
  const fileInput = useRef<HTMLInputElement | null>(null);
  const open = invoice.status === "open" || invoice.status === "partially_paid";

  useEffect(() => {
    browserApiFetch<FinanceReceipt[]>(`/api/finance/supplier-invoices/${invoice.id}/receipts`).then(setReceipts).catch(() => setReceipts([]));
  }, [invoice.id, invoice.receipt_count]);

  async function act(path: string, body?: unknown, successKey?: string) {
    try {
      const next = await browserApiFetch<SupplierInvoice>(`/api/finance/supplier-invoices/${invoice.id}${path}`, {
        method: "POST", body: body === undefined ? undefined : JSON.stringify(body),
      });
      onChange(next);
      if (successKey) showToast(t(successKey), "success");
    } catch (error) {
      showToast(supplierErrorMessage(error, t, "supplierInvoices.saveFailed"), "error");
    }
  }

  async function cancelInvoice() {
    const reason = await requestReason({ title: t("supplierInvoices.cancelTitle"), description: t("supplierInvoices.cancelDescription"),
      confirmLabel: t("supplierInvoices.cancelConfirm"), tone: "danger" });
    if (reason) await act("/cancel", { reason }, "supplierInvoices.cancelled");
  }

  async function writeOff() {
    const reason = await requestReason({ title: t("supplierInvoices.writeOffTitle"),
      description: t("supplierInvoices.writeOffDescription", { open: money(invoice.open_rappen) }),
      confirmLabel: t("supplierInvoices.writeOffConfirm"), tone: "danger" });
    if (reason) await act("/write-off", { reason }, "supplierInvoices.writtenOff");
  }

  async function reversePayment(paymentId: string) {
    const reason = await requestReason({ title: t("supplierInvoices.reverseTitle"), description: t("supplierInvoices.reverseDescription"),
      confirmLabel: t("supplierInvoices.reverseConfirm"), tone: "danger" });
    if (reason) await act(`/payments/${paymentId}/reverse`, { reason }, "supplierInvoices.reversed");
  }

  async function upload(file: File | null) {
    if (!file) return;
    const body = new FormData();
    body.append("files", file);
    try {
      await browserApiFetch(`/api/finance/supplier-invoices/${invoice.id}/receipts`, { method: "POST", body, timeoutMs: LONG_RUNNING_TIMEOUT_MS });
      setReceipts(await browserApiFetch<FinanceReceipt[]>(`/api/finance/supplier-invoices/${invoice.id}/receipts`));
    } catch (error) {
      showToast(supplierErrorMessage(error, t, "supplierInvoices.receiptFailed"), "error");
    }
  }

  const actions: ActionMenuItem[] = [];
  if (canWrite && invoice.status === "draft") actions.push({ label: t("supplierInvoices.edit"), onClick: onEdit });
  if (canWrite && open) actions.push({ label: t("supplierInvoices.addPayment"), onClick: () => setPaymentOpen(true) });
  if (canWrite && open && !invoice.payment_order) {
    actions.push({ label: t("supplierInvoices.writeOffAction"), onClick: () => void writeOff() });
  }
  if (canWrite && invoice.status === "open" && !invoice.payment_order) {
    actions.push({ label: t("supplierInvoices.cancelAction"), onClick: () => void cancelInvoice(), danger: true, separatorBefore: true });
  }

  return (
    <div className="si-page">
      <div className="si-editor-head">
        <button type="button" className="button-secondary button-ghost" onClick={onBack} aria-label={t("supplierInvoices.back")}>←</button>
        <h1 className="si-editor-title">{invoice.partner_name ?? "–"}{invoice.number ? <span className="muted"> · {invoice.number}</span> : null}</h1>
        <SupplierStatusBadge status={invoice.status} inOrder={!!invoice.payment_order} approved={invoice.approved} fourEyes={fourEyes} />
        <div className="si-editor-actions">
          {invoice.can_approve ? (
            <button type="button" className="button-primary" onClick={() => void act("/approve", undefined, "supplierInvoices.approvedToast")}
                    data-help-id="finances.supplier_invoices.approve">{t("supplierInvoices.approve")}</button>
          ) : null}
          {canWrite && open && !invoice.payment_order && invoice.approved ? (
            <button type="button" className="button-secondary" onClick={() => onPay(invoice.id)}>{t("supplierInvoices.takeover")}</button>
          ) : null}
          {actions.length ? <ActionMenu items={actions} ariaLabel={t("supplierInvoices.detailActionsAria")} /> : null}
        </div>
      </div>

      {invoice.needs_approval ? (
        <StatusBanner tone="warning" message={invoice.can_approve ? t("supplierInvoices.needsApprovalOther") : t("supplierInvoices.needsApprovalSelf")} />
      ) : null}
      {invoice.status === "cancelled" ? (
        <StatusBanner tone="info" message={t("supplierInvoices.cancelledBanner", { date: invoice.cancelled_on ? formatDate(invoice.cancelled_on) : "", reason: invoice.cancel_reason ?? "" })} />
      ) : null}
      {invoice.status !== "draft" && invoice.status !== "cancelled" ? <p className="muted">{t("supplierInvoices.lockedHint")}</p> : null}
      {invoice.vat_date_shifted && invoice.vat_date ? (
        <StatusBanner tone="info" message={t("supplierInvoices.vatDateShifted", { date: formatDate(invoice.vat_date) })} />
      ) : null}

      <section className="panel">
        <dl className="si-summary">
          <div><dt>{t("supplierInvoices.referenceLabel")}</dt><dd>{invoice.supplier_reference ?? "–"}</dd></div>
          <div><dt>{t("supplierInvoices.invoiceDateLabel")}</dt><dd className="num">{invoice.invoice_date ? formatDate(invoice.invoice_date) : "–"}</dd></div>
          {invoice.vat_date_shifted && invoice.vat_date ? (
            <div><dt>{t("supplierInvoices.vatDateLabel")}</dt><dd className="num">{formatDate(invoice.vat_date)}</dd></div>
          ) : null}
          <div><dt>{t("supplierInvoices.dueDateLabel")}</dt><dd className="num"><DueCell due={invoice.due_date} status={invoice.status} t={t} /></dd></div>
          <div><dt>{t("supplierInvoices.amountLabel")}</dt><dd className="num">{money(invoice.total_rappen)}</dd></div>
          <div><dt>{t("supplierInvoices.colOpen")}</dt><dd className="num">{money(invoice.open_rappen)}</dd></div>
          {invoice.vat_rappen > 0 ? (
            <div>
              <dt>{t("supplierInvoices.inputVat")}</dt>
              <dd className="num">
                {money(invoice.vat_rappen)}
                {invoice.vat_declared?.length ? <span className="si-due">{t("supplierInvoices.vatDeclaredBadge")}</span> : null}
              </dd>
            </div>
          ) : null}
          {invoice.discount_bp ? (
            <div>
              <dt>{t("supplierInvoices.discountLabel")}</dt>
              <dd className="num">{t("supplierInvoices.discountTerms", { pct: (invoice.discount_bp / 100).toString(), date: invoice.discount_until ? formatDate(invoice.discount_until) : "" })}</dd>
            </div>
          ) : null}
          {invoice.discount_total_rappen ? <div><dt>{t("supplierInvoices.discountTaken")}</dt><dd className="num">{money(invoice.discount_total_rappen)}</dd></div> : null}
          {invoice.write_off_rappen ? <div><dt>{t("supplierInvoices.writtenOffLabel")}</dt><dd className="num">{money(invoice.write_off_rappen)}</dd></div> : null}
          <div>
            <dt>{t("supplierInvoices.ibanLabel")}</dt>
            <dd>{invoice.address_hidden ? t("supplierInvoices.protectedValue") : invoice.creditor_iban ?? "–"}</dd>
          </div>
          <div>
            <dt>{t("supplierInvoices.addressLabel")}</dt>
            <dd>{invoice.address_hidden ? t("supplierInvoices.protectedValue")
              : [invoice.creditor_street && `${invoice.creditor_street} ${invoice.creditor_building ?? ""}`.trim(),
                 [invoice.creditor_postal_code, invoice.creditor_town].filter(Boolean).join(" ")].filter(Boolean).join(", ") || "–"}</dd>
          </div>
          <div>
            <dt>{t("supplierInvoices.payReferenceLabel")}</dt>
            <dd>{invoice.reference_type === "NON" ? invoice.message ?? "–" : `${invoice.reference_type} ${invoice.reference ?? ""}`}</dd>
          </div>
          {invoice.payment_order ? (
            <div><dt>{t("supplierInvoices.paymentOrderLabel")}</dt><dd>{invoice.payment_order.title}</dd></div>
          ) : null}
        </dl>
        {invoice.note ? <p className="si-note">{invoice.note}</p> : null}
      </section>

      <section className="panel">
        <DataToolbar title={t("supplierInvoices.linesTitle")} />
        <DataTable
          columns={[
            t("supplierInvoices.lineText"), t("supplierInvoices.lineAccount"),
            { key: "net", label: t("supplierInvoices.lineNet"), numeric: true },
            { key: "vat", label: t("supplierInvoices.inputVat"), numeric: true },
            { key: "amount", label: t("supplierInvoices.lineAmount"), numeric: true },
          ]}
          emptyMessage={t("supplierInvoices.noLines")}
        >
          {invoice.lines.map((line) => (
            <tr key={line.id}>
              <td>{line.description}</td>
              <td>{line.expense_account_label ?? "–"}</td>
              <td className="num num-end">{money(line.net_rappen)}</td>
              <td className="num num-end">{line.vat_rappen ? money(line.vat_rappen) : "–"}</td>
              <td className="num num-end">{money(line.amount_rappen)}</td>
            </tr>
          ))}
        </DataTable>
      </section>

      <section className="panel">
        <DataToolbar title={t("supplierInvoices.paymentsTitle")} />
        <DataTable
          columns={[t("supplierInvoices.payDate"), t("supplierInvoices.paySource"), { key: "amount", label: t("supplierInvoices.payAmount"), numeric: true },
            { key: "actions", label: t("supplierInvoices.colActions"), header: <span className="sr-only">{t("supplierInvoices.colActions")}</span> }]}
          emptyMessage={t("supplierInvoices.noPayments")}
        >
          {invoice.payments.map((payment) => (
            <tr key={payment.id}>
              <td className="num">{formatDate(payment.paid_on)}</td>
              <td>
                {payment.kind === "payment" ? t(`supplierInvoices.paySource_${payment.source}`) : t(`supplierInvoices.kind_${payment.kind}`)}
                {payment.is_reversal ? <Badge variant="neutral"> {t("supplierInvoices.reversal")}</Badge> : null}
                {payment.reversed ? <Badge variant="neutral"> {t("supplierInvoices.reversedBadge")}</Badge> : null}
              </td>
              <td className="num num-end">
                {money(payment.amount_rappen)}
                {payment.vat_rappen ? <span className="si-due">{t("supplierInvoices.reductionVat", { vat: money(payment.vat_rappen) })}</span> : null}
              </td>
              <td>
                {canWrite && payment.source === "manual" && !payment.reversed && !payment.is_reversal ? (
                  <button type="button" className="button-secondary button-ghost" onClick={() => void reversePayment(payment.id)}>{t("supplierInvoices.reverse")}</button>
                ) : null}
              </td>
            </tr>
          ))}
        </DataTable>
      </section>

      <section className="panel">
        <DataToolbar title={t("supplierInvoices.receiptTitle")} actions={canWrite && invoice.status !== "cancelled" ? (
          <button type="button" className="button-secondary" onClick={() => fileInput.current?.click()}>{t("supplierInvoices.receiptAdd")}</button>
        ) : undefined} />
        <input ref={fileInput} type="file" className="sr-only" accept="application/pdf,image/*" tabIndex={-1} aria-hidden="true"
               onChange={(e) => void upload(e.target.files?.[0] ?? null)} />
        {receipts.length === 0 ? <p className="muted">{t("supplierInvoices.noReceipt")}</p> : (
          <ul className="si-receipt-list">
            {receipts.map((receipt) => (
              <li key={receipt.id}>
                <a href={`${browserApiBaseUrl}/api/finance/receipts/${receipt.id}/content`} target="_blank" rel="noreferrer">{receipt.file_name}</a>
              </li>
            ))}
          </ul>
        )}
      </section>

      {paymentOpen ? (
        <PaymentModal invoice={invoice} accounts={accounts} money={money} onClose={() => setPaymentOpen(false)}
          onSubmit={async (body) => { await act("/payments", body, "supplierInvoices.paymentSaved"); setPaymentOpen(false); }} />
      ) : null}
      {dialog}
    </div>
  );
}

function PaymentModal({ invoice, accounts, money, onClose, onSubmit }: {
  invoice: SupplierInvoice;
  accounts: FinanceAccount[];
  money: (rp: number) => string;
  onClose: () => void;
  onSubmit: (body: { amount_rappen: number; paid_on: string; finance_account_id: string; note: string | null; discount_rappen: number | null }) => Promise<void>;
}) {
  const t = useTranslations("finances");
  // Mit gültiger Skonto-Bedingung schlägt hocX Zahlung = offen − Skonto vor (Skonto nur zur Restzahlung)
  const skonto = invoice.skonto_today_rappen;
  const [amount, setAmount] = useState(((invoice.open_rappen - skonto) / 100).toFixed(2));
  const [discount, setDiscount] = useState(skonto ? (skonto / 100).toFixed(2) : "");
  const [paidOn, setPaidOn] = useState(todayIso());
  const [account, setAccount] = useState(accounts[0]?.id ?? "");
  const [note, setNote] = useState("");
  const rappen = parseAmountToRappen(amount);
  const discountRappen = discount.trim() ? parseAmountToRappen(discount) : 0;
  const discountOk = discountRappen === 0 || (discountRappen !== null && rappen !== null && rappen + discountRappen === invoice.open_rappen);
  const valid = rappen !== null && rappen >= 1 && rappen <= invoice.open_rappen && !!account && !!paidOn && discountOk; // i18n-ok: Vergleich, kein Text
  return (
    <Modal open title={t("supplierInvoices.addPayment")} onClose={onClose}>
      <ModalSaveForm onSubmit={async (e) => {
        e.preventDefault();
        if (valid) await onSubmit({ amount_rappen: rappen as number, paid_on: paidOn, finance_account_id: account, note: note.trim() || null,
                                    discount_rappen: discountRappen || null });
      }}>
        <p className="muted">{t("supplierInvoices.paymentHint", { open: money(invoice.open_rappen) })}</p>
        <label className="field-stack">
          <span className="field-label">{t("supplierInvoices.payAmount")}</span>
          <input value={amount} inputMode="decimal" className="num" onChange={(e) => setAmount(e.target.value)} />
        </label>
        <label className="field-stack">
          <span className="field-label">{t("supplierInvoices.payDiscount")}</span>
          <input value={discount} inputMode="decimal" className="num" onChange={(e) => setDiscount(e.target.value)}
                 aria-invalid={!discountOk} aria-describedby="si-discount-help" />
          <span className="field-help" id="si-discount-help">
            {discountOk ? t("supplierInvoices.payDiscountHelp") : t("supplierInvoices.payDiscountMismatch", { open: money(invoice.open_rappen) })}
          </span>
        </label>
        <label className="field-stack">
          <span className="field-label">{t("supplierInvoices.payDate")}</span>
          <DateInput value={paidOn} onChange={setPaidOn} />
        </label>
        <label className="field-stack">
          <span className="field-label">{t("supplierInvoices.payAccount")}</span>
          <Select value={account} onChange={(e) => setAccount(e.target.value)}>
            {accounts.map((a) => <option key={a.id} value={a.id}>{a.name}</option>)}
          </Select>
        </label>
        <label className="field-stack">
          <span className="field-label">{t("supplierInvoices.noteLabel")}</span>
          <input value={note} maxLength={500} onChange={(e) => setNote(e.target.value)} />
        </label>
        <div className="modal-actions">
          <button type="button" className="button-secondary" onClick={onClose}>{t("supplierInvoices.cancel")}</button>
          <button type="submit" className="button-primary" disabled={!valid}>{t("supplierInvoices.savePayment")}</button>
        </div>
      </ModalSaveForm>
    </Modal>
  );
}

// --- Zur Zahlung übernehmen (Brief Nr. 61) --------------------------------------------------------

function PaymentTakeoverModal({ ids, accounts, money, bk, onClose, onDone }: {
  ids: string[];
  accounts: FinanceAccount[];
  money: (rp: number) => string;
  bk: (path: string) => string;
  onClose: () => void;
  onDone: (result: PaymentTakeoverResult) => void;
}) {
  const t = useTranslations("finances");
  const showToast = useToast();
  const [chosen, setChosen] = useState<Set<string>>(new Set(ids));
  const [checks, setChecks] = useState<PaymentTakeoverCheck[] | null>(null);
  const [mode, setMode] = useState<"new" | "existing">("new");
  const [drafts, setDrafts] = useState<{ id: string; title: string }[]>([]);
  const [orderId, setOrderId] = useState("");
  const [title, setTitle] = useState(t("supplierInvoices.defaultOrderTitle", { date: formatDate(todayIso()) }));
  const [debtorName, setDebtorName] = useState("");
  const [debtorIban, setDebtorIban] = useState("");
  const [account, setAccount] = useState("");
  const [execution, setExecution] = useState(todayIso());
  const [busy, setBusy] = useState(false);

  useEffect(() => {
    browserApiFetch<PaymentOrderListResponse>(bk("/api/finance/payment-orders"))
      .then((data) => setDrafts(data.orders.filter((o) => o.status === "draft").map((o) => ({ id: o.id, title: o.title }))))
      .catch(() => setDrafts([]));
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, []);

  useEffect(() => {
    browserApiFetch<PaymentTakeoverCheck[]>("/api/finance/supplier-invoices/payment-check", {
      method: "POST", body: JSON.stringify({ invoice_ids: ids, execution_date: execution || null }),
    }).then(setChecks).catch(() => setChecks([]));
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [execution]);

  const blocking = (check: PaymentTakeoverCheck) => check.issues.some((issue) => issue !== "due_before_execution");
  const selectedChecks = (checks ?? []).filter((check) => chosen.has(check.id));
  const sum = selectedChecks.reduce((total, check) => total + check.open_rappen - check.discount_rappen, 0);
  const headerOk = mode === "existing" ? !!orderId : !!(title.trim() && debtorName.trim() && debtorIban.trim());
  const canSubmit = !busy && selectedChecks.length > 0 && selectedChecks.every((check) => !blocking(check)) && headerOk;

  async function submit() {
    setBusy(true);
    try {
      const result = await browserApiFetch<PaymentTakeoverResult>(bk("/api/finance/supplier-invoices/payment-order"), {
        method: "POST",
        body: JSON.stringify(mode === "existing"
          ? { invoice_ids: selectedChecks.map((c) => c.id), order_id: orderId }
          : { invoice_ids: selectedChecks.map((c) => c.id), title: title.trim(), debtor_name: debtorName.trim(), debtor_iban: debtorIban.trim(),
              account_id: account || null, execution_date: execution || null }),
      });
      onDone(result);
    } catch (error) {
      showToast(supplierErrorMessage(error, t, "supplierInvoices.takeoverFailed"), "error");
    } finally {
      setBusy(false);
    }
  }

  return (
    <Modal open title={t("supplierInvoices.takeoverTitle")} onClose={onClose} size="wide">
      <div className="si-takeover">
        <h2 className="si-section-title">{t("supplierInvoices.takeoverWhat")}</h2>
        <ul className="si-takeover-list">
          {(checks ?? []).map((check) => (
            <li key={check.id} className="si-takeover-row">
              <label className="si-takeover-choice">
                <input type="checkbox" checked={chosen.has(check.id)} onChange={() => setChosen((cur) => {
                  const next = new Set(cur);
                  if (next.has(check.id)) next.delete(check.id); else next.add(check.id);
                  return next;
                })} />
                <span>{check.partner_name ?? "–"} · {check.number ?? ""}</span>
              </label>
              <span className="num">{check.due_date ? formatDate(check.due_date) : "–"}</span>
              <span className="num num-end">
                {money(check.open_rappen - check.discount_rappen)}
                {check.discount_rappen ? <span className="si-due">{t("supplierInvoices.takeoverDiscount", { amount: money(check.discount_rappen) })}</span> : null}
              </span>
              {check.issues.length ? (
                <span className="si-takeover-issues">
                  {check.issues.map((issue) => (
                    <Badge key={issue} variant={issue === "due_before_execution" ? "info" : "warning"}>{t(`supplierInvoices.issue.${issue}`)}</Badge>
                  ))}
                </span>
              ) : null}
            </li>
          ))}
        </ul>

        <h2 className="si-section-title">{t("supplierInvoices.takeoverHow")}</h2>
        <SegmentedControl<"new" | "existing">
          value={mode}
          onChange={setMode}
          options={[{ value: "new", label: t("supplierInvoices.orderNew") }, ...(drafts.length ? [{ value: "existing" as const, label: t("supplierInvoices.orderExisting") }] : [])]}
          aria-label={t("supplierInvoices.takeoverHow")}
        />
        {mode === "existing" ? (
          <label className="field-stack">
            <span className="field-label">{t("supplierInvoices.orderExistingLabel")}</span>
            <Select value={orderId} onChange={(e) => setOrderId(e.target.value)}>
              <option value="">{t("supplierInvoices.choose")}</option>
              {drafts.map((d) => <option key={d.id} value={d.id}>{d.title}</option>)}
            </Select>
          </label>
        ) : (
          <div className="si-form-grid">
            <label className="field-stack si-span-2">
              <span className="field-label">{t("paymentOrders.orderTitleLabel")}</span>
              <input value={title} maxLength={140} onChange={(e) => setTitle(e.target.value)} />
            </label>
            <label className="field-stack">
              <span className="field-label">{t("paymentOrders.debtorNameLabel")}</span>
              <input value={debtorName} maxLength={70} onChange={(e) => setDebtorName(e.target.value)} />
            </label>
            <label className="field-stack">
              <span className="field-label">{t("paymentOrders.debtorIbanLabel")}</span>
              <input value={debtorIban} maxLength={34} autoComplete="off" onChange={(e) => setDebtorIban(e.target.value)} />
            </label>
            <label className="field-stack">
              <span className="field-label">{t("paymentOrders.accountLabel")}</span>
              <Select value={account} onChange={(e) => setAccount(e.target.value)}>
                <option value="">{t("paymentOrders.accountNone")}</option>
                {accounts.map((a) => <option key={a.id} value={a.id}>{a.name}</option>)}
              </Select>
            </label>
            <label className="field-stack">
              <span className="field-label">{t("paymentOrders.executionDateLabel")}</span>
              <DateInput value={execution} onChange={setExecution} />
            </label>
          </div>
        )}

        <h2 className="si-section-title">{t("supplierInvoices.takeoverCheck")}</h2>
        <p className="num">{t("supplierInvoices.takeoverSum", { count: selectedChecks.length, sum: money(sum) })}</p>
        <StatusBanner tone="info" message={t("supplierInvoices.takeoverHint")} />
      </div>
      <div className="modal-actions">
        <button type="button" className="button-secondary" onClick={onClose}>{t("supplierInvoices.cancel")}</button>
        <button type="button" className="button-primary" disabled={!canSubmit} onClick={() => void submit()}>{t("supplierInvoices.takeoverSubmit")}</button>
      </div>
    </Modal>
  );
}
