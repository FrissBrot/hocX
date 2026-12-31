"use client";

import "@/app/styles/bank.css";

import Link from "next/link";
import { useRef, useState } from "react";
import { useLocale, useTranslations } from "next-intl";
import type { Route } from "next";
import Link from "next/link";
import { useSearchParams } from "next/navigation";

import { BankCsvImport } from "@/components/finances/bank-csv-import";
import { KasseHeader } from "@/components/finances/kasse-header";
import { DataTable, DataToolbar } from "@/components/ui/data-table";
import { Modal } from "@/components/ui/modal";
import { StatusBanner } from "@/components/ui/status-banner";
import { Switch } from "@/components/ui/switch";
import { SearchableSelect } from "@/components/ui/searchable-select";
import { Badge } from "@/components/ui/badge";
import { LONG_RUNNING_TIMEOUT_MS, browserApiFetch } from "@/lib/api/client";
import { resolveActiveBook, withBook } from "@/lib/finances/book";
import { useToast } from "@/contexts/toast-context";
import { useConfirm } from "@/contexts/confirm-context";
import { parseFeeRappen, parseThresholdRappen } from "@/lib/finances/reminder-fees";
import { formatDate, formatMoney } from "@/lib/utils/format";
import type {
  BankImport,
  BankImportDetail,
  BankInvoiceCandidate,
  BankLine,
  BankMoneyAccount,
  BankSettings,
  FinanceBook,
  LedgerCategory,
  PaymentOrderListItem,
  PaymentOrderListResponse,
} from "@/types/api";

type Props = {
  books: FinanceBook[];
  initialAccounts: BankMoneyAccount[];
  initialImports: BankImport[];
  initialSettings: BankSettings;
  categories: LedgerCategory[];
  currency: string;
  canWrite: boolean;
  hasInvoicing: boolean;
};

const BUCKETS = ["clear", "review", "unassigned"] as const;
type Bucket = (typeof BUCKETS)[number];

/**
 * Kasse › Bankabgleich (F6, 1.18): Kontoauszug (camt) importieren, Zahlungen abgleichen (drei
 * Spalten «Eindeutig · Zu prüfen · Ohne Zuordnung»), bestätigen/ignorieren/rückgängig und die zwei
 * Schalter je Buch (Vollautomatik, Erinnerungen). Alle Abrufe laufen im aktiven Buch (`bk`).
 */
export function BankView({ books, initialAccounts, initialImports, initialSettings, categories, currency, canWrite, hasInvoicing }: Props) {
  const t = useTranslations("finances");
  const locale = useLocale();
  const showToast = useToast();
  const confirm = useConfirm();
  const bookQ = useSearchParams()?.get("book") ?? null;
  const bk = (path: string) => withBook(path, bookQ);
  const money = (rp: number | null | undefined) => (rp == null ? "–" : formatMoney(rp / 100, currency, locale, { currencyFirst: true }));

  const [accounts, setAccounts] = useState(initialAccounts);
  const [imports, setImports] = useState(initialImports);
  const [settings, setSettings] = useState(initialSettings);
  const [accountId, setAccountId] = useState<string | null>(initialAccounts[0]?.id ?? null);
  const [detail, setDetail] = useState<BankImportDetail | null>(null);
  const [busy, setBusy] = useState(false);
  const [settingsOpen, setSettingsOpen] = useState(false);
  const [assigning, setAssigning] = useState<BankLine | null>(null);
  // 1.19 Ü1: Überzahlte Zeile - Wahl Guthaben / Rückzahlung / Einnahme vor dem Bestätigen
  const [overpaid, setOverpaid] = useState<BankLine | null>(null);
  const [booking, setBooking] = useState<BankLine | null>(null);
  const fileRef = useRef<HTMLInputElement>(null);
  // CSV-/Excel-Kontoauszug mit Spaltenzuordnung (1.19 C4)
  const [csvOpen, setCsvOpen] = useState(false);

  function bankError(error: unknown, fallbackKey: string): string {
    const detailObj = (error ?? {}) as { detail?: unknown };
    const code = detailObj.detail && typeof detailObj.detail === "object" && "code" in detailObj.detail
      ? String((detailObj.detail as { code: unknown }).code) : "";
    const known = new Set([
      "camt_too_large", "camt_unsupported_version", "camt_forbidden_xml", "camt_invalid", "camt_empty",
      "camt_too_many_entries", "camt_busy", "duplicate_import", "duplicate_line", "year_closed",
      "cross_book_no_account", "no_invoicing", "category_required", "invoice_not_open", "invoice_settled",
      // 1.19 (2230): MWST-Periode abgerechnet (Skonto erst nach «MWST abgerechnet bis»)
      "vat_period_settled", "supplier_vat_period_settled",
      // 1.19 C2: automatischer Innentransfer beim buchübergreifenden Zahlungseingang
      "cross_book_fiscal_year_closed", "cross_book_cross_currency", "cross_book_book_archived", "cross_book_already_reversed", "cross_book_same_book",
    ]);
    return known.has(code) ? t(`bank.errors.${code}`) : t(fallbackKey);
  }

  async function refreshAccounts() {
    const data = await browserApiFetch<{ accounts: BankMoneyAccount[] }>(bk("/api/finance/bank/accounts"));
    if (data) setAccounts(data.accounts);
  }

  async function refreshImports() {
    const data = await browserApiFetch<{ imports: BankImport[] }>(bk("/api/finance/bank/imports"));
    if (data) setImports(data.imports);
  }

  async function openImport(id: string) {
    try {
      const data = await browserApiFetch<BankImportDetail>(`/api/finance/bank/imports/${id}`);
      if (data) setDetail(data);
    } catch (error) {
      showToast(bankError(error, "bank.loadFailed"), "error");
    }
  }

  async function runImport() {
    const file = fileRef.current?.files?.[0];
    if (!accountId || !file) {
      showToast(t("bank.chooseAccountAndFile"), "error");
      return;
    }
    setBusy(true);
    try {
      const form = new FormData();
      form.append("account_id", accountId);
      form.append("file", file);
      const data = await browserApiFetch<BankImportDetail>(bk("/api/finance/bank/imports"), {
        method: "POST", body: form, timeoutMs: LONG_RUNNING_TIMEOUT_MS,
      });
      if (fileRef.current) fileRef.current.value = "";
      setDetail(data);
      await Promise.all([refreshImports(), refreshAccounts()]);
      const auto = data.import.auto_booked_count;
      showToast(auto > 0 ? t("bank.importedAuto", { lines: data.import.line_count, auto }) : t("bank.imported", { lines: data.import.line_count }), "success");
    } catch (error) {
      showToast(bankError(error, "bank.importFailed"), "error");
    } finally {
      setBusy(false);
    }
  }

  async function act(run: () => Promise<unknown>, successKey: string) {
    setBusy(true);
    try {
      await run();
      if (detail) await openImport(detail.import.id);
      await refreshAccounts();
      showToast(t(successKey), "success");
    } catch (error) {
      showToast(bankError(error, "bank.actionFailed"), "error");
    } finally {
      setBusy(false);
    }
  }

  function confirmLines(ids: string[], overpayment?: { choice: OverpaymentChoice; orderId: string | null }) {
    const body = overpayment ? { ids, overpayment: overpayment.choice, refund_order_id: overpayment.orderId } : { ids };
    return act(() => browserApiFetch("/api/finance/bank/lines/confirm", { method: "POST", body: JSON.stringify(body) }), "bank.confirmed");
  }
  function confirmClear(importId: string) {
    return act(() => browserApiFetch(`/api/finance/bank/imports/${importId}/confirm-clear`, { method: "POST" }), "bank.confirmed");
  }
  function ignoreLine(line: BankLine) {
    return act(() => browserApiFetch(`/api/finance/bank/lines/${line.id}/ignore`, { method: "POST" }), "bank.ignored");
  }
  async function undoLine(line: BankLine) {
    // Buchübergreifend (Design 1.19 Nr. 90 «Rückgängig machen»): Zahlung im Buch der Rechnung und Innentransfer
    // werden zusammen storniert - der Dialog nennt beide Buchungen.
    const crossBook = line.suggestion?.cross_book && line.suggestion.invoice_book_name ? line.suggestion.invoice_book_name : null;
    const options = crossBook
      ? {
          title: t("bank.undoTitle"),
          message: t("bank.undoCrossBookBody", {
            invoice: line.suggestion?.invoice_number ?? "", invoiceBook: crossBook,
            book: resolveActiveBook(books, bookQ)?.name ?? "", amount: money(Math.abs(line.amount_rappen)),
          }),
          confirmLabel: t("bank.undoBoth"),
          tone: "danger" as const,
        }
      : { title: t("bank.undoTitle"), message: t("bank.undoBody"), confirmLabel: t("bank.undo"), tone: "danger" as const };
    if (!(await confirm(options))) return;
    return act(() => browserApiFetch(`/api/finance/bank/lines/${line.id}/undo`, { method: "POST" }), "bank.undone");
  }
  function bookSimple(line: BankLine, categoryId: string) {
    return act(() => browserApiFetch(`/api/finance/bank/lines/${line.id}/book`, { method: "POST", body: JSON.stringify({ category_id: categoryId }) }), "bank.booked");
  }
  function assignInvoice(line: BankLine, invoiceId: string) {
    return act(() => browserApiFetch(`/api/finance/bank/lines/${line.id}/assign-invoice`, { method: "POST", body: JSON.stringify({ invoice_id: invoiceId }) }), "bank.confirmed");
  }

  async function saveSettings(next: BankSettings) {
    try {
      const data = await browserApiFetch<BankSettings>(bk("/api/finance/bank/settings"), { method: "PUT", body: JSON.stringify(next), stepUpDescription: t("bank.settingsStepUp") });
      if (data) setSettings(data);
      showToast(t("bank.settingsSaved"), "success");
    } catch (error) {
      showToast(bankError(error, "bank.settingsFailed"), "error");
    }
  }

  const accountOpenLines = accounts.find((a) => a.id === accountId)?.open_lines ?? 0;
  const lead = t("bank.lead");

  return (
    <div className="finance-bank">
      <KasseHeader
        active="/finances/bank"
        showAccountsTab
        openCount={null}
        lead={lead}
        books={books}
        actions={canWrite ? (
          <button type="button" className="button-secondary button-ghost" onClick={() => setSettingsOpen(true)} data-help-id="finances.bank.settings" data-search-opener="bank-settings-dialog">
            {t("bank.settings")}
          </button>
        ) : undefined}
      />

      {canWrite ? (
        <section className="panel bank-upload" aria-label={t("bank.uploadAria")}>
          <h2 className="section-title">{t("bank.uploadTitle")}</h2>
          <p className="muted">{t("bank.uploadHint")}</p>
          <div className="bank-upload-row">
            <label className="field-stack">
              <span className="field-label">{t("bank.account")}</span>
              <SearchableSelect
                options={accounts}
                getId={(a) => a.id}
                getLabel={(a) => (a.open_lines > 0 ? t("bank.accountWithOpen", { name: a.name, count: a.open_lines }) : a.name)}
                value={accountId}
                onChange={(a) => setAccountId(a?.id ?? null)}
                placeholder={t("bank.accountPlaceholder")}
              />
            </label>
            <label className="field-stack bank-file">
              <span className="field-label">{t("bank.file")}</span>
              <input ref={fileRef} type="file" accept=".xml,application/xml,text/xml" aria-label={t("bank.file")} />
            </label>
            <button type="button" className="button-primary" onClick={runImport} disabled={busy || !accountId} data-help-id="finances.bank.import">
              {t("bank.import")}
            </button>
            <button type="button" className="button-secondary" onClick={() => setCsvOpen(true)} disabled={busy || !accountId} data-help-id="finances.bank.csv_import">
              {t("bank.csv.open")}
            </button>
          </div>
          {accountId ? <p className="muted bank-open-note">{t("bank.openLines", { count: accountOpenLines })}</p> : null}
          <BankCsvImport
            open={csvOpen}
            accountId={accountId}
            currency={currency}
            onClose={() => setCsvOpen(false)}
            onImported={(data) => {
              setCsvOpen(false);
              setDetail(data);
              void Promise.all([refreshImports(), refreshAccounts()]);
            }}
          />
        </section>
      ) : null}

      <section className="panel">
        <DataToolbar title={t("bank.importsTitle")} />
        <DataTable
          columns={[
            t("bank.colImported"),
            t("bank.colAccount"),
            t("bank.colFormat"),
            { key: "lines", label: t("bank.colLines"), numeric: true },
            { key: "status", label: t("bank.colBuckets") },
          ]}
          emptyMessage={t("bank.importsEmpty")}
        >
          {imports.map((imp) => (
            <tr key={imp.id} className={detail?.import.id === imp.id ? "is-selected" : undefined}>
              <td>
                <button type="button" className="table-row-link" onClick={() => openImport(imp.id)}>
                  {formatDate(imp.imported_at)}
                </button>
              </td>
              <td>{imp.account_name ?? "–"}</td>
              <td>{imp.format}</td>
              <td className="num num-end">{imp.line_count}</td>
              <td>
                <span className="bank-bucket-counts">
                  <Badge variant="success">{t("bank.badgeClear", { count: imp.buckets.clear })}</Badge>
                  <Badge variant="warning">{t("bank.badgeReview", { count: imp.buckets.review })}</Badge>
                  <Badge variant="neutral">{t("bank.badgeUnassigned", { count: imp.buckets.unassigned })}</Badge>
                  {imp.auto_booked_count > 0 ? <Badge variant="info">{t("bank.badgeAuto", { count: imp.auto_booked_count })}</Badge> : null}
                </span>
              </td>
            </tr>
          ))}
        </DataTable>
      </section>

      {detail ? (
        <ReconcileView
          detail={detail}
          money={money}
          t={t}
          canWrite={canWrite}
          hasInvoicing={hasInvoicing}
          busy={busy}
          onConfirm={(line) => (line.suggestion?.reason === "reference_overpaid" ? setOverpaid(line) : void confirmLines([line.id]))}
          onConfirmClear={() => confirmClear(detail.import.id)}
          onIgnore={ignoreLine}
          onUndo={undoLine}
          onAssign={(line) => setAssigning(line)}
          onBook={(line) => setBooking(line)}
        />
      ) : null}

      {settingsOpen ? (
        <BankSettingsModal open={settingsOpen} settings={settings} canWrite={canWrite} t={t} onClose={() => setSettingsOpen(false)} onSave={saveSettings} />
      ) : null}

      {overpaid ? (
        <OverpaymentModal line={overpaid} bk={bk} money={money} t={t} onClose={() => setOverpaid(null)}
          onConfirm={(choice, orderId) => { const line = overpaid; setOverpaid(null); void confirmLines([line.id], { choice, orderId }); }} />
      ) : null}

      {assigning ? (
        <InvoicePickerModal line={assigning} bk={bk} money={money} t={t} onClose={() => setAssigning(null)} onPick={(invoiceId) => { const line = assigning; setAssigning(null); void assignInvoice(line, invoiceId); }} />
      ) : null}

      {booking ? (
        <CategoryPickerModal line={booking} categories={categories} t={t} onClose={() => setBooking(null)} onPick={(categoryId) => { const line = booking; setBooking(null); void bookSimple(line, categoryId); }} />
      ) : null}
    </div>
  );
}

type TFunc = (key: string, values?: Record<string, string | number>) => string;

function reasonText(t: TFunc, line: BankLine): string {
  const s = line.suggestion;
  if (!s) return t("bank.reason.none");
  const base = t(`bank.reason.${s.reason}`);
  return s.cross_book ? `${base} · ${t("bank.crossBook")}` : base;
}

function ReconcileView({
  detail, money, t, canWrite, hasInvoicing, busy, onConfirm, onConfirmClear, onIgnore, onUndo, onAssign, onBook,
}: {
  detail: BankImportDetail;
  money: (rp: number | null | undefined) => string;
  t: TFunc;
  canWrite: boolean;
  hasInvoicing: boolean;
  busy: boolean;
  onConfirm: (line: BankLine) => void;
  onConfirmClear: () => void;
  onIgnore: (line: BankLine) => void;
  onUndo: (line: BankLine) => void;
  onAssign: (line: BankLine) => void;
  onBook: (line: BankLine) => void;
}) {
  const open = detail.lines.filter((l) => l.status === "suggested" || l.status === "new" || l.status === "matched");
  const byBucket = (bucket: Bucket) => open.filter((l) => l.bucket === bucket);
  const booked = detail.lines.filter((l) => l.status === "booked");
  const ignored = detail.lines.filter((l) => l.status === "ignored");
  const clearCount = byBucket("clear").length;

  return (
    <section className="panel bank-reconcile" aria-label={t("bank.reconcileAria")}>
      <DataToolbar
        title={t("bank.reconcileTitle")}
        actions={canWrite && clearCount > 0 ? (
          <button type="button" className="button-primary" onClick={onConfirmClear} disabled={busy} data-help-id="finances.bank.confirmClear">
            {t("bank.confirmClearAll", { count: clearCount })}
          </button>
        ) : undefined}
      />
      {detail.import.period_from && detail.import.period_to ? (
        <p className="muted bank-statement-head">
          {t("bank.statementHeader", {
            account: detail.import.account_name ?? "–",
            from: detail.import.period_from ? formatDate(detail.import.period_from) : "–",
            to: detail.import.period_to ? formatDate(detail.import.period_to) : "–",
            lines: detail.import.line_count,
            format: detail.import.format,
          })}
        </p>
      ) : null}
      <div className="bank-columns">
        {BUCKETS.map((bucket) => (
          <div key={bucket} className="bank-column">
            <h3 className="bank-column-title">{t(`bank.bucket.${bucket}`)} <span className="muted">({byBucket(bucket).length})</span></h3>
            {byBucket(bucket).map((line) => (
              <article key={line.id} className="bank-line-card">
                <div className="bank-line-head">
                  <span className={line.amount_rappen < 0 ? "num num-neg" : "num"}>{money(line.amount_rappen)}</span>
                  <span className="muted">{line.value_date ?? line.booking_date ?? ""}</span>
                </div>
                <div className="bank-line-party">{line.counterparty_name ?? t("bank.unknownParty")}</div>
                {line.remittance ? <div className="muted bank-line-remittance">{line.remittance}</div> : null}
                {line.reference ? <div className="muted bank-line-ref">{t("bank.refLabel")}: {line.reference}</div> : null}
                {line.suggestion && (line.suggestion.confidence === "exact" || line.suggestion.confidence === "probable" || line.suggestion.confidence === "unclear") ? (
                  <div className="bank-line-confidence">
                    <Badge variant={line.suggestion.confidence === "exact" ? "success" : line.suggestion.confidence === "probable" ? "warning" : "neutral"}>
                      {t(`bank.confidence.${line.suggestion.confidence}`)}
                    </Badge>
                  </div>
                ) : null}
                <div className="bank-line-suggestion">
                  {reasonText(t, line)}
                  {line.suggestion?.invoice_number ? <strong> · {line.suggestion.invoice_number}</strong> : null}
                  {line.suggestion?.supplier_invoice_number ? <strong> · {line.suggestion.supplier_invoice_number}</strong> : null}
                  {line.suggestion?.category_name ? <strong> · {line.suggestion.category_name}</strong> : null}
                </div>
                {canWrite ? (
                  <div className="bank-line-actions">
                    {line.suggestion && line.suggestion.type !== "" && (line.suggestion.type !== "simple_booking" || line.suggestion.category_id) ? (
                      <button type="button" className="button-primary" onClick={() => onConfirm(line)} disabled={busy}>{t("bank.confirm")}</button>
                    ) : null}
                    {hasInvoicing ? <button type="button" className="button-secondary" onClick={() => onAssign(line)} disabled={busy}>{t("bank.otherInvoice")}</button> : null}
                    <button type="button" className="button-secondary" onClick={() => onBook(line)} disabled={busy}>{t("bank.asBooking")}</button>
                    <button type="button" className="button-secondary button-ghost" onClick={() => onIgnore(line)} disabled={busy}>{t("bank.ignore")}</button>
                  </div>
                ) : null}
              </article>
            ))}
            {byBucket(bucket).length === 0 ? <p className="muted bank-column-empty">{t("bank.columnEmpty")}</p> : null}
          </div>
        ))}
      </div>

      {booked.length > 0 ? (
        <details className="bank-done">
          <summary>{t("bank.bookedCount", { count: booked.length })}</summary>
          <ul className="bank-done-list">
            {booked.map((line) => (
              <li key={line.id}>
                <span className="num">{money(line.amount_rappen)}</span> · {line.counterparty_name ?? t("bank.unknownParty")}
                {line.auto ? <Badge variant="info">{t("bank.autoBadge")}</Badge> : null}
                {line.suggestion?.cross_book && line.suggestion.invoice_book_id ? (
                  <span className="muted bank-done-transfer">
                    {t("bank.crossBookBooked")}{" "}
                    <Link href={withBook("/finances", line.suggestion.invoice_book_id) as Route}>{line.suggestion.invoice_book_name}</Link>
                  </span>
                ) : null}
                {canWrite ? <button type="button" className="button-secondary button-ghost" onClick={() => onUndo(line)} disabled={busy}>{t("bank.undo")}</button> : null}
              </li>
            ))}
          </ul>
        </details>
      ) : null}
      {ignored.length > 0 ? <p className="muted">{t("bank.ignoredCount", { count: ignored.length })}</p> : null}
    </section>
  );
}

/** Bezeichnung einer Stufe wie der Server (invoice_reminder_service.stage_kind). */
export function stageKind(level: number, stageCount: number): "reminder" | "dunning_first" | "dunning_last" {
  if (level <= 1) return "reminder";
  if (stageCount === 2) return "dunning_last";
  return level === 2 ? "dunning_first" : "dunning_last";
}

function BankSettingsModal({ open, settings, canWrite, t, onClose, onSave }: {
  open: boolean; settings: BankSettings; canWrite: boolean; t: TFunc; onClose: () => void; onSave: (next: BankSettings) => void;
}) {
  const [draft, setDraft] = useState<BankSettings>(settings);
  // 1.19 M-a (Entscheid M1): 1 bis 3 Stufen je Buch; die Tage gelten ab Fälligkeit, jede Stufe wartet zudem die Frist ab
  const [stages, setStages] = useState(Math.min(3, Math.max(1, draft.reminder_after_days.length)));
  const defaults = [10, 30, 60];
  // Frist als Text erfassen und erst beim Verlassen/Speichern begrenzen (sonst wird «15» beim Tippen zu 5)
  const [deadlineText, setDeadlineText] = useState(String(draft.reminder_deadline_days ?? 10));
  const clampDeadline = (value: string) => Math.max(5, Math.min(60, Number(value) || 10));
  // 1.19 M2 (Entscheid M2 B): optionale Gebühr je Stufe in CHF, leer/0 = keine Gebühr (Standard)
  const [feeTexts, setFeeTexts] = useState<string[]>(
    [0, 1, 2].map((i) => { const rp = draft.reminder_fees_rappen?.[i] ?? 0; return rp ? (rp / 100).toFixed(2) : ""; })
  );
  // 1.19 Ü4: Schwelle für kleine Überzahlungen (CHF, leer/0 = aus)
  const [thresholdText, setThresholdText] = useState(
    draft.overpayment_threshold_rappen ? (draft.overpayment_threshold_rappen / 100).toFixed(2) : ""
  );
  const feeInvalid = (i: number) => parseFeeRappen(feeTexts[i] ?? "") === null;
  const thresholdInvalid = parseThresholdRappen(thresholdText) === null;
  // Ungültiges nicht still zu 0 machen: Speichern bleibt gesperrt, bis alle Felder stimmen
  const settingsInvalid = Array.from({ length: stages }, (_, i) => feeInvalid(i)).some(Boolean) || thresholdInvalid;
  function setDay(index: number, value: number) {
    const days = [...draft.reminder_after_days];
    days[index] = value;
    setDraft({ ...draft, reminder_after_days: days });
  }
  function submit() {
    const days = Array.from({ length: stages }, (_, i) => draft.reminder_after_days[i] ?? defaults[i]).sort((a, b) => a - b);
    const fees = Array.from({ length: stages }, (_, i) => parseFeeRappen(feeTexts[i] ?? "") ?? 0);
    onSave({ ...draft, reminder_after_days: days, reminder_deadline_days: clampDeadline(deadlineText), reminder_fees_rappen: fees,
      overpayment_threshold_rappen: parseThresholdRappen(thresholdText) ?? 0 });
    onClose();
  }
  return (
    <Modal open={open} title={t("bank.settingsTitle")} onClose={onClose}
      footer={canWrite ? <button type="button" className="button-primary" onClick={submit} disabled={settingsInvalid}>{t("bank.save")}</button> : undefined}>
      <div className="bank-settings">
        <Switch
          checked={draft.bank_match_mode === "auto"}
          onChange={(checked) => setDraft({ ...draft, bank_match_mode: checked ? "auto" : "suggest" })}
          disabled={!canWrite}
          searchAnchor="bank-auto-match"
          label={t("bank.autoMatchLabel")}
          help={t("bank.autoMatchHelp")}
        />
        <Switch
          checked={draft.reminder_mode === "auto"}
          onChange={(checked) => setDraft({ ...draft, reminder_mode: checked ? "auto" : "suggest" })}
          disabled={!canWrite}
          searchAnchor="bank-reminders"
          label={t("bank.autoReminderLabel")}
          help={t("bank.autoReminderHelp")}
        />
        <div className="bank-reminder-days">
          <label className="field-stack">
            <span className="field-label">{t("bank.stageCount")}</span>
            <SearchableSelect<number, number>
              options={[1, 2, 3]}
              getId={(n) => n}
              getLabel={(n) => t("bank.stageCountOption", { count: n })}
              value={stages}
              onChange={(n) => n && setStages(n)}
              disabled={!canWrite}
            />
          </label>
          {Array.from({ length: stages }, (_, i) => (
            <label key={i} className="field-stack">
              <span className="field-label">{t("bank.stageDays", { kind: t(`bank.stageKind.${stageKind(i + 1, stages)}`) })}</span>
              <input type="number" min={1} max={365} value={draft.reminder_after_days[i] ?? defaults[i]} disabled={!canWrite}
                onChange={(e) => setDay(i, Math.max(1, Math.min(365, Number(e.target.value) || 1)))} />
            </label>
          ))}
          {Array.from({ length: stages }, (_, i) => (
            <label key={`fee-${i}`} className="field-stack">
              <span className="field-label">{t("bank.stageFee", { kind: t(`bank.stageKind.${stageKind(i + 1, stages)}`) })}</span>
              <input inputMode="decimal" value={feeTexts[i] ?? ""} placeholder="0.00" disabled={!canWrite} aria-invalid={feeInvalid(i) || undefined}
                onChange={(e) => setFeeTexts(feeTexts.map((v, k) => (k === i ? e.target.value : v)))}
                onBlur={() => setFeeTexts(feeTexts.map((v, k) => (k === i ? (parseFeeRappen(v) ? ((parseFeeRappen(v) ?? 0) / 100).toFixed(2) : parseFeeRappen(v) === 0 ? "" : v) : v)))} />
            </label>
          ))}
          <label className="field-stack">
            <span className="field-label">{t("bank.overpaymentThreshold")}</span>
            <input inputMode="decimal" value={thresholdText} placeholder="0.00" disabled={!canWrite} aria-invalid={thresholdInvalid || undefined}
              onChange={(e) => setThresholdText(e.target.value)}
              onBlur={() => setThresholdText(parseThresholdRappen(thresholdText) ? ((parseThresholdRappen(thresholdText) ?? 0) / 100).toFixed(2) : parseThresholdRappen(thresholdText) === 0 ? "" : thresholdText)} />
            <span className="field-help">{t("bank.overpaymentThresholdHelp")}</span>
          </label>
          <label className="field-stack">
            <span className="field-label">{t("bank.deadlineDays")}</span>
            <input type="number" min={5} max={60} value={deadlineText} disabled={!canWrite}
              onChange={(e) => setDeadlineText(e.target.value)}
              onBlur={() => setDeadlineText(String(clampDeadline(deadlineText)))} />
            <span className="field-help">{t("bank.deadlineHelp")}</span>
          </label>
        </div>
        <p className="muted">{t("bank.feesNote")}</p>
      </div>
    </Modal>
  );
}

type OverpaymentChoice = "credit" | "refund" | "keep";

/** Überzahlung bestätigen (1.19 Ü1): Rest als Guthaben (Vorschlag), Rückzahlung über einen Zahlungsauftrag oder Einnahme. */
function OverpaymentModal({ line, bk, money, t, onClose, onConfirm }: {
  line: BankLine; bk: (path: string) => string; money: (rp: number | null | undefined) => string; t: TFunc; onClose: () => void;
  onConfirm: (choice: OverpaymentChoice, orderId: string | null) => void;
}) {
  // Vorschlag des Servers (Schwelle des Buchs, Ü4), sonst Guthaben (Ü1)
  const [choice, setChoice] = useState<OverpaymentChoice>((line.suggestion?.overpayment_default as OverpaymentChoice | undefined) ?? "credit");
  const [orders, setOrders] = useState<PaymentOrderListItem[] | null>(null);
  const [orderId, setOrderId] = useState<string | null>(null);
  const rest = line.amount_rappen - (line.suggestion?.open_rappen ?? 0);
  function pick(next: OverpaymentChoice) {
    setChoice(next);
    if (next === "refund" && orders === null) {
      browserApiFetch<PaymentOrderListResponse>(bk("/api/finance/payment-orders"))
        .then((data) => setOrders((data?.orders ?? []).filter((o) => o.status === "draft")))
        .catch(() => setOrders([]));
    }
  }
  const noIban = !line.counterparty_iban;
  const subtitle = [line.counterparty_name, line.suggestion?.invoice_number].filter(Boolean).join(" · ");
  return (
    <Modal open title={t("bank.overpayment.title")} description={subtitle || undefined} onClose={onClose}
      footer={<div className="modal-actions">
        <button type="button" className="button-ghost" onClick={onClose}>{t("bank.overpayment.cancel")}</button>
        <button type="button" className="button-primary" disabled={choice === "refund" && (!orderId || noIban)}
          onClick={() => onConfirm(choice, choice === "refund" ? orderId : null)} data-testid="overpayment-confirm">{t("bank.confirm")}</button>
      </div>}>
      <div className="grid">
        <p>{t("bank.overpayment.lead", { rest: money(rest), open: money(line.suggestion?.open_rappen ?? 0) })}</p>
        <fieldset className="overpayment-choices">
          <legend className="field-label">{t("bank.overpayment.choice")}</legend>
          {(["credit", "refund", "keep"] as OverpaymentChoice[]).map((option) => (
            <label key={option} className={option === choice ? "overpayment-choice overpayment-choice-active" : "overpayment-choice"}>
              <input type="radio" name="overpayment-choice" value={option} checked={option === choice} onChange={() => pick(option)} />
              <span>
                <strong>{t(`bank.overpayment.${option}`)}</strong>
                <span className="field-help">{t(`bank.overpayment.${option}Help`)}</span>
              </span>
            </label>
          ))}
        </fieldset>
        {choice === "refund" ? (
          noIban ? (
            <StatusBanner tone="warning" title={t("bank.overpayment.noIbanTitle")} message={t("bank.overpayment.noIbanBody")} testId="overpayment-no-iban" />
          ) : (
            <label className="field-stack">
              <span className="field-label">{t("bank.overpayment.order")}</span>
              <SearchableSelect<PaymentOrderListItem, string>
                options={orders ?? []}
                getId={(o) => o.id}
                getLabel={(o) => o.title}
                value={orderId}
                onChange={(o) => setOrderId(o?.id ?? null)}
                placeholder={t("bank.overpayment.orderPlaceholder")}
              />
              {orders !== null && orders.length === 0 ? (
                <span className="field-help">
                  {t("bank.overpayment.noOrderShort")}{" "}
                  <Link href="/finances/payment-orders" className="finance-link-button">{t("bank.overpayment.createOrder")}</Link>
                </span>
              ) : null}
            </label>
          )
        ) : null}
      </div>
    </Modal>
  );
}

function InvoicePickerModal({ line, bk, money, t, onClose, onPick }: {
  line: BankLine; bk: (path: string) => string; money: (rp: number | null | undefined) => string; t: TFunc; onClose: () => void; onPick: (invoiceId: string) => void;
}) {
  const [query, setQuery] = useState("");
  const [candidates, setCandidates] = useState<BankInvoiceCandidate[]>([]);
  async function search(q: string) {
    setQuery(q);
    const data = await browserApiFetch<{ candidates: BankInvoiceCandidate[] }>(bk(`/api/finance/bank/invoice-candidates?q=${encodeURIComponent(q)}`));
    if (data) setCandidates(data.candidates);
  }
  return (
    <Modal open title={t("bank.pickInvoiceTitle")} onClose={onClose}>
      <p className="muted">{t("bank.pickInvoiceHint", { amount: money(line.amount_rappen) })}</p>
      <input type="search" value={query} onChange={(e) => void search(e.target.value)} placeholder={t("bank.pickInvoiceSearch")} aria-label={t("bank.pickInvoiceSearch")} className="bank-invoice-search" />
      <ul className="bank-candidate-list">
        {candidates.map((c) => (
          <li key={c.id}>
            <button type="button" className="table-row-link" onClick={() => onPick(c.id)}>
              {c.number ?? t("bank.draftLabel")} · {c.recipient_name} · <span className="num">{money(c.open_rappen)}</span>
            </button>
          </li>
        ))}
        {candidates.length === 0 ? <li className="muted">{t("bank.noCandidates")}</li> : null}
      </ul>
    </Modal>
  );
}

function CategoryPickerModal({ line, categories, t, onClose, onPick }: {
  line: BankLine; categories: LedgerCategory[]; t: TFunc; onClose: () => void; onPick: (categoryId: string) => void;
}) {
  const [categoryId, setCategoryId] = useState<string | null>(line.suggestion?.category_id ?? null);
  const usable = categories.filter((c) => !c.is_archived);
  const label = (c: LedgerCategory) => c.name ?? (c.template_key ? t(`categories.templates.${c.template_key}`) : (c.number ?? "–"));
  return (
    <Modal open title={t("bank.bookTitle")} onClose={onClose}
      footer={<button type="button" className="button-primary" disabled={!categoryId} onClick={() => categoryId && onPick(categoryId)}>{t("bank.book")}</button>}>
      <label className="field-stack">
        <span className="field-label">{t("bank.category")}</span>
        <SearchableSelect options={usable} getId={(c) => c.id} getLabel={label} value={categoryId} onChange={(c) => setCategoryId(c?.id ?? null)} placeholder={t("bank.categoryPlaceholder")} />
      </label>
    </Modal>
  );
}
