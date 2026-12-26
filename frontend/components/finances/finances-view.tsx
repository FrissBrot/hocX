"use client";

import { parseAmountInput } from "@/lib/utils/amount";
import { useEffect, useRef, useState } from "react";
import type { Route } from "next";
import Link from "next/link";
import { useSearchParams } from "next/navigation";
import { useLocale, useTranslations } from "next-intl";
import { FilterTabs } from "@/components/ui/filter-tabs";
import { DateInput } from "@/components/ui/date-input";
import { EmptyState } from "@/components/ui/empty-state";
import { ActionIcon } from "@/components/ui/action-icons";
import { Modal, ModalSaveForm } from "@/components/ui/modal";
import { StatusBanner } from "@/components/ui/status-banner";
import { HelpPopover } from "@/components/ui/help-popover";
import { KasseHeader } from "@/components/finances/kasse-header";
import { DocumentExportButton } from "@/components/documents/export-dialog";
import { SearchableSelect } from "@/components/ui/searchable-select";
import { useReasonDialog } from "@/components/ui/reason-dialog";
import { BudgetWarning, FinanceAccount, FinanceBook, FinanceEventOption, FinancePeriodSummary, FinanceProjectOption, FinanceTaskPackageOption, FinanceTransaction, LedgerCategory, ReceiptScanResult } from "@/types/api";
import { browserApiFetch } from "@/lib/api/client";
import { withBook } from "@/lib/finances/book";
import { useConfirm } from "@/contexts/confirm-context";
import { useToast } from "@/contexts/toast-context";
import { useInfiniteScroll } from "@/lib/hooks/use-infinite-scroll";
import { formatDate, formatMoney } from "@/lib/utils/format";
import { financeErrorMessage, isFineTransaction, isStaleVersion, lockedReasonText } from "./finance-errors";
import { useFinesEnabled } from "@/lib/fines";
import { categoriesFor, categoryLabel } from "./ledger-labels";
import { EventPicker, eventOptionLabel } from "./booking-event-select";
import { TaskPackagePicker } from "./booking-task-package-select";
import { loadProjectOption, ProjectPicker } from "./booking-project-select";
import { TransferModal } from "./transfer-modal";
// Belegablage (1.16): Zeilenknopf im Startbündel, alles Weitere erst beim Öffnen (Bundle-Budget)
import { loadReceipts, RECEIPT_ACCEPT, ReceiptCountButton, useReceiptsModule } from "./receipts-lazy";

const PAGE_SIZE = 50;

type Props = {
  initialAccounts: FinanceAccount[];
  /** Vereinswährung aus den Mandanten-Einstellungen (gilt für alle Konten). */
  currency: string;
  /** finances.manage und Feature «finance» mit Vollzugriff (nicht nur lesend nach Downgrade). */
  canWrite: boolean;
  /** Feature «finance» nur noch lesend (Downgrade): Hinweisbanner statt Schreibaktionen. */
  readOnly?: boolean;
  /** Anzahl offener Bussen für den Zähler am Reiter «Bussen» (null = unbekannt). */
  openFineCount?: number | null;
  /** Finanzbücher der Organisation (FB, 1.18): Umschalter im Kopf ab dem zweiten Buch. */
  books?: FinanceBook[];
  /** Feld «Projekt» (1.19 P3): nur mit projects.read und gebuchtem Feature projects */
  showProjects?: boolean;
};

const ALL_YEARS = "all";
/** Präfix der Auswahl «Geschäftsjahr» in den Jahres-Chips (sonst Kalenderjahr). */
const FISCAL_PREFIX = "fy:";

/** Wie lange eine neu erfasste Buchung hervorgehoben bleibt. */
const HIGHLIGHT_MS = 2400;

export function FinancesView({ initialAccounts, currency: tenantCurrency, canWrite, readOnly = false, openFineCount = null, books = [], showProjects = false }: Props) {
  const t = useTranslations("finances");
  const tCommon = useTranslations("common");
  // Aktives Buch (FB, 1.18): aus ?book= (sonst Standard); scoped alle Finanz-Abrufe dieser Ansicht.
  const bookQ = useSearchParams()?.get("book") ?? null;
  const bk = (path: string) => withBook(path, bookQ);
  const locale = useLocale();
  const confirm = useConfirm();
  const showToast = useToast();
  // Bussen ein-/ausschaltbar (1.15): Buchungen aus Bussen bleiben, nur ohne Bussen-Kontext
  const showsFines = useFinesEnabled();
  const [accounts, setAccounts] = useState(initialAccounts);
  const [selected, setSelected] = useState<FinanceAccount | null>(null);
  const [transactions, setTransactions] = useState<FinanceTransaction[]>([]);
  const [loadingTx, setLoadingTx] = useState(false);
  const [hasMoreTx, setHasMoreTx] = useState(false);
  const [isLoadingMoreTx, setIsLoadingMoreTx] = useState(false);
  // Jahressicht: "" = alle Jahre. Summe/Anfangs-/Endsaldo kommen vom Backend (ganze Historie).
  const [year, setYear] = useState("");
  const [summary, setSummary] = useState<FinancePeriodSummary | null>(null);
  // Filter «Termin» (1.16): nur Buchungen dieses Termins, Summen nur darüber
  const [eventFilter, setEventFilter] = useState<FinanceEventOption | null>(null);
  // Schneller Kontowechsel A→B: nur die Antwort der letzten Anfrage zählt (wie mobile-finances).
  const requestRef = useRef(0);
  // Neu erfasste Buchung kurz hervorheben (Design «Kasse und Bussen v2»)
  const [highlightTxId, setHighlightTxId] = useState<string | null>(null);

  // Account form
  const [showAccountForm, setShowAccountForm] = useState(false);
  const [editingAccount, setEditingAccount] = useState<FinanceAccount | null>(null);
  // Währung: Organisationswährung oder eine andere (Fremdwährungskonto, eigene Auswertung, 1.13)
  const [accountDraft, setAccountDraft] = useState({ name: "", description: "", currency: tenantCurrency ?? "" });
  const [savingAccount, setSavingAccount] = useState(false);

  // Transaction form
  const [showTxForm, setShowTxForm] = useState(false);
  // Buchübergreifende Umbuchung (Paket 5): nur sinnvoll ab zwei aktiven Büchern
  const [showTransfer, setShowTransfer] = useState(false);
  const activeBooks = books.filter((book) => !book.is_archived);
  // Budget-Warnung (1.18, Paket 2): nach dem Buchen gesetzt, wenn die Ausgabe das (Beschluss-)Budget
  // ihres Kontos übersteigt. Nur ein Hinweis – die Buchung ist gültig (Entscheid 18.12.).
  const [budgetWarning, setBudgetWarning] = useState<BudgetWarning | null>(null);
  const [editingTx, setEditingTx] = useState<FinanceTransaction | null>(null);
  const [txDraft, setTxDraft] = useState<{ amount: string; description: string; transaction_date: string; category_id: string | null; event_id: string | null; task_package_id: string | null; project_id: string | null }>(
    { amount: "", description: "", transaction_date: today(), category_id: null, event_id: null, task_package_id: null, project_id: null }
  );
  // Termin der Buchung (1.16): Beschriftung der Auswahl, auch für einen nicht sichtbaren Termin
  const [txEvent, setTxEvent] = useState<FinanceEventOption | null>(null);
  // Aufgabenpaket der Buchung (Kostenstelle, 1.18, Paket 3b): Beschriftung der Auswahl, auch für ein
  // nicht sichtbares Aufgabenpaket. Zum Termin orthogonal.
  const [txTaskPackage, setTxTaskPackage] = useState<FinanceTaskPackageOption | null>(null);
  // Projekt der Buchung (Kostenstelle, 1.19 P3): Beschriftung der Auswahl; «vorgeschlagen», wenn es aus dem
  // gewählten Termin stammt (gespeichert wird nur, was im Feld steht)
  const [txProject, setTxProject] = useState<FinanceProjectOption | null>(null);
  const [txProjectSuggested, setTxProjectSuggested] = useState(false);
  // Belege (1.16): vorgemerkte Dateien einer neuen Buchung, Dialog «Belege» einer Zeile
  const [pendingReceipts, setPendingReceipts] = useState<File[]>([]);
  // Welche Felder die lokale Beleg-OCR zuletzt gefüllt hat (für den Hinweis «aus Beleg · bitte prüfen»).
  const [scanMarks, setScanMarks] = useState<{ amount: boolean; date: boolean; description: boolean }>({ amount: false, date: false, description: false });
  const [receiptTx, setReceiptTx] = useState<FinanceTransaction | null>(null);
  const receiptInputRef = useRef<HTMLInputElement>(null);
  const receiptsModule = useReceiptsModule(showTxForm || receiptTx !== null);
  // Kategorien (Hauptbuch 1.13): Gegenkonto jeder Buchung, ohne Auswahl «Übrige Einnahmen/Ausgaben»
  const [categories, setCategories] = useState<LedgerCategory[]>([]);
  const { requestReason, dialog: reasonDialog } = useReasonDialog();
  const [savingTx, setSavingTx] = useState(false);
  const [txDirection, setTxDirection] = useState<"income" | "expense">("income");
  const parsedTxAmountOrNull = parseAmountInput(txDraft.amount);
  const parsedTxAmount = parsedTxAmountOrNull ?? 0;
  const validTx = Boolean(txDraft.description.trim() && txDraft.transaction_date && parsedTxAmountOrNull !== null);

  // Wie im Design ist immer ein Konto offen: beim Laden das erste wählen.
  useEffect(() => {
    if (initialAccounts.length > 0) void openAccount(initialAccounts[0]);
    browserApiFetch<LedgerCategory[]>(bk("/api/finance/categories"))
      .then((data) => setCategories(data ?? []))
      .catch(() => setCategories([]));
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, []);

  useEffect(() => {
    if (!highlightTxId) return;
    const timer = setTimeout(() => setHighlightTxId(null), HIGHLIGHT_MS);
    return () => clearTimeout(timer);
  }, [highlightTxId]);

  async function openAccount(account: FinanceAccount) {
    setSelected(account);
    setShowTxForm(false);
    setEditingTx(null);
    setYear("");
    await reloadFirstPage(account.id, "", eventFilter?.id ?? null);
  }

  // Auswahl über der Buchungsliste: Geschäftsjahr («fy:<id>», 1.13) oder - solange es keine
  // Geschäftsjahre gibt - Kalenderjahr
  function yearParam(value: string): string {
    if (!value) return "";
    return value.startsWith(FISCAL_PREFIX)
      ? `fiscal_year_id=${encodeURIComponent(value.slice(FISCAL_PREFIX.length))}`
      : `year=${encodeURIComponent(value)}`;
  }

  // Jahr bzw. Geschäftsjahr und Termin (1.16) als Query-Teile
  function filterParams(forYear: string, forEvent: string | null): string[] {
    return [...(forYear ? [yearParam(forYear)] : []), ...(forEvent ? [`event_id=${encodeURIComponent(forEvent)}`] : [])];
  }

  function yearQuery(value: string, forEvent: string | null = eventFilter?.id ?? null): string {
    return filterParams(value, forEvent).map((part) => `&${part}`).join("");
  }

  async function reloadFirstPage(accountId: string, forYear: string = year, forEvent: string | null = eventFilter?.id ?? null) {
    const requestId = ++requestRef.current;
    setLoadingTx(true);
    const summaryParams = filterParams(forYear, forEvent);
    try {
      const [data, period] = await Promise.all([
        browserApiFetch<FinanceTransaction[]>(bk(`/api/finance/accounts/${accountId}/transactions?limit=${PAGE_SIZE}${yearQuery(forYear, forEvent)}`)),
        browserApiFetch<FinancePeriodSummary>(bk(`/api/finance/accounts/${accountId}/summary${summaryParams.length ? `?${summaryParams.join("&")}` : ""}`)),
      ]);
      if (requestId !== requestRef.current) return;
      setTransactions(data ?? []);
      setHasMoreTx((data ?? []).length === PAGE_SIZE);
      setSummary(period ?? null);
    } catch (error) {
      if (requestId !== requestRef.current) return;
      setTransactions([]);
      setHasMoreTx(false);
      setSummary(null);
      showToast(financeErrorMessage(error, t, "loadTxFailed"), "error");
    } finally {
      if (requestId === requestRef.current) setLoadingTx(false);
    }
  }

  async function changeYear(value: string) {
    if (!selected) return;
    setYear(value);
    await reloadFirstPage(selected.id, value);
  }

  async function changeEventFilter(option: FinanceEventOption | null) {
    setEventFilter(option);
    if (selected) await reloadFirstPage(selected.id, year, option?.id ?? null);
  }

  async function loadMoreTx() {
    if (!selected) return;
    const requestId = requestRef.current;
    setIsLoadingMoreTx(true);
    try {
      const next = await browserApiFetch<FinanceTransaction[]>(
        bk(`/api/finance/accounts/${selected.id}/transactions?skip=${transactions.length}&limit=${PAGE_SIZE}${yearQuery(year)}`)
      );
      if (requestId !== requestRef.current) return;
      setTransactions((current) => [...current, ...next]);
      setHasMoreTx(next.length === PAGE_SIZE);
    } catch (error) {
      showToast(financeErrorMessage(error, t, "loadTxFailed"), "error");
    } finally {
      setIsLoadingMoreTx(false);
    }
  }

  const loadMoreTxSentinelRef = useInfiniteScroll({
    hasMore: hasMoreTx,
    isLoading: isLoadingMoreTx,
    onLoadMore: () => void loadMoreTx(),
  });

  // The account's balance/transaction_count are only authoritative from the backend's
  // aggregate query (list_accounts) — refetch it instead of resumming the currently
  // loaded transaction page, which since pagination only ever holds a partial view.
  async function refreshAccounts(accountId: string) {
    const data = await browserApiFetch<FinanceAccount[]>(bk("/api/finance/accounts")).catch(() => null);
    if (!data) return;
    setAccounts(data);
    const updated = data.find((a) => a.id === accountId);
    if (updated) setSelected(updated);
  }

  // ── Account CRUD ────────────────────────────────────────────────────────────

  function startCreateAccount() {
    setEditingAccount(null);
    setAccountDraft({ name: "", description: "", currency: tenantCurrency ?? "" });
    setShowAccountForm(true);
  }

  function startEditAccount(account: FinanceAccount) {
    setEditingAccount(account);
    setAccountDraft({ name: account.name, description: account.description ?? "", currency: account.currency_label ?? "" });
    setShowAccountForm(true);
  }

  async function saveAccount() {
    if (savingAccount || !accountDraft.name.trim()) return;
    setSavingAccount(true);
    try {
      if (editingAccount) {
        const updated = await browserApiFetch<FinanceAccount>(`/api/finance/accounts/${editingAccount.id}`, {
          method: "PATCH",
          body: JSON.stringify({
            name: accountDraft.name,
            description: accountDraft.description || null,
            ...(accountDraft.currency.trim() && accountDraft.currency.trim() !== editingAccount.currency_label ? { currency_label: accountDraft.currency.trim() } : {}),
          }),
        });
        if (updated) {
          setAccounts((prev) => prev.map((a) => a.id === updated.id ? { ...a, name: updated.name, currency_label: updated.currency_label, description: updated.description } : a));
          if (selected?.id === updated.id) setSelected((prev) => prev ? { ...prev, ...updated } : prev);
        }
      } else {
        const created = await browserApiFetch<FinanceAccount>(bk("/api/finance/accounts"), {
          method: "POST",
          body: JSON.stringify({
            name: accountDraft.name,
            description: accountDraft.description || null,
            ...(accountDraft.currency.trim() ? { currency_label: accountDraft.currency.trim() } : {}),
          }),
        });
        if (created) setAccounts((prev) => [...prev, created]);
      }
      setShowAccountForm(false);
      showToast(t("accountSaved"), "success");
    } catch (error) {
      showToast(financeErrorMessage(error, t, "saveAccountFailed"), "error");
    } finally {
      setSavingAccount(false);
    }
  }

  async function deleteAccount(account: FinanceAccount) {
    if (!(await confirm({ message: t("deleteAccountConfirm", { name: account.name }), tone: "danger", confirmLabel: tCommon("delete") }))) return;
    try {
      await browserApiFetch(`/api/finance/accounts/${account.id}`, { method: "DELETE" });
      setAccounts((prev) => prev.filter((a) => a.id !== account.id));
      if (selected?.id === account.id) { setSelected(null); setTransactions([]); setSummary(null); }
      showToast(t("accountDeleted"), "success");
    } catch (error) {
      showToast(financeErrorMessage(error, t, "deleteAccountFailed"), "error");
    }
  }

  // ── Transaction CRUD ─────────────────────────────────────────────────────────

  // Projekt des Termins vorschlagen (1.19 P3), nur wenn noch kein Projekt gewählt ist; die Person sieht den
  // Vorschlag im Feld und speichert ihn ausdrücklich mit.
  function suggestProjectFromEvent(option: FinanceEventOption, currentProjectId: string | null) {
    if (!showProjects || currentProjectId || !option.project_id) return;
    const projectId = option.project_id;
    void loadProjectOption(projectId).then((project) => {
      if (!project) return;
      setTxDraft((d) => (d.project_id ? d : { ...d, project_id: project.id }));
      setTxProject((current) => current ?? project);
      setTxProjectSuggested(true);
    }).catch(() => undefined);
  }

  function startCreateTx(receipts: File[] = []) {
    // Aus einem Beleg erfasst (1.16): meist eine Ausgabe, Text aus dem Dateinamen
    setTxDirection(receipts.length > 0 ? "expense" : "income");
    setEditingTx(null);
    // Mit gesetztem Filter «Termin» gehört eine neue Buchung meist zu diesem Termin
    const description = receipts.length > 0 ? receipts[0].name.replace(/\.[^.]+$/, "").replace(/[_-]+/g, " ").trim().slice(0, 200) : "";
    setTxDraft({ amount: "", description, transaction_date: today(), category_id: null, event_id: eventFilter?.id ?? null, task_package_id: null, project_id: null });
    setScanMarks({ amount: false, date: false, description: false });
    setTxEvent(eventFilter);
    setTxTaskPackage(null);
    setTxProject(null);
    setTxProjectSuggested(false);
    if (eventFilter) suggestProjectFromEvent(eventFilter, null);
    setBudgetWarning(null);
    setPendingReceipts(receipts);
    setShowTxForm(true);
  }

  function startEditTx(tx: FinanceTransaction) {
    setEditingTx(tx);
    setTxDirection(tx.amount < 0 ? "expense" : "income");
    setTxDraft({ amount: String(Math.abs(tx.amount)), description: tx.description, transaction_date: tx.transaction_date, category_id: tx.category_id ?? null, event_id: tx.event_id ?? null, task_package_id: tx.task_package_id ?? null, project_id: tx.project_id ?? null });
    setTxEvent(txEventOption(tx, t("events.hidden")));
    setTxTaskPackage(txTaskPackageOption(tx, t("taskPackages.hidden")));
    setTxProject(txProjectOption(tx, t("projects.hidden")));
    setTxProjectSuggested(false);
    setPendingReceipts([]);
    setShowTxForm(true);
  }

  // Belege der neuen Buchung nach dem Speichern hochladen; die Buchung bleibt auch bei Fehlern
  async function uploadPendingReceipts(transactionId: string) {
    if (pendingReceipts.length === 0) return;
    try {
      const { rejectionMessages, uploadReceipts } = await loadReceipts();
      const result = await uploadReceipts(transactionId, pendingReceipts);
      for (const message of rejectionMessages(result.rejected, t)) showToast(message, "error");
    } catch (error) {
      showToast(financeErrorMessage(error, t, "receipts.savedWithoutReceipts"), "error");
    }
    setPendingReceipts([]);
  }

  // Vorschläge der lokalen Beleg-OCR übernehmen (1.18, Paket 8): nur leere Felder füllen, nichts
  // überschreiben, was der Nutzer schon getippt hat. Betrag kommt als Rappen (Ganzzahl).
  function applyReceiptScan(result: ReceiptScanResult) {
    const autoDesc = pendingReceipts[0]
      ? pendingReceipts[0].name.replace(/\.[^.]+$/, "").replace(/[_-]+/g, " ").trim().slice(0, 200)
      : "";
    const fillAmount = result.amount_rappen !== null && txDraft.amount.trim() === "";
    // Datum nur übernehmen, solange es noch der Vorgabe (heute) entspricht – eine bewusste Eingabe bleibt.
    const fillDate = Boolean(result.date) && txDraft.transaction_date === today();
    const fillDesc = Boolean(result.vendor) && (txDraft.description.trim() === "" || txDraft.description === autoDesc);
    setTxDraft((d) => ({
      ...d,
      amount: fillAmount && result.amount_rappen !== null ? (result.amount_rappen / 100).toFixed(2) : d.amount,
      transaction_date: fillDate && result.date ? result.date : d.transaction_date,
      description: fillDesc && result.vendor ? result.vendor.slice(0, 200) : d.description,
    }));
    setScanMarks({ amount: fillAmount, date: fillDate, description: fillDesc });
  }

  // Anzahl Belege einer Zeile nach Upload/Löschen im Dialog nachführen (ohne die Liste neu zu laden)
  function setReceiptCount(transactionId: string, count: number) {
    setTransactions((list) => list.map((item) => (item.id === transactionId ? { ...item, receipt_count: count } : item)));
  }

  async function saveTx() {
    if (!selected || savingTx || !validTx) return;
    const amount = txDirection === "expense" ? -parsedTxAmount : parsedTxAmount;
    setSavingTx(true);
    try {
      if (editingTx) {
        await browserApiFetch<FinanceTransaction>(`/api/finance/transactions/${editingTx.id}`, {
          method: "PATCH",
          // lock_version: Versionsprüfung (E12), eine inzwischen geänderte Buchung wird nicht überschrieben
          body: JSON.stringify({
            amount, description: txDraft.description, transaction_date: txDraft.transaction_date, category_id: txDraft.category_id,
            // Termin nur senden, wenn geändert (ein nicht sichtbarer Termin bleibt so unberührt)
            ...((txDraft.event_id ?? null) !== (editingTx.event_id ?? null) ? { event_id: txDraft.event_id } : {}),
            // Aufgabenpaket (Paket 3b) ebenso: nur senden, wenn geändert; sonst unberührt
            ...((txDraft.task_package_id ?? null) !== (editingTx.task_package_id ?? null) ? { task_package_id: txDraft.task_package_id } : {}),
            // Projekt (1.19 P3) ebenso: nur senden, wenn geändert
            ...((txDraft.project_id ?? null) !== (editingTx.project_id ?? null) ? { project_id: txDraft.project_id } : {}),
            lock_version: editingTx.lock_version,
          }),
        });
      } else {
        const created = await browserApiFetch<FinanceTransaction>(`/api/finance/accounts/${selected.id}/transactions`, {
          method: "POST",
          body: JSON.stringify({ amount, description: txDraft.description, transaction_date: txDraft.transaction_date, category_id: txDraft.category_id, event_id: txDraft.event_id, task_package_id: txDraft.task_package_id, project_id: txDraft.project_id }),
        });
        if (created?.id) {
          setHighlightTxId(created.id);
          await uploadPendingReceipts(created.id);
        }
        setBudgetWarning(created?.budget_warning ?? null);
      }
      // A single mutated transaction can shift the running balance of every transaction
      // after it, so reload the first page fresh rather than patching state locally.
      await Promise.all([reloadFirstPage(selected.id), refreshAccounts(selected.id)]);
      setShowTxForm(false);
      setEditingTx(null);
      showToast(t("txSaved"), "success");
    } catch (error) {
      if (isStaleVersion(error)) {
        const accountId = selected.id;
        showToast(financeErrorMessage(error, t, "saveTxFailed"), "error", {
          action: {
            label: tCommon("reload"),
            onClick: () => {
              setShowTxForm(false);
              setEditingTx(null);
              void Promise.all([reloadFirstPage(accountId), refreshAccounts(accountId)]);
            },
          },
        });
        return;
      }
      showToast(financeErrorMessage(error, t, "saveTxFailed"), "error");
    } finally {
      setSavingTx(false);
    }
  }

  async function deleteTx(tx: FinanceTransaction) {
    if (!selected) return;
    if (!(await confirm({ message: t("deleteTxConfirm"), tone: "danger", confirmLabel: tCommon("delete") }))) return;
    try {
      await browserApiFetch(`/api/finance/transactions/${tx.id}`, { method: "DELETE" });
      await Promise.all([reloadFirstPage(selected.id), refreshAccounts(selected.id)]);
      showToast(t("txDeleted"), "success");
    } catch (error) {
      showToast(financeErrorMessage(error, t, "deleteTxFailed"), "error");
    }
  }

  // Storno statt Löschen (1.13): Gegenbuchung heute, mit Pflicht-Begründung
  async function reverseTx(tx: FinanceTransaction) {
    if (!selected) return;
    const reason = await requestReason({
      title: t("reversal.title"),
      description: t("reversal.description", { amount: formatAmount(tx.amount, currency, locale), description: tx.description }),
      confirmLabel: t("reversal.confirm"),
      help: t("reversal.help"),
    });
    if (!reason) return;
    try {
      const created = await browserApiFetch<FinanceTransaction>(`/api/finance/transactions/${tx.id}/reverse`, {
        method: "POST",
        body: JSON.stringify({ reason }),
      });
      if (created?.id) setHighlightTxId(created.id);
      await Promise.all([reloadFirstPage(selected.id), refreshAccounts(selected.id)]);
      showToast(t("reversal.done"), "success");
    } catch (error) {
      showToast(financeErrorMessage(error, t, "reversal.failed"), "error");
    }
  }

  // Buchübergreifende Umbuchung stornieren (Paket 5): storniert BEIDE Beine über die transfer_group.
  async function reverseTransfer(tx: FinanceTransaction) {
    if (!selected || !tx.transfer_group) return;
    const reason = await requestReason({
      title: t("transfer.reverseTitle"),
      description: t("transfer.reverseDescription", { amount: formatAmount(tx.amount, currency, locale), description: tx.description }),
      confirmLabel: t("transfer.reverseConfirm"),
      help: t("transfer.reverseHelp"),
    });
    if (!reason) return;
    try {
      await browserApiFetch(`/api/finance/transfers/${tx.transfer_group}/reverse`, {
        method: "POST",
        body: JSON.stringify({ reason }),
      });
      await Promise.all([reloadFirstPage(selected.id), refreshAccounts(selected.id)]);
      showToast(t("transfer.reverseDone"), "success");
    } catch (error) {
      showToast(financeErrorMessage(error, t, "transfer.reverseFailed"), "error");
    }
  }

  const categoryById = new Map(categories.map((category) => [category.id, category]));
  const categoryOptions = categoriesFor(categories, txDirection, txDraft.category_id);

  const currency = selected?.currency_label ?? "";
  const fiscalYears = summary?.fiscal_years ?? [];
  const yearOptions = fiscalYears.length
    ? fiscalYears.map((item) => ({ value: `${FISCAL_PREFIX}${item.id}`, label: item.label }))
    : (summary?.years ?? []).map((value) => ({ value: String(value), label: String(value) }));
  const selectedFiscal = year.startsWith(FISCAL_PREFIX) ? fiscalYears.find((item) => `${FISCAL_PREFIX}${item.id}` === year) : undefined;
  const selectedPeriod = !year
    ? null
    : selectedFiscal
      ? { start: selectedFiscal.start_date, end: selectedFiscal.end_date, label: selectedFiscal.label }
      : year.startsWith(FISCAL_PREFIX)
        ? null
        : { start: `${year}-01-01`, end: `${year}-12-31`, label: year };

  const accountModal = (
    <>
    {canWrite && (
      <Modal
        open={showAccountForm}
        title={editingAccount ? t("editAccountTitle") : t("newAccountTitle")}
        description={t("accountModalDescription")}
        className="finance-account-modal"
        onClose={() => setShowAccountForm(false)}
      >
        <ModalSaveForm className="grid finance-form-modal" onSubmit={(event) => { event.preventDefault(); return saveAccount(); }}>
          <label className="field-stack">
            <span className="field-label">{t("nameLabel")}</span>
            <input value={accountDraft.name} onChange={(e) => setAccountDraft((d) => ({ ...d, name: e.target.value }))} placeholder={t("namePlaceholder")} required autoFocus />
          </label>
          <div className="field-stack">
            <span className="field-label">
              {t("currencyLabel")}{" "}
              <HelpPopover topic={t("currencyHelpTopic")} docs={{ page: "finanzen", anchor: "konten" }}>{t("currencyHelp")}</HelpPopover>
            </span>
            {editingAccount && editingAccount.transaction_count > 0 ? (
              <span className="field-help">
                {editingAccount.currency_label}
                {" · "}
                {t("currencyLocked")}
              </span>
            ) : (
              <>
                <input
                  aria-label={t("currencyLabel")}
                  value={accountDraft.currency}
                  maxLength={20}
                  onChange={(e) => setAccountDraft((d) => ({ ...d, currency: e.target.value }))}
                />
                <span className="field-help">
                  {accountDraft.currency.trim() && accountDraft.currency.trim() !== tenantCurrency
                    ? t("currencyForeignHint", { currency: tenantCurrency })
                    : t("currencyFromSettings", { currency: tenantCurrency })}
                </span>
              </>
            )}
          </div>
          <label className="field-stack">
            <span className="field-label">{t("descriptionLabel")}</span>
            <textarea rows={3} value={accountDraft.description} onChange={(e) => setAccountDraft((d) => ({ ...d, description: e.target.value }))} placeholder={t("descriptionPlaceholder")} />
          </label>
          <div className="modal-actions">
            <button type="button" className="button-ghost" onClick={() => setShowAccountForm(false)}>{tCommon("cancel")}</button>
            <button data-modal-save type="submit" className="button-primary" disabled={savingAccount || !accountDraft.name.trim()}>
              {savingAccount ? t("saving") : tCommon("save")}
            </button>
          </div>
        </ModalSaveForm>
      </Modal>
    )}
    </>
  );


  const header = <KasseHeader active="/finances" showAccountsTab openCount={openFineCount} lead={t(showsFines ? "kasse.leadAccounts" : "kasse.leadAccountsNoFines")} books={books} />;

  if (accounts.length === 0) {
    return (
      <div className="grid kasse">
        {header}
        {readOnly ? <StatusBanner tone="info" message={t("readOnlyBanner")} /> : null}
        <EmptyState
          title={t("emptyTitle")}
          description={t("emptyDescription")}
          actions={
            canWrite ? (
              <button type="button" className="button-primary" onClick={startCreateAccount}>
                {t("createAccount")}
              </button>
            ) : null
          }
          hint={t("emptyHint")}
        />
        {accountModal}
      </div>
    );
  }

  return (
    <div className="grid kasse">
    {header}
    {readOnly ? <StatusBanner tone="info" message={t("readOnlyBanner")} /> : null}
    {budgetWarning ? (
      <StatusBanner
        tone="warning"
        message={t(budgetWarning.from_decision ? "decision.bookingWarning" : "decision.bookingWarningNoDecision", {
          account: `${budgetWarning.account_number ? `${budgetWarning.account_number} ` : ""}${budgetWarning.account_name ?? ""}`.trim() || "—",
          amount: formatMoney(Math.abs(budgetWarning.remaining_rappen) / 100, budgetWarning.currency, locale, { currencyFirst: true }),
        })}
      />
    ) : null}
    <div className="finance-layout">
      {/* ── Account sidebar ── */}
      <aside className="finance-sidebar">
        <div className="finance-sidebar-header">
          <span className="finance-sidebar-title">{t("accountsLabel")}</span>
          {canWrite && <button type="button" className="button-icon-soft" onClick={startCreateAccount} title={t("createAccountAria")} aria-label={t("createAccountAria")}><ActionIcon name="add" /></button>}
        </div>

        <div className="finance-account-list">
          {accounts.map((account) => (
            // Barrierefrei: die Karte selbst ist ein echter Button (Enter/Leertaste ohne
            // Seiten-Scroll), Bearbeiten/Löschen stehen daneben statt verschachtelt darin.
            <div key={account.id} className={`finance-account-card${selected?.id === account.id ? " finance-account-card-active" : ""}`}>
              <button
                type="button"
                className="finance-account-open"
                aria-pressed={selected?.id === account.id}
                onClick={() => void openAccount(account)}
              >
                <span className="finance-account-name">{account.name}</span>
                <span className="finance-account-count">{t("transactionCount", { count: account.transaction_count })}</span>
                <span className={`finance-account-balance${account.balance < 0 ? " finance-balance-negative" : ""}`}>
                  {formatAmount(account.balance, account.currency_label, locale, true)}
                </span>
                {showsFines && account.provisional_balance > 0 ? (
                  <span className="finance-account-provisional">
                    {t("kasse.accountOpen", { amount: formatAmount(account.provisional_balance, account.currency_label, locale, true) })}
                  </span>
                ) : null}
                {account.description ? <span className="finance-account-desc">{account.description}</span> : null}
              </button>
              <div className="finance-account-actions">
                {canWrite && <button type="button" className="button-icon-soft-sm" onClick={() => startEditAccount(account)} title={tCommon("edit")} aria-label={tCommon("edit")}><ActionIcon name="edit" /></button>}
                {canWrite && <button type="button" className="button-icon-soft-sm button-icon-soft-danger" onClick={() => void deleteAccount(account)} title={tCommon("delete")} aria-label={tCommon("delete")}><ActionIcon name="delete" /></button>}
              </div>
            </div>
          ))}
        </div>

        {accountModal}
      </aside>

      {/* ── Transaction panel ── */}
      <main className="finance-main">
        {!selected ? (
          <div className="finance-placeholder">
            <p className="muted">{t("selectAccountHint")}</p>
          </div>
        ) : (
          <>
            <div className="finance-main-header">
              <div>
                <h2 className="finance-main-title">{selected.name}</h2>
                <div className={`finance-main-balance${selected.balance < 0 ? " finance-balance-negative" : ""}`}>
                  {formatAmount(selected.balance, selected.currency_label, locale, true)}
                </div>
                {showsFines && selected.provisional_balance > 0 ? (
                  <div className="finance-account-provisional">
                    {t("kasse.provisionalOpen", { amount: formatAmount(selected.provisional_balance, selected.currency_label, locale, true) })}{" "}
                    <HelpPopover topic={t("provisionalHelpTopic")} docs={{ page: "finanzen", anchor: "provisorischer-saldo" }}>{t("provisionalHelp")}</HelpPopover>
                  </div>
                ) : null}
              </div>
              <div className="finance-main-actions">
                <DocumentExportButton
                  label={t("exportButton")}
                  context={{
                    documentType: "finance",
                    params: { account_id: selected.id, ...(selectedPeriod ? { date_from: selectedPeriod.start, date_to: selectedPeriod.end } : {}) },
                  }}
                />
                {canWrite && (
                  <>
                    {/* Beleg zuerst (1.16): Datei wählen bzw. fotografieren, dann die Buchung daraus erfassen */}
                    <input
                      ref={receiptInputRef}
                      type="file"
                      accept={RECEIPT_ACCEPT}
                      multiple
                      hidden
                      onChange={(event) => {
                        const files = Array.from(event.target.files ?? []);
                        event.target.value = "";
                        if (files.length > 0) startCreateTx(files);
                      }}
                    />
                    <button type="button" className="button-secondary" data-help-id="finances.from_receipt" disabled={showTxForm} onClick={() => receiptInputRef.current?.click()}>
                      {t("receipts.fromReceipt")}
                    </button>
                  </>
                )}
                {canWrite && activeBooks.length >= 2 && (
                  <button type="button" className="button-secondary" data-help-id="finances.transfer" disabled={showTxForm} onClick={() => setShowTransfer(true)}>
                    {t("transfer.openButton")}
                  </button>
                )}
                {canWrite && <button type="button" className="button-primary" disabled={showTxForm} onClick={() => startCreateTx()}>{t("addTransaction")}</button>}
              </div>
            </div>

            <div className="finance-period">
              <div className="finance-period-year" role="group" aria-label={t("yearLabel")}>
                <FilterTabs
                  variant="chips"
                  options={[
                    ...yearOptions,
                    { value: ALL_YEARS, label: t("yearAll") },
                  ]}
                  value={year || ALL_YEARS}
                  onChange={(value) => void changeYear(value === ALL_YEARS ? "" : value)}
                />
              </div>
              <div className="finance-period-event">
                <span className="field-label" id="finance-event-filter-label">{t("events.filterLabel")}</span>
                <EventPicker
                  value={eventFilter?.id ?? null}
                  selected={eventFilter}
                  onChange={(option) => void changeEventFilter(option)}
                  nullLabel={t("events.filterAll")}
                  labelledBy="finance-event-filter-label"
                />
                {eventFilter ? (
                  <Link className="finance-period-event-link" href={`/finances/events/${eventFilter.id}` as Route}>{t("events.openSettlement")}</Link>
                ) : null}
              </div>
              {summary ? (
                <dl className="finance-period-totals">
                  {year && !eventFilter ? (
                    <div><dt>{t("periodOpening")}</dt><dd>{formatAmount(summary.opening_balance, currency, locale)}</dd></div>
                  ) : null}
                  <div><dt>{t("periodIncome")}</dt><dd className="finance-amount-pos">{formatAmount(summary.income, currency, locale)}</dd></div>
                  <div><dt>{t("periodExpenses")}</dt><dd className="finance-amount-neg">{formatAmount(summary.expenses, currency, locale)}</dd></div>
                  {eventFilter ? (
                    // Mit Termin: Saldo des Termins statt Kontostand am Periodenende
                    <div><dt>{t("events.net")}</dt><dd className={summary.net < 0 ? "finance-balance-negative" : undefined}>{formatAmount(summary.net, currency, locale)}</dd></div>
                  ) : (
                    <div><dt>{t("periodClosing")}</dt><dd className={summary.closing_balance < 0 ? "finance-balance-negative" : undefined}>{formatAmount(summary.closing_balance, currency, locale)}</dd></div>
                  )}
                </dl>
              ) : null}
            </div>

            {canWrite && showTxForm && (
              <form className="grid finance-tx-form" onSubmit={(event) => { event.preventDefault(); void saveTx(); }} onKeyDown={(event) => { if (event.key === "Escape" && !savingTx) { setShowTxForm(false); setEditingTx(null); } }}>
                <div className="finance-tx-form-header">
                  <h3 className="finance-tx-form-title">{editingTx ? t("editTransactionTitle") : t("newTransactionTitle")}</h3>
                  <div className={`finance-tx-direction finance-tx-direction-${txDirection}`}>
                    <FilterTabs
                      options={[{ value: "income", label: t("income") }, { value: "expense", label: t("expense") }]}
                      value={txDirection}
                      onChange={(value) => {
                        setTxDirection(value);
                        // Kategorie der anderen Richtung passt nicht mehr (Umbuchung passt zu beiden)
                        setTxDraft((d) => {
                          const current = d.category_id ? categoryById.get(d.category_id) : undefined;
                          return current && current.kind !== value && current.kind !== "clearing" ? { ...d, category_id: null } : d;
                        });
                      }}
                    />
                  </div>
                  <button type="button" className="button-icon-soft finance-tx-close" aria-label={tCommon("close")} disabled={savingTx} onClick={() => { setShowTxForm(false); setEditingTx(null); }}><ActionIcon name="close" /></button>
                </div>
                <div className="finance-tx-form-row">
                  <label className={`field-stack finance-tx-field-amount${scanMarks.amount ? " finance-scan-marked" : ""}`}>
                    <span className="field-label">{t("amountLabel")}</span>
                    <span className="finance-tx-amount-input">
                      <span className="finance-tx-currency" aria-hidden="true">{currency}</span>
                      <input
                        value={txDraft.amount}
                        onChange={(e) => { setTxDraft((d) => ({ ...d, amount: e.target.value })); setScanMarks((m) => (m.amount ? { ...m, amount: false } : m)); }}
                        aria-label={t("amountWithCurrencyLabel", { currency })}
                        inputMode="decimal"
                        placeholder="0.00"
                        required
                        autoFocus
                      />
                    </span>
                    {scanMarks.amount ? <span className="field-help finance-scan-mark">{t("receipts.scan.fieldMark")}</span> : null}
                  </label>
                  <label className={`field-stack finance-tx-field-desc${scanMarks.description ? " finance-scan-marked" : ""}`}>
                    <span className="field-label">{t("txDescriptionLabel")}</span>
                    <input
                      value={txDraft.description}
                      onChange={(e) => { setTxDraft((d) => ({ ...d, description: e.target.value })); setScanMarks((m) => (m.description ? { ...m, description: false } : m)); }}
                      placeholder={t("txDescriptionPlaceholder")}
                      required
                    />
                    {scanMarks.description ? <span className="field-help finance-scan-mark">{t("receipts.scan.fieldMark")}</span> : null}
                  </label>
                  <div className={`field-stack finance-tx-field-date${scanMarks.date ? " finance-scan-marked" : ""}`}>
                    <label className="field-label" htmlFor="finance-tx-date">{t("dateLabel")}</label>
                    <div className="finance-tx-date-input">
                      <DateInput id="finance-tx-date" value={txDraft.transaction_date} onChange={(value) => { setTxDraft((d) => ({ ...d, transaction_date: value })); setScanMarks((m) => (m.date ? { ...m, date: false } : m)); }} required />
                      <button type="button" className="button-ghost finance-tx-today" onClick={() => { setTxDraft((d) => ({ ...d, transaction_date: today() })); setScanMarks((m) => (m.date ? { ...m, date: false } : m)); }}>{t("today")}</button>
                    </div>
                    {scanMarks.date ? <span className="field-help finance-scan-mark">{t("receipts.scan.fieldMark")}</span> : null}
                  </div>
                </div>
                {categories.length > 0 ? (
                  <div className="field-stack finance-tx-field-category">
                    <span className="field-label" id="finance-tx-category-label">{t("categories.fieldLabel")}</span>
                    <SearchableSelect
                      options={categoryOptions}
                      getId={(category) => category.id}
                      getLabel={(category) => categoryLabel(category, t)}
                      value={txDraft.category_id}
                      onChange={(category) => setTxDraft((d) => ({ ...d, category_id: category?.id ?? null }))}
                      nullLabel={txDirection === "income" ? t("categories.noneIncome") : t("categories.noneExpense")}
                      placeholder={txDirection === "income" ? t("categories.noneIncome") : t("categories.noneExpense")}
                      triggerProps={{ "aria-labelledby": "finance-tx-category-label" }}
                    />
                  </div>
                ) : null}
                <div className="field-stack finance-tx-field-event">
                  <span className="field-label" id="finance-tx-event-label">
                    {t("events.fieldLabel")}{" "}
                    <HelpPopover topic={t("events.helpTopic")} docs={{ page: "finanzen", anchor: "termin" }}>{t("events.help")}</HelpPopover>
                  </span>
                  <EventPicker
                    value={txDraft.event_id}
                    selected={txEvent}
                    onChange={(option) => {
                      setTxEvent(option);
                      setTxDraft((d) => ({ ...d, event_id: option?.id ?? null }));
                      if (option) suggestProjectFromEvent(option, txDraft.project_id);
                    }}
                    nullLabel={t("events.none")}
                    labelledBy="finance-tx-event-label"
                  />
                </div>
                {/* Projekt als dritte Kostenstelle (1.19 P3): eigene Angabe, nie aus dem Termin abgeleitet; der Termin
                    schlägt sein Projekt nur vor */}
                {showProjects ? (
                  <div className="field-stack finance-tx-field-project">
                    <span className="field-label" id="finance-tx-project-label">{t("projects.label")}</span>
                    <ProjectPicker
                      value={txDraft.project_id}
                      selected={txProject}
                      onChange={(option) => {
                        setTxProject(option);
                        setTxProjectSuggested(false);
                        setTxDraft((d) => ({ ...d, project_id: option?.id ?? null }));
                      }}
                      nullLabel={t("projects.none")}
                      labelledBy="finance-tx-project-label"
                    />
                    {txProjectSuggested && txDraft.project_id ? <span className="field-help">{t("projects.suggested")}</span> : null}
                  </div>
                ) : null}
                {/* Aufgabenpaket als zweite, zum Termin orthogonale Kostenstelle (1.18, Paket 3b) */}
                <div className="field-stack finance-tx-field-task-package">
                  <span className="field-label" id="finance-tx-task-package-label">{t("taskPackages.label")}</span>
                  <TaskPackagePicker
                    value={txDraft.task_package_id}
                    selected={txTaskPackage}
                    onChange={(option) => {
                      setTxTaskPackage(option);
                      setTxDraft((d) => ({ ...d, task_package_id: option?.id ?? null }));
                    }}
                    nullLabel={t("taskPackages.none")}
                    labelledBy="finance-tx-task-package-label"
                  />
                </div>
                {/* Belege (1.16): an einer gespeicherten Buchung direkt, an einer neuen nach dem Speichern */}
                {!receiptsModule ? null : editingTx ? (
                  <div className="field-stack finance-tx-field-receipts">
                    <span className="field-label">{t("receipts.title")}</span>
                    <receiptsModule.ReceiptList transactionId={editingTx.id} canWrite={canWrite} onCountChange={(count) => setReceiptCount(editingTx.id, count)} />
                  </div>
                ) : (
                  <div className="finance-tx-field-receipts">
                    <receiptsModule.PendingReceipts files={pendingReceipts} onChange={setPendingReceipts} disabled={savingTx} />
                    <receiptsModule.ReceiptScanButton file={receiptsModule.scannableReceipt(pendingReceipts)} onApply={applyReceiptScan} disabled={savingTx} />
                  </div>
                )}
                <div className="finance-tx-form-footer">
                  <p className="finance-tx-booking-note">{t.rich("bookedTo", { account: selected.name, strong: (chunks) => <strong>{chunks}</strong> })}</p>
                  <div className="finance-form-actions">
                    <button type="button" className="button-secondary" disabled={savingTx} onClick={() => { setShowTxForm(false); setEditingTx(null); }}>{tCommon("cancel")}</button>
                    <button type="submit" className="button-primary" disabled={savingTx || !validTx}>
                      {savingTx ? t("saving") : editingTx ? t("update") : tCommon("add")}
                    </button>
                  </div>
                </div>
              </form>
            )}

            {loadingTx ? (
              <p className="muted">{tCommon("loading")}</p>
            ) : transactions.length === 0 ? (
              <p className="muted finance-empty">{eventFilter ? t("events.noTransactions") : year ? t("noTransactionsYear", { year: selectedPeriod?.label ?? year }) : canWrite ? t("noTransactions") : t("noTransactionsReadOnly")}</p>
            ) : (
              // Raster mit Tabellenrollen: Screenreader lesen Spaltenköpfe zu jedem Betrag/Saldo vor
              <div className="finance-tx-table" role="table" aria-label={t("txTableLabel", { account: selected.name })}>
                <div className="finance-tx-header" role="row">
                  <span role="columnheader">{t("colDate")}</span>
                  <span role="columnheader">{t("colDescription")}</span>
                  <span role="columnheader" className="finance-tx-cell-right">{t("colAmount")}</span>
                  <span role="columnheader" className="finance-tx-cell-right">{t("colBalance")}</span>
                  <span role="columnheader" className="finance-tx-actions" aria-label={tCommon("actions")}>
                    {transactions.some((tx) => tx.locked_reason) ? (
                      <HelpPopover topic={t("lockedHelpTopic")} docs={{ page: "finanzen", anchor: "buchungen-korrigieren" }}>{t(showsFines ? "lockedHelp" : "lockedHelpNoFines")}</HelpPopover>
                    ) : null}
                  </span>
                </div>
                {transactions.map((tx) => {
                  const running = tx.running_balance ?? tx.amount;
                  const lockedText = lockedReasonText(tx, t, showsFines);
                  return (
                    <div key={tx.id} role="row" className={`finance-tx-row${tx.amount < 0 ? " finance-tx-expense" : " finance-tx-income"}${tx.id === highlightTxId ? " finance-tx-row-new" : ""}`}>
                      <span role="cell" className="finance-tx-date">{formatDate(tx.transaction_date)}</span>
                      <span role="cell" className="finance-tx-desc">
                        {tx.description}
                        {/* Bussen-Kontext nur mit eingeschaltetem Bussen-System (1.15); die Buchung selbst bleibt */}
                        {showsFines && isFineTransaction(tx) ? (
                          <span className="finance-tx-origin">{t("kasse.fromFine")}</span>
                        ) : null}
                        {tx.category_id && categoryById.get(tx.category_id) ? (
                          <span className="finance-tx-category">{categoryLabel(categoryById.get(tx.category_id)!, t)}</span>
                        ) : null}
                        {tx.event_id ? (
                          tx.event_title ? (
                            <Link className="finance-tx-event" href={`/finances/events/${tx.event_id}` as Route} title={t("events.openSettlement")}>
                              {eventOptionLabel({ title: tx.event_title, event_date: tx.event_date ?? "", event_end_date: null })}
                            </Link>
                          ) : (
                            <span className="finance-tx-event">{t("events.hidden")}</span>
                          )
                        ) : null}
                        {tx.transfer_group && tx.transfer_counterpart_book_id ? (
                          // Innentransfer (1.19 C2): Gegenseite sichtbar, Sprung ins andere Buch
                          <Link className="finance-tx-event" href={withBook("/finances", tx.transfer_counterpart_book_id) as Route}>
                            {t("transfer.linkedTo", { book: tx.transfer_counterpart_book_name ?? "" })}
                          </Link>
                        ) : null}
                        {tx.reversal_of_id ? (
                          <span className="finance-tx-reversal" title={tx.reversal_reason ?? undefined}>
                            {t("reversal.badge")}{tx.reversal_reason ? `: ${tx.reversal_reason}` : ""}
                          </span>
                        ) : tx.reversed_by_id ? (
                          <span className="finance-tx-reversal">{t("reversal.reversedBadge")}</span>
                        ) : null}
                      </span>
                      <span role="cell" className={`finance-tx-amount finance-tx-cell-right${tx.amount < 0 ? " finance-amount-neg" : " finance-amount-pos"}`}>
                        {tx.amount > 0 ? "+" : ""}{formatAmount(tx.amount, currency, locale)}
                      </span>
                      <span role="cell" className={`finance-tx-running finance-tx-cell-right${running < 0 ? " finance-balance-negative" : ""}`}>
                        {formatAmount(running, currency, locale)}
                      </span>
                      <span role="cell" className="finance-tx-actions">
                        {canWrite || (tx.receipt_count ?? 0) > 0 ? (
                          <ReceiptCountButton count={tx.receipt_count ?? 0} description={tx.description} onClick={() => setReceiptTx(tx)} />
                        ) : null}
                        {lockedText ? (
                          // Gesperrt (Busse/abgeschlossenes Protokoll/Geschäftsjahr): Grund als Tooltip, per Klick/Tippen als Hinweis
                          <>
                            <button
                              type="button"
                              className="button-icon-soft-sm finance-tx-lock"
                              title={lockedText}
                              aria-label={`${t("locked.label")}: ${lockedText}`}
                              onClick={() => showToast(lockedText, "info")}
                            >
                              <ActionIcon name="lock" />
                            </button>
                            {canWrite && (tx.locked_reason === "fiscal_year_closed" || tx.locked_reason === "protocol_finalized") && !tx.reversal_of_id && !tx.reversed_by_id ? (
                              <button
                                type="button"
                                className="button-icon-soft-sm"
                                title={t("reversal.action")}
                                aria-label={t("reversal.actionFor", { description: tx.description })}
                                onClick={() => void reverseTx(tx)}
                              >
                                <ActionIcon name="reverse" />
                              </button>
                            ) : null}
                            {canWrite && tx.locked_reason === "transfer_leg" && !tx.reversal_of_id && !tx.reversed_by_id ? (
                              // Buchübergreifende Umbuchung stornieren: beide Beine über die transfer_group
                              <button
                                type="button"
                                className="button-icon-soft-sm"
                                title={t("transfer.reverseAction")}
                                aria-label={t("transfer.reverseActionFor", { description: tx.description })}
                                onClick={() => void reverseTransfer(tx)}
                              >
                                <ActionIcon name="reverse" />
                              </button>
                            ) : null}
                            {canWrite && tx.locked_reason === "reversal" ? (
                              // Storno im offenen Jahr rückgängig machen: die Gegenbuchung löschen
                              <button type="button" className="button-icon-soft-sm button-icon-soft-danger" onClick={() => void deleteTx(tx)} title={t("reversal.undo")} aria-label={t("reversal.undo")}><ActionIcon name="delete" /></button>
                            ) : null}
                          </>
                        ) : (
                          <>
                            {canWrite && <button type="button" className="button-icon-soft-sm" onClick={() => startEditTx(tx)} title={tCommon("edit")} aria-label={tCommon("edit")}><ActionIcon name="edit" /></button>}
                            {canWrite && <button type="button" className="button-icon-soft-sm button-icon-soft-danger" onClick={() => void deleteTx(tx)} title={tCommon("delete")} aria-label={tCommon("delete")}><ActionIcon name="delete" /></button>}
                          </>
                        )}
                      </span>
                    </div>
                  );
                })}
              </div>
            )}

            {hasMoreTx && (
              <div className="load-more-row" ref={loadMoreTxSentinelRef}>
                {isLoadingMoreTx ? (
                  <span className="muted">{t("loadingMore")}</span>
                ) : (
                  <button type="button" className="button-secondary button-ghost" onClick={() => void loadMoreTx()}>
                    {t("loadMore", { count: transactions.length })}
                  </button>
                )}
              </div>
            )}
          </>
        )}
        {receiptTx && receiptsModule ? (
          <receiptsModule.ReceiptsDialog
            transactionId={receiptTx.id}
            description={receiptTx.description}
            canWrite={canWrite}
            onClose={() => setReceiptTx(null)}
            onCountChange={(count) => setReceiptCount(receiptTx.id, count)}
          />
        ) : null}
      </main>
    </div>
    {showTransfer && (
      <TransferModal
        books={books}
        onClose={() => setShowTransfer(false)}
        onDone={async () => {
          setShowTransfer(false);
          if (selected) await Promise.all([reloadFirstPage(selected.id), refreshAccounts(selected.id)]);
        }}
      />
    )}
    {reasonDialog}
    </div>
  );
}

/** Auswahl-Eintrag für den Termin einer Buchung; ein nicht sichtbarer Termin nur mit Hinweistext. */
function txEventOption(tx: FinanceTransaction, hiddenLabel: string): FinanceEventOption | null {
  if (!tx.event_id) return null;
  return { id: tx.event_id, title: tx.event_title ?? hiddenLabel, event_date: tx.event_title ? tx.event_date ?? "" : "", event_end_date: null, is_cancelled: false };
}

/** Auswahl-Eintrag für das Projekt einer Buchung; ein nicht sichtbares Projekt nur mit Hinweistext. */
function txProjectOption(tx: FinanceTransaction, hiddenLabel: string): FinanceProjectOption | null {
  if (!tx.project_id) return null;
  return { id: tx.project_id, number: tx.project_title ? tx.project_number ?? 0 : 0, title: tx.project_title ?? hiddenLabel, status: "active" };
}

/** Auswahl-Eintrag für das Aufgabenpaket einer Buchung; ein nicht sichtbares Paket nur mit Hinweistext. */
function txTaskPackageOption(tx: FinanceTransaction, hiddenLabel: string): FinanceTaskPackageOption | null {
  if (!tx.task_package_id) return null;
  return { id: tx.task_package_id, name: tx.task_package_name ?? hiddenLabel, is_active: true };
}

function today(): string {
  const date = new Date();
  return `${date.getFullYear()}-${String(date.getMonth() + 1).padStart(2, "0")}-${String(date.getDate()).padStart(2, "0")}`;
}

// Wie im Design «Kasse und Bussen v2» überall «CHF 15.50» (Währung vorne).
function formatAmount(amount: number, currency: string, locale: string, currencyFirst = true): string {
  return formatMoney(amount, currency, locale, { currencyFirst });
}
