"use client";

import { useCallback, useEffect, useRef, useState, type ReactElement } from "react";
import { useLocale, useTranslations } from "next-intl";
import Link from "next/link";
import type { Route } from "next";
import { useSearchParams } from "next/navigation";

import { EventPicker } from "@/components/finances/booking-event-select";
import { JournalEntryModal } from "@/components/finances/journal-entry-modal";
import { KasseHeader } from "@/components/finances/kasse-header";
import { TransferModal, type TransferInitial } from "@/components/finances/transfer-modal";
import { ReceiptCountButton } from "@/components/finances/receipts-lazy";
import { ActionIcon } from "@/components/ui/action-icons";
import { ActionMenu } from "@/components/ui/action-menu";
import { Badge, type BadgeVariant } from "@/components/ui/badge";
import { DataTable } from "@/components/ui/data-table";
import { FilterTabs } from "@/components/ui/filter-tabs";
import { useReasonDialog } from "@/components/ui/reason-dialog";
import { SearchableSelect } from "@/components/ui/searchable-select";
import { useToast } from "@/contexts/toast-context";
import { ApiError, browserApiFetch } from "@/lib/api/client";
import { resolveActiveBook, withBook } from "@/lib/finances/book";
import { formatDate, formatMoney } from "@/lib/utils/format";
import type { FinanceBook, FiscalYear, JournalEntry, JournalList, JournalSource, JournalTemplate, LedgerAccountNode } from "@/types/api";
import { swissDateToday } from "@/lib/utils/participant-membership";

type Props = {
  books: FinanceBook[];
  initialYears: FiscalYear[];
  initialAccounts: LedgerAccountNode[];
  initialJournal: JournalList | null;
  initialAccountFilter: string | null;
  currency: string;
  canWrite: boolean;
  /** Spalte «Projekt» im Erfassen-Dialog (1.19 P3): nur mit projects.read und Feature projects */
  showProjects?: boolean;
};

const SOURCE_BADGE: Record<JournalSource, BadgeVariant> = {
  journal: "neutral",
  opening: "info",
  reversal: "danger",
  simple: "violet",
  invoice: "info",
  payment: "success",
  bank: "warning",
};

const PAGE_SIZE = 100;

export function JournalView({ books, initialYears, initialAccounts, initialJournal, initialAccountFilter, currency, canWrite, showProjects = false }: Props) {
  const t = useTranslations("finances");
  const locale = useLocale();
  const showToast = useToast();
  const { requestReason, dialog: reasonDialog } = useReasonDialog();
  const bookQ = useSearchParams()?.get("book") ?? null;
  const money = (rappen: number) => formatMoney(rappen / 100, currency, locale, { currencyFirst: true });

  const currentYear = initialYears.find((y) => y.is_current) ?? initialYears[0] ?? null;
  const [yearId, setYearId] = useState<string | null>(null);
  const [accountId, setAccountId] = useState<string | null>(initialAccountFilter);
  const [eventId, setEventId] = useState<string | null>(null);
  const [text, setText] = useState("");
  const [source, setSource] = useState<JournalSource | "all">("all");
  const [entries, setEntries] = useState<JournalEntry[]>(initialJournal?.items ?? []);
  const [hasMore, setHasMore] = useState(initialJournal?.has_more ?? false);
  const [loading, setLoading] = useState(false);
  const [expanded, setExpanded] = useState<Set<string>>(new Set());
  const [modalOpen, setModalOpen] = useState(false);
  const [modalTemplate, setModalTemplate] = useState<JournalTemplate | null>(null);
  const [templates, setTemplates] = useState<JournalTemplate[]>([]);
  const [receiptsFor, setReceiptsFor] = useState<JournalEntry | null>(null);
  // Vorschlag «Als Umbuchung buchen» aus der Buchungsmaske (Design 1.19 Nr. 90): öffnet die Umbuchung vorbelegt
  const [transferInitial, setTransferInitial] = useState<TransferInitial | null>(null);
  const activeBook = resolveActiveBook(books, bookQ);
  const otherBooks = books.filter((b) => !b.is_archived && b.id !== activeBook?.id && b.currency === activeBook?.currency);

  const yearClosed = (() => {
    if (!yearId) return false;
    return initialYears.find((y) => y.id === yearId)?.status === "closed";
  })();

  // Text-Filter über einen Ref: die Liste lädt beim Verlassen/Enter neu (unten), nicht bei jedem
  // Tastendruck – so bleibt `buildPath`/`reload` stabil und der Filter-Effekt feuert nur bei den
  // strukturierten Filtern (Jahr, Konto, Termin, Quelle).
  const textRef = useRef("");
  textRef.current = text;
  const buildPath = useCallback((offset: number) => {
    const params = new URLSearchParams({ limit: String(PAGE_SIZE), offset: String(offset) });
    if (bookQ) params.set("book", bookQ);
    if (yearId) params.set("fiscal_year_id", yearId);
    if (accountId) params.set("account_id", accountId);
    if (eventId) params.set("event_id", eventId);
    if (textRef.current.trim()) params.set("text", textRef.current.trim());
    if (source !== "all") params.set("source", source);
    return `/api/finance/journal?${params.toString()}`;
  }, [bookQ, yearId, accountId, eventId, source]);

  // Antworten in falscher Reihenfolge (schneller Buch-/Filterwechsel): nur die letzte Anfrage zählt (1.19 C5)
  const requestSeq = useRef(0);
  const reload = useCallback(async () => {
    const seq = ++requestSeq.current;
    setLoading(true);
    try {
      const data = await browserApiFetch<JournalList>(buildPath(0));
      if (seq !== requestSeq.current) return;
      setEntries(data?.items ?? []);
      setHasMore(data?.has_more ?? false);
    } catch {
      if (seq === requestSeq.current) showToast(t("journal.loadFailed"), "error");
    } finally {
      if (seq === requestSeq.current) setLoading(false);
    }
  }, [buildPath, showToast, t]);

  // Buchwechsel (?book=): Konto- und Terminfilter gehören zum alten Buch, das Jahr ebenso - zurücksetzen, sonst
  // ginge ein veralteter Filter mit dem neuen Buch an den Server (1.19 C5, JournalView-Robustheit)
  const lastBook = useRef(bookQ);
  useEffect(() => {
    if (lastBook.current === bookQ) return;
    lastBook.current = bookQ;
    setYearId(null);
    setAccountId(null);
    setEventId(null);
    setExpanded(new Set());
  }, [bookQ]);

  // Erster Render nutzt die Server-Daten; danach auf Filterwechsel neu laden
  const firstRender = useRef(true);
  useEffect(() => {
    if (firstRender.current) {
      firstRender.current = false;
      return;
    }
    void reload();
  }, [yearId, accountId, eventId, source, reload]);

  // Belege einer Journalbuchung
  useEffect(() => {
    if (!canWrite) return;
    browserApiFetch<JournalTemplate[]>(withBook("/api/finance/journal-templates", bookQ)).then((d) => setTemplates(d ?? [])).catch(() => undefined);
  }, [bookQ, canWrite]);

  async function loadMore() {
    const seq = ++requestSeq.current;
    setLoading(true);
    try {
      const data = await browserApiFetch<JournalList>(buildPath(entries.length));
      if (seq !== requestSeq.current) return;
      setEntries((prev) => [...prev, ...(data?.items ?? [])]);
      setHasMore(data?.has_more ?? false);
    } catch {
      if (seq === requestSeq.current) showToast(t("journal.loadFailed"), "error");
    } finally {
      if (seq === requestSeq.current) setLoading(false);
    }
  }

  async function reverse(entry: JournalEntry) {
    const reason = await requestReason({
      title: t("reversal.title"),
      description: t("reversal.description", { amount: money(entry.total_rappen), description: entry.description }),
      confirmLabel: t("reversal.confirm"),
      help: t("reversal.help"),
    });
    if (!reason) return;
    try {
      await browserApiFetch<JournalEntry>(withBook(`/api/finance/journal/${entry.id}/reverse`, bookQ), { method: "POST", body: JSON.stringify({ reason }) });
      showToast(t("reversal.done"), "success");
      await reload();
    } catch (error) {
      const code = error instanceof ApiError && error.detail && typeof error.detail === "object" && "code" in error.detail ? String((error.detail as { code: unknown }).code) : "";
      showToast(code === "already_reversed" ? t("journal.errors.already_reversed") : code === "fiscal_year_closed" ? t("journal.errors.fiscal_year_closed") : t("reversal.failed"), "error");
    }
  }

  function onCreated(entry: JournalEntry) {
    setModalOpen(false);
    setModalTemplate(null);
    void reload();
    void entry;
  }

  // Soll-/Haben-Konto einer einfachen Buchung (genau eine Soll- und eine Haben-Zeile)
  function sides(entry: JournalEntry): { debit: string; credit: string; compound: boolean } {
    const debitLines = entry.lines.filter((l) => l.debit_rappen > 0);
    const creditLines = entry.lines.filter((l) => l.credit_rappen > 0);
    const label = (l: { account_number: string | null; account_name: string | null }) => `${l.account_number ? `${l.account_number} ` : ""}${l.account_name ?? ""}`;
    const compound = entry.lines.length > 2 || debitLines.length > 1 || creditLines.length > 1;
    return { debit: debitLines[0] ? label(debitLines[0]) : "–", credit: creditLines[0] ? label(creditLines[0]) : "–", compound };
  }

  const accounts = initialAccounts.filter((a) => !a.is_group);

  const rows: ReactElement[] = [];
  for (const entry of entries) {
    const s = sides(entry);
    const isExpanded = expanded.has(entry.id);
    const reversed = entry.is_reversed || entry.is_reversal;
    const canReverse = canWrite && !entry.is_reversal && !entry.is_reversed && !entry.fiscal_year_closed && entry.source !== "simple";
    rows.push(
      <tr key={entry.id} className={reversed ? "journal-row-reversed" : undefined}>
        <td className="num">{entry.entry_number ?? "–"}</td>
        <td className="num">{formatDate(entry.entry_date)}</td>
        <td>
          <span className="journal-text">{entry.description}</span>
          {entry.is_reversal && entry.reversal_of_number != null ? <span className="muted journal-ref"> {t("journal.reversalOf", { number: entry.reversal_of_number })}</span> : null}
          {entry.is_reversed ? <Badge variant="danger">{t("reversal.reversedBadge")}</Badge> : null}
          {entry.affects_cashbook ? <span className="muted journal-ref"> {t("journal.cashbookHint")}</span> : null}
          {entry.transfer_counterpart_book_id ? (
            // Innentransfer (Design 1.19 Nr. 90 «Gegenseite»): Badge und Sprung ins Journal des anderen Buchs
            <span className="journal-transfer-ref">
              <Badge variant="info">{t("journal.transferBadge")}</Badge>
              <Link href={withBook("/finances/journal", entry.transfer_counterpart_book_id) as Route}>
                {t("journal.transferCounterpart", { book: entry.transfer_counterpart_book_name ?? "" })}
              </Link>
            </span>
          ) : null}
        </td>
        <td>{s.compound ? <button type="button" className="journal-compound-toggle" aria-expanded={isExpanded} onClick={() => setExpanded((prev) => { const next = new Set(prev); if (next.has(entry.id)) next.delete(entry.id); else next.add(entry.id); return next; })}><ActionIcon name={isExpanded ? "chevronDown" : "chevronRight"} /> {t("journal.compound")}</button> : s.debit}</td>
        <td>{s.compound ? null : s.credit}</td>
        <td className="num num-end">{money(entry.total_rappen)}</td>
        <td className="journal-cell-receipts">
          {entry.receipt_count > 0 || canWrite ? (
            <ReceiptCountButton count={entry.receipt_count} description={entry.description} onClick={() => setReceiptsFor(entry)} />
          ) : null}
        </td>
        <td><Badge variant={SOURCE_BADGE[entry.source] ?? "neutral"}>{t(`journal.sources.${entry.source}`)}</Badge></td>
        <td className="finance-chart-actions-cell">
          {canReverse ? (
            <ActionMenu
              ariaLabel={entry.description}
              items={[{ label: t("reversal.action"), onClick: () => void reverse(entry), danger: true }]}
            />
          ) : null}
        </td>
      </tr>
    );
    if (s.compound && isExpanded) {
      entry.lines.forEach((line, index) => {
        rows.push(
          <tr key={`${entry.id}-line-${index}`} className="journal-line-detail">
            <td />
            <td />
            <td className="journal-line-detail-text">{line.text ?? ""}{line.event_title ? <span className="muted"> · {line.event_title}</span> : null}</td>
            <td>{line.debit_rappen > 0 ? `${line.account_number ? `${line.account_number} ` : ""}${line.account_name ?? ""}` : ""}</td>
            <td>{line.credit_rappen > 0 ? `${line.account_number ? `${line.account_number} ` : ""}${line.account_name ?? ""}` : ""}</td>
            <td className="num num-end">{money(line.debit_rappen > 0 ? line.debit_rappen : line.credit_rappen)}</td>
            <td colSpan={3} />
          </tr>
        );
      });
    }
  }

  const actions = canWrite && !yearClosed ? (
    <button type="button" className="button-primary" onClick={() => { setModalTemplate(null); setModalOpen(true); }}>{t("journal.newEntry")}</button>
  ) : null;

  return (
    <div className="finance-journal">
      <KasseHeader active="/finances/journal" showAccountsTab openCount={null} lead={t("journal.lead")} books={books} actions={actions} />
      {yearClosed ? <p className="finance-report-note" role="status">{t("journal.yearClosedBanner")}</p> : null}
      <div className="journal-filters">
        <label className="field">
          <span className="field-label">{t("journal.filterYear")}</span>
          <SearchableSelect options={initialYears} getId={(y) => y.id} getLabel={(y) => y.label} value={yearId} onChange={(y) => setYearId(y?.id ?? null)} nullLabel={t("journal.filterYearAll")} placeholder={t("journal.filterYearAll")} />
        </label>
        <label className="field">
          <span className="field-label">{t("journal.filterAccount")}</span>
          <SearchableSelect options={accounts} getId={(a) => a.id} getLabel={(a) => `${a.number ? `${a.number} ` : ""}${a.name ?? ""}`} value={accountId} onChange={(a) => setAccountId(a?.id ?? null)} nullLabel={t("journal.filterAccountAll")} placeholder={t("journal.filterAccountAll")} />
        </label>
        <label className="field">
          <span className="field-label">{t("journal.filterEvent")}</span>
          <EventPicker value={eventId} onChange={(option) => setEventId(option?.id ?? null)} nullLabel={t("journal.filterEventAll")} ariaLabel={t("journal.filterEvent")} />
        </label>
        <label className="field journal-filter-text">
          <span className="field-label">{t("journal.filterText")}</span>
          <input type="search" value={text} onChange={(e) => setText(e.target.value)} onKeyDown={(e) => { if (e.key === "Enter") void reload(); }} onBlur={() => void reload()} placeholder={t("journal.filterTextPlaceholder")} />
        </label>
      </div>
      <FilterTabs<JournalSource | "all">
        options={[
          { value: "all", label: t("journal.sourceAll") },
          { value: "journal", label: t("journal.sources.journal") },
          { value: "simple", label: t("journal.sources.simple") },
          { value: "opening", label: t("journal.sources.opening") },
          { value: "reversal", label: t("journal.sources.reversal") },
          { value: "invoice", label: t("journal.sources.invoice") },
          { value: "payment", label: t("journal.sources.payment") },
          { value: "bank", label: t("journal.sources.bank") },
        ]}
        value={source}
        onChange={setSource}
        ariaLabel={t("journal.filterSource")}
      />
      <DataTable
        columns={[
          { key: "no", label: t("journal.colNumber"), numeric: true },
          { key: "date", label: t("journal.colDate") },
          t("journal.colText"),
          t("journal.colDebitAccount"),
          t("journal.colCreditAccount"),
          { key: "amount", label: t("journal.colAmount"), numeric: true },
          t("journal.colReceipts"),
          t("journal.colSource"),
          t("journal.colActions"),
        ]}
        emptyMessage={loading ? t("journal.loading") : t("journal.empty", { year: currentYear?.label ?? "" })}
      >
        {rows}
      </DataTable>
      {hasMore ? (
        <div className="journal-more">
          <button type="button" className="button-secondary" disabled={loading} onClick={() => void loadMore()}>{loading ? t("journal.loadingMore") : t("journal.loadMore")}</button>
        </div>
      ) : null}

      {modalOpen ? (
        <JournalEntryModal
          accounts={initialAccounts}
          templates={templates}
          currency={currency}
          bk={(path) => withBook(path, bookQ)}
          initialDate={swissDateToday()}
          initialTemplate={modalTemplate}
          onClose={() => { setModalOpen(false); setModalTemplate(null); }}
          onSaved={onCreated}
          showProjects={showProjects}
          otherBooks={otherBooks}
          onSuggestTransfer={otherBooks.length > 0 && activeBook ? (args) => {
            setModalOpen(false);
            setModalTemplate(null);
            setTransferInitial({ fromBookId: activeBook.id, ...args });
          } : undefined}
        />
      ) : null}
      {transferInitial ? (
        <TransferModal
          books={books}
          initial={transferInitial}
          onClose={() => setTransferInitial(null)}
          onDone={() => { setTransferInitial(null); void reload(); }}
        />
      ) : null}

      {receiptsFor ? (
        <ReceiptsDialogLazy entry={receiptsFor} canWrite={canWrite} onClose={() => setReceiptsFor(null)} onCountChange={(count) => setEntries((prev) => prev.map((e) => (e.id === receiptsFor.id ? { ...e, receipt_count: count } : e)))} />
      ) : null}
      {reasonDialog}
    </div>
  );
}

// Belege einer Journalbuchung im Dialog (Belegablage lazy; Basis-Pfad /api/finance/journal)
function ReceiptsDialogLazy({ entry, canWrite, onClose, onCountChange }: { entry: JournalEntry; canWrite: boolean; onClose: () => void; onCountChange: (count: number) => void }) {
  const [module, setModule] = useState<typeof import("./receipts") | null>(null);
  useEffect(() => {
    let cancelled = false;
    import("./receipts").then((m) => { if (!cancelled) setModule(m); }).catch(() => undefined);
    return () => { cancelled = true; };
  }, []);
  if (!module) return null;
  const { ReceiptsDialog } = module;
  return <ReceiptsDialog transactionId={entry.id} description={entry.description} canWrite={canWrite} onClose={onClose} onCountChange={onCountChange} basePath="/api/finance/journal" />;
}
