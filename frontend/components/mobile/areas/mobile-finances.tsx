"use client";

import { parseAmountInput } from "@/lib/utils/amount";
import { useCallback, useEffect, useMemo, useRef, useState } from "react";
import { useLocale, useTranslations } from "next-intl";

import { fetchAllPages, useAllPages } from "@/components/mobile/mobile-data";
import { MobileIcon } from "@/components/mobile/mobile-icons";
import { useOpenMore } from "@/components/mobile/mobile-shell";
import {
  MobileAvatar,
  MobileChip,
  MobileChipRow,
  MobileEmpty,
  MobileFab,
  MobileListRow,
  MobileSegmented,
  MobileStat,
  MobileSubHeader,
} from "@/components/mobile/mobile-ui";
import { dateParts, todayIso } from "@/components/mobile/mobile-utils";
import { FineCreateModal } from "@/components/finances/fine-create-modal";
import { DateInput } from "@/components/ui/date-input";
import { Modal } from "@/components/ui/modal";
import { SearchInput } from "@/components/ui/search-input";
import { StatusBanner } from "@/components/ui/status-banner";
import { financeErrorMessage, isStaleVersion, lockedReasonText } from "@/components/finances/finance-errors";
import { useFinesEnabled } from "@/lib/fines";
import { categoriesFor, categoryLabel } from "@/components/finances/ledger-labels";
import { SearchableSelect } from "@/components/ui/searchable-select";
import { EventPicker } from "@/components/finances/booking-event-select";
// Belegablage (1.16): erst beim Öffnen von Erfassen/Dialog laden (Bundle-Budget /finances)
import { loadReceipts, useReceiptsModule } from "@/components/finances/receipts-lazy";
import { useReasonDialog } from "@/components/ui/reason-dialog";
import { fineTotalsByCurrency, formatFineTotals } from "@/lib/utils/fine-stats";
import { appCalendarDate, formatMoney } from "@/lib/utils/format";
import { useConfirm } from "@/contexts/confirm-context";
import { restoreFine, useFineDelete } from "@/components/finances/fine-delete";
import { useToast } from "@/contexts/toast-context";
import { browserApiFetch } from "@/lib/api/client";
import { fineTypeLabels } from "@/lib/constants/fine-types";
import type { AttendanceFineListItem, FinanceAccount, FinanceEventOption, FinanceTransaction, FiscalYear, LedgerCategory, TodoFineListItem } from "@/types/api";

// Immer mit der UI-Sprache formatieren (fr-CH «1 234,50», de-CH «1’234.50»), wie die Desktop-Kasse.
function money(amount: number, currency: string | null | undefined, locale: string) {
  return formatMoney(amount, currency ?? "", locale, { currencyFirst: true });
}

// ── Finanzen ────────────────────────────────────────────────────────────

type TxFilter = "all" | "income" | "expense" | "year";

export function MobileFinances({ initialAccounts, currency, canWrite, readOnly = false }: { initialAccounts: FinanceAccount[]; currency: string; canWrite: boolean; readOnly?: boolean }) {
  const t = useTranslations("finances");
  const tMobile = useTranslations("mobile");
  const locale = useLocale();
  const openMore = useOpenMore();
  const confirm = useConfirm();
  const showToast = useToast();
  // Bussen ein-/ausschaltbar (1.15): Buchungen aus Bussen bleiben, nur ohne Bussen-Kontext
  const showsFines = useFinesEnabled();
  const [accounts, setAccounts] = useState(initialAccounts);
  const [selectedId, setSelectedId] = useState<string | null>(initialAccounts[0]?.id ?? null);
  const [transactions, setTransactions] = useState<FinanceTransaction[]>([]);
  const [filter, setFilter] = useState<TxFilter>("all");
  const [txSheet, setTxSheet] = useState<FinanceTransaction | "new" | null>(null);
  // Belege einer Buchung (1.16): gesperrte Buchungen bzw. nur lesend
  const [receiptTx, setReceiptTx] = useState<FinanceTransaction | null>(null);
  const receiptsModule = useReceiptsModule(receiptTx !== null);
  const [accountSheet, setAccountSheet] = useState<FinanceAccount | "new" | null>(null);
  const selected = accounts.find((account) => account.id === selectedId) ?? null;
  // Kategorien (Hauptbuch 1.13) wie in der Desktop-Kasse; Storno gesperrter Buchungen mit Begründung
  const [categories, setCategories] = useState<LedgerCategory[]>([]);
  const { requestReason, dialog: reasonDialog } = useReasonDialog();

  // «Dieses Jahr» = laufendes Geschäftsjahr; ohne Geschäftsjahre das Kalenderjahr
  const [currentFiscalYear, setCurrentFiscalYear] = useState<FiscalYear | null>(null);

  useEffect(() => {
    browserApiFetch<LedgerCategory[]>("/api/finance/categories")
      .then((data) => setCategories(data ?? []))
      .catch(() => setCategories([]));
    browserApiFetch<FiscalYear[]>("/api/finance/fiscal-years")
      .then((data) => setCurrentFiscalYear((data ?? []).find((year) => year.is_current) ?? null))
      .catch(() => setCurrentFiscalYear(null));
  }, []);

  // Nur die zuletzt gestartete Ladung darf die Liste setzen: beim schnellen Kontowechsel kam die
  // (laengere, mehrseitige) Antwort des vorigen Kontos sonst nach der des neuen an und zeigte
  // dessen Buchungen unter dem gewaehlten Konto (Audit MAIN-FE-005).
  const loadRequestRef = useRef(0);
  const [loadError, setLoadError] = useState<unknown>(null);
  const loadTransactions = useCallback(async (accountId: string) => {
    const requestId = ++loadRequestRef.current;
    const isCurrent = () => requestId === loadRequestRef.current;
    try {
      const list: FinanceTransaction[] = [];
      for (let page = 0; page < 20; page += 1) {
        const batch = (await browserApiFetch<FinanceTransaction[]>(`/api/finance/accounts/${accountId}/transactions?skip=${list.length}&limit=200`)) ?? [];
        if (!isCurrent()) return;
        list.push(...batch);
        if (batch.length < 200) break;
      }
      setTransactions(list);
      setLoadError(null);
    } catch (error) {
      if (!isCurrent()) return;
      setTransactions([]);
      setLoadError(error);
    }
  }, []);

  // Ladefehler als Toast (eigener Effekt, damit loadTransactions stabil bleibt)
  useEffect(() => {
    if (loadError) showToast(financeErrorMessage(loadError, t, "loadTxFailed"), "error");
  }, [loadError, showToast, t]);

  const refreshAccounts = useCallback(async () => {
    const list = (await browserApiFetch<FinanceAccount[]>("/api/finance/accounts")) ?? [];
    setAccounts(list);
    return list;
  }, []);

  useEffect(() => {
    if (selectedId) {
      void loadTransactions(selectedId);
    } else {
      loadRequestRef.current += 1;
      setTransactions([]);
    }
  }, [selectedId, loadTransactions]);

  const groups = useMemo(() => {
    const year = String(new Date().getFullYear());
    const inYear = (date: string) =>
      currentFiscalYear ? currentFiscalYear.start_date <= date && date <= currentFiscalYear.end_date : date.startsWith(year);
    const filtered = transactions.filter((tx) =>
      filter === "income" ? Math.sign(tx.amount) === 1 : filter === "expense" ? Math.sign(tx.amount) === -1 : filter === "year" ? inYear(tx.transaction_date) : true
    );
    const result: { key: string; label: string; items: FinanceTransaction[] }[] = [];
    filtered.forEach((tx) => {
      const key = tx.transaction_date.slice(0, 7);
      let group = result[result.length - 1];
      if (!group || group.key !== key) {
        group = { key, label: dateParts.monthYear(tx.transaction_date, locale), items: [] };
        result.push(group);
      }
      group.items.push(tx);
    });
    return result;
  }, [transactions, filter, locale, currentFiscalYear]);

  async function afterChange() {
    if (selectedId) await Promise.all([loadTransactions(selectedId), refreshAccounts()]);
  }

  /** Storno statt Löschen (abgeschlossenes Jahr/Protokoll): Gegenbuchung im offenen Jahr. */
  function canReverse(tx: FinanceTransaction): boolean {
    return canWrite && (tx.locked_reason === "fiscal_year_closed" || tx.locked_reason === "protocol_finalized") && !tx.reversal_of_id && !tx.reversed_by_id;
  }

  async function reverseTx(tx: FinanceTransaction) {
    const reason = await requestReason({
      title: t("reversal.title"),
      description: t("reversal.description", { amount: money(tx.amount, selected?.currency_label, locale), description: tx.description }),
      confirmLabel: t("reversal.confirm"),
      help: t("reversal.help"),
    });
    if (!reason) return;
    try {
      await browserApiFetch<FinanceTransaction>(`/api/finance/transactions/${tx.id}/reverse`, { method: "POST", body: JSON.stringify({ reason }) });
      await afterChange();
      showToast(t("reversal.done"), "success");
    } catch (error) {
      showToast(financeErrorMessage(error, t, "reversal.failed"), "error");
    }
  }

  async function deleteAccount(account: FinanceAccount) {
    if (!(await confirm({ message: t("deleteAccountConfirm", { name: account.name }), tone: "danger", confirmLabel: tMobile("common.delete") }))) return;
    try {
      await browserApiFetch(`/api/finance/accounts/${account.id}`, { method: "DELETE" });
      const list = await refreshAccounts();
      setSelectedId(list[0]?.id ?? null);
      setAccountSheet(null);
      showToast(t("accountDeleted"), "success");
    } catch (error) {
      showToast(financeErrorMessage(error, t, "deleteAccountFailed"), "error");
    }
  }

  return (
    <div className="mobile-page mobile-page-list">
      <MobileSubHeader
        title={t("pageTitle")}
        subtitle={t("pageDescription")}
        backLabel={tMobile("tabs.more")}
        onBack={openMore}
        actions={
          canWrite ? (
            <button type="button" className="mobile-icon-button" aria-label={t("createAccount")} onClick={() => setAccountSheet("new")}>
              <MobileIcon name="plus" />
            </button>
          ) : undefined
        }
      />
      {readOnly ? (
        <div className="mobile-section">
          <StatusBanner tone="info" message={t("readOnlyBanner")} />
        </div>
      ) : null}
      {accounts.length === 0 ? (
        <MobileEmpty title={t("emptyTitle")} hint={canWrite ? t("addTransactionFirstHint") : t("emptyDescription")} />
      ) : (
        <>
          <div className="mobile-section">
            <div className="mobile-hscroll">
              {accounts.map((account) => (
                <button
                  key={account.id}
                  type="button"
                  className={`mobile-account-card${account.id === selectedId ? " mobile-account-card-active" : ""}`}
                  onClick={() => (account.id === selectedId && canWrite ? setAccountSheet(account) : setSelectedId(account.id))}
                >
                  <span className="mobile-eyebrow">{account.name}</span>
                  <span className={`mobile-stat-value${account.balance < 0 ? " mobile-amount-neg" : ""}`}>{money(account.balance, account.currency_label, locale)}</span>
                  <span className="mobile-muted-sm">
                    {showsFines && Math.sign(account.provisional_balance) === 1
                      ? t("kasse.accountOpen", { amount: money(account.provisional_balance, account.currency_label, locale) })
                      : t("transactionCount", { count: account.transaction_count })}
                  </span>
                </button>
              ))}
            </div>
          </div>
          <MobileChipRow>
            {(["all", "income", "expense", "year"] as TxFilter[]).map((value) => (
              <MobileChip key={value} active={filter === value} onClick={() => setFilter(value)}>
                {value === "all" ? t("filterAll") : value === "income" ? t("income") : value === "expense" ? t("expense") : tMobile("finances.thisYear")}
              </MobileChip>
            ))}
          </MobileChipRow>
          {groups.map((group) => (
            <section key={group.key} className="mobile-list-group">
              <div className="mobile-list-group-header">
                <span className="mobile-list-group-title">{group.label}</span>
              </div>
              <div className="mobile-card mobile-list-card">
                {group.items.map((tx) => {
                  // Gesperrte Buchung (Busse/abgeschlossenes Protokoll): Grund anzeigen statt Bearbeiten anbieten
                  const lockedText = lockedReasonText(tx, t, showsFines);
                  const category = tx.category_id ? categories.find((item) => item.id === tx.category_id) : undefined;
                  const receiptCount = tx.receipt_count ?? 0;
                  const meta = [
                    dateParts.dayMonth(tx.transaction_date, locale), category ? categoryLabel(category, t) : null, tx.event_id ? (tx.event_title ?? t("events.hidden")) : null,
                    receiptCount > 0 ? t("receipts.count", { count: receiptCount }) : null, lockedText ? t("locked.label") : null,
                  ]
                    .filter(Boolean)
                    .join(" · ");
                  return (
                  <MobileListRow
                    key={tx.id}
                    onClick={
                      canReverse(tx)
                        ? () => void reverseTx(tx)
                        : lockedText
                          // Gesperrt: Belege lassen sich trotzdem ansehen bzw. ergänzen (1.16), der Grund steht im Dialog
                          ? canWrite || receiptCount > 0 ? () => setReceiptTx(tx) : () => showToast(lockedText, "info")
                          : canWrite
                            ? () => setTxSheet(tx)
                            : receiptCount > 0
                              ? () => setReceiptTx(tx)
                              : undefined
                    }
                    chevron={false}
                    label={
                      <span className="mobile-row-stack">
                        <span className="mobile-row-title">{tx.description}</span>
                        <span className="mobile-row-meta">{meta}</span>
                        {canReverse(tx) ? <span className="mobile-row-meta">{t("reversal.action")}</span> : null}
                      </span>
                    }
                    trailing={
                      <span className={`mobile-amount ${tx.amount < 0 ? "mobile-amount-neg" : "mobile-amount-pos"}`}>
                        {tx.amount > 0 ? "+ " : "− "}
                        {money(Math.abs(tx.amount), null, locale)}
                      </span>
                    }
                  />
                  );
                })}
              </div>
            </section>
          ))}
          {groups.length === 0 ? (
            <MobileEmpty
              title={
                // Konto hat Buchungen, nur der Filter trifft keine: nicht «Noch keine Buchungen» melden
                transactions.length > 0
                  ? filter === "year"
                    ? t("noTransactionsYear", { year: currentFiscalYear?.label ?? String(new Date().getFullYear()) })
                    : t("noTransactionsFilter")
                  : canWrite ? t("noTransactions") : t("noTransactionsReadOnly")
              }
            />
          ) : null}
        </>
      )}

      {canWrite && selected ? <MobileFab label={tMobile("finances.fab")} onClick={() => setTxSheet("new")} /> : null}

      {txSheet && selected ? (
        <TransactionSheet
          account={selected}
          categories={categories}
          transaction={txSheet === "new" ? null : txSheet}
          onClose={() => setTxSheet(null)}
          onSaved={async () => {
            setTxSheet(null);
            await afterChange();
          }}
        />
      ) : null}
      {receiptTx && receiptsModule ? (
        <receiptsModule.ReceiptsDialog
          transactionId={receiptTx.id}
          description={lockedReasonText(receiptTx, t, showsFines) ?? receiptTx.description}
          canWrite={canWrite}
          onClose={() => {
            setReceiptTx(null);
            void afterChange();
          }}
        />
      ) : null}
      {accountSheet ? (
        <AccountSheet
          currency={currency}
          account={accountSheet === "new" ? null : accountSheet}
          onClose={() => setAccountSheet(null)}
          onDelete={(account) => void deleteAccount(account)}
          onSaved={async (account) => {
            setAccountSheet(null);
            await refreshAccounts();
            setSelectedId(account.id);
          }}
        />
      ) : null}
      {reasonDialog}
    </div>
  );
}

function TransactionSheet({
  account,
  categories,
  transaction,
  onClose,
  onSaved,
}: {
  account: FinanceAccount;
  categories: LedgerCategory[];
  transaction: FinanceTransaction | null;
  onClose: () => void;
  onSaved: () => Promise<void>;
}) {
  const t = useTranslations("finances");
  const tMobile = useTranslations("mobile");
  const tCommon = useTranslations("common");
  const confirm = useConfirm();
  const showToast = useToast();
  const [direction, setDirection] = useState<"income" | "expense">(Math.sign(transaction?.amount ?? 0) === -1 ? "expense" : "income");
  const [amount, setAmount] = useState(transaction ? String(Math.abs(transaction.amount)) : "");
  const [description, setDescription] = useState(transaction?.description ?? "");
  const [date, setDate] = useState(transaction?.transaction_date ?? todayIso());
  const [categoryId, setCategoryId] = useState<string | null>(transaction?.category_id ?? null);
  // Termin (1.16): ein nicht sichtbarer Termin bleibt stehen und wird nur gesendet, wenn geändert
  const [event, setEvent] = useState<FinanceEventOption | null>(
    transaction?.event_id
      ? { id: transaction.event_id, title: transaction.event_title ?? t("events.hidden"), event_date: transaction.event_title ? transaction.event_date ?? "" : "", event_end_date: null, is_cancelled: false }
      : null,
  );
  const categoryOptions = categoriesFor(categories, direction, categoryId);
  const [saving, setSaving] = useState(false);
  // Belege (1.16): an einer neuen Buchung vorgemerkt (fotografieren und nach dem Speichern hochladen)
  const [pendingReceipts, setPendingReceipts] = useState<File[]>([]);
  // Felder, die die lokale Beleg-OCR zuletzt gefüllt hat (Hinweis «aus Beleg · bitte prüfen»).
  const [scanMark, setScanMark] = useState<{ amount: boolean; date: boolean; description: boolean }>({ amount: false, date: false, description: false });
  const receiptsModule = useReceiptsModule(true);
  const parsedAmount = parseAmountInput(amount);
  const parsed = parsedAmount ?? 0;
  const valid = description.trim().length > 0 && !!date && parsedAmount !== null;

  async function save() {
    if (!valid || saving) return;
    setSaving(true);
    // Kategorie passt nicht mehr zur Richtung (Einnahme ↔ Ausgabe): ohne Kategorie speichern
    const category = categoryId ? categories.find((item) => item.id === categoryId) : undefined;
    const validCategory = category && (category.kind === direction || category.kind === "clearing") ? category.id : null;
    const body = JSON.stringify({
      amount: direction === "expense" ? -parsed : parsed, description: description.trim(), transaction_date: date, category_id: validCategory,
      ...(!transaction || (event?.id ?? null) !== (transaction.event_id ?? null) ? { event_id: event?.id ?? null } : {}),
      // Versionsprüfung (E12): eine inzwischen geänderte Buchung wird nicht überschrieben
      ...(transaction ? { lock_version: transaction.lock_version } : {}),
    });
    try {
      if (transaction) await browserApiFetch(`/api/finance/transactions/${transaction.id}`, { method: "PATCH", body });
      else {
        const created = await browserApiFetch<FinanceTransaction>(`/api/finance/accounts/${account.id}/transactions`, { method: "POST", body });
        if (created?.id && pendingReceipts.length > 0) {
          try {
            const { rejectionMessages, uploadReceipts } = await loadReceipts();
            const result = await uploadReceipts(created.id, pendingReceipts);
            for (const message of rejectionMessages(result.rejected, t)) showToast(message, "error");
          } catch (error) {
            showToast(financeErrorMessage(error, t, "receipts.savedWithoutReceipts"), "error");
          }
        }
      }
      await onSaved();
      showToast(t("txSaved"), "success");
    } catch (error) {
      showToast(
        financeErrorMessage(error, t, "saveTxFailed"),
        "error",
        isStaleVersion(error) ? { action: { label: tCommon("reload"), onClick: () => void onSaved() } } : undefined,
      );
    } finally {
      setSaving(false);
    }
  }

  async function remove() {
    if (!transaction || !(await confirm({ message: t("deleteTxConfirm"), tone: "danger", confirmLabel: tMobile("common.delete") }))) return;
    try {
      await browserApiFetch(`/api/finance/transactions/${transaction.id}`, { method: "DELETE" });
      await onSaved();
      showToast(t("txDeleted"), "success");
    } catch (error) {
      showToast(financeErrorMessage(error, t, "deleteTxFailed"), "error");
    }
  }

  return (
    <Modal
      open
      size="sheet"
      title={transaction ? t("editTransactionTitle") : t("newTransactionTitle")}
      description={account.name}
      onClose={onClose}
      className="mobile-sheet"
      footer={
        <div className="modal-actions mobile-sheet-footer">
          {transaction ? (
            <button type="button" className="button-danger" onClick={() => void remove()}>
              {tMobile("common.delete")}
            </button>
          ) : (
            <button type="button" className="button-ghost" onClick={onClose}>
              {tMobile("common.cancel")}
            </button>
          )}
          <button type="button" className="button-primary" data-modal-save disabled={!valid || saving} onClick={() => void save()}>
            {transaction ? t("update") : tMobile("finances.add")}
          </button>
        </div>
      }
    >
      <div className="grid mobile-sheet-body">
        <MobileSegmented<"income" | "expense">
          ariaLabel={t("amountLabel")}
          value={direction}
          onChange={setDirection}
          options={[
            { value: "income", label: t("income") },
            { value: "expense", label: t("expense") },
          ]}
        />
        <label className={`field-stack${scanMark.amount ? " finance-scan-marked" : ""}`}>
          <span className="field-label">{t("amountWithCurrencyLabel", { currency: account.currency_label })}</span>
          <input className="mobile-amount-input" inputMode="decimal" value={amount} onChange={(event) => { setAmount(event.target.value); setScanMark((m) => (m.amount ? { ...m, amount: false } : m)); }} placeholder="0.00" />
          {scanMark.amount ? <span className="field-help finance-scan-mark">{t("receipts.scan.fieldMark")}</span> : null}
        </label>
        <label className={`field-stack${scanMark.description ? " finance-scan-marked" : ""}`}>
          <span className="field-label">{t("txDescriptionLabel")}</span>
          <input value={description} onChange={(event) => { setDescription(event.target.value); setScanMark((m) => (m.description ? { ...m, description: false } : m)); }} placeholder={t("txDescriptionPlaceholder")} />
          {scanMark.description ? <span className="field-help finance-scan-mark">{t("receipts.scan.fieldMark")}</span> : null}
        </label>
        <label className={`field-stack${scanMark.date ? " finance-scan-marked" : ""}`}>
          <span className="field-label">{t("dateLabel")}</span>
          <DateInput value={date} onChange={(value) => { setDate(value); setScanMark((m) => (m.date ? { ...m, date: false } : m)); }} />
          {scanMark.date ? <span className="field-help finance-scan-mark">{t("receipts.scan.fieldMark")}</span> : null}
        </label>
        {categories.length > 0 ? (
          <div className="field-stack">
            <span className="field-label" id="mobile-tx-category-label">{t("categories.fieldLabel")}</span>
            <SearchableSelect
              options={categoryOptions}
              getId={(category) => category.id}
              getLabel={(category) => categoryLabel(category, t)}
              value={categoryOptions.some((category) => category.id === categoryId) ? categoryId : null}
              onChange={(category) => setCategoryId(category?.id ?? null)}
              nullLabel={direction === "income" ? t("categories.noneIncome") : t("categories.noneExpense")}
              placeholder={direction === "income" ? t("categories.noneIncome") : t("categories.noneExpense")}
              triggerProps={{ "aria-labelledby": "mobile-tx-category-label" }}
            />
          </div>
        ) : null}
        <div className="field-stack">
          <span className="field-label" id="mobile-tx-event-label">{t("events.fieldLabel")}</span>
          <EventPicker value={event?.id ?? null} selected={event} onChange={setEvent} nullLabel={t("events.none")} labelledBy="mobile-tx-event-label" />
        </div>
        {!receiptsModule ? null : transaction ? (
          <div className="field-stack">
            <span className="field-label">{t("receipts.title")}</span>
            <receiptsModule.ReceiptList transactionId={transaction.id} canWrite />
          </div>
        ) : (
          <div className="field-stack">
            <receiptsModule.PendingReceipts files={pendingReceipts} onChange={setPendingReceipts} disabled={saving} />
            <receiptsModule.ReceiptScanButton
              file={receiptsModule.scannableReceipt(pendingReceipts)}
              disabled={saving}
              onApply={(result) => {
                // Vorschläge der lokalen Beleg-OCR: nur leere Felder füllen, nichts überschreiben.
                const fillAmount = result.amount_rappen !== null && amount.trim() === "";
                // Datum nur übernehmen, solange es noch der Vorgabe (heute) entspricht – eine bewusste Eingabe bleibt.
                const fillDate = Boolean(result.date) && date === todayIso();
                const fillDesc = Boolean(result.vendor) && description.trim() === "";
                if (fillAmount && result.amount_rappen !== null) setAmount((result.amount_rappen / 100).toFixed(2));
                if (fillDate && result.date) setDate(result.date);
                if (fillDesc && result.vendor) setDescription(result.vendor.slice(0, 200));
                setScanMark({ amount: fillAmount, date: fillDate, description: fillDesc });
              }}
            />
          </div>
        )}
      </div>
    </Modal>
  );
}

function AccountSheet({
  currency,
  account,
  onClose,
  onSaved,
  onDelete,
}: {
  currency: string;
  account: FinanceAccount | null;
  onClose: () => void;
  onSaved: (account: FinanceAccount) => Promise<void>;
  onDelete: (account: FinanceAccount) => void;
}) {
  const t = useTranslations("finances");
  const tMobile = useTranslations("mobile");
  const showToast = useToast();
  const [name, setName] = useState(account?.name ?? "");
  const [description, setDescription] = useState(account?.description ?? "");
  const [saving, setSaving] = useState(false);
  const valid = name.trim().length > 0;

  async function save() {
    if (!valid || saving) return;
    setSaving(true);
    const body = JSON.stringify({ name: name.trim(), description: description.trim() || null });
    try {
      const saved = account
        ? await browserApiFetch<FinanceAccount>(`/api/finance/accounts/${account.id}`, { method: "PATCH", body })
        : await browserApiFetch<FinanceAccount>("/api/finance/accounts", { method: "POST", body });
      await onSaved(saved);
      showToast(t("accountSaved"), "success");
    } catch (error) {
      showToast(financeErrorMessage(error, t, "saveAccountFailed"), "error");
    } finally {
      setSaving(false);
    }
  }

  return (
    <Modal
      open
      size="sheet"
      title={account ? t("editAccountTitle") : t("newAccountTitle")}
      description={t("accountModalDescription")}
      onClose={onClose}
      className="mobile-sheet"
      footer={
        <div className="modal-actions mobile-sheet-footer">
          {account ? (
            <button type="button" className="button-danger" onClick={() => onDelete(account)}>
              {tMobile("common.delete")}
            </button>
          ) : (
            <button type="button" className="button-ghost" onClick={onClose}>
              {tMobile("common.cancel")}
            </button>
          )}
          <button type="button" className="button-primary" data-modal-save disabled={!valid || saving} onClick={() => void save()}>
            {tMobile("common.save")}
          </button>
        </div>
      }
    >
      <div className="grid mobile-sheet-body">
        <label className="field-stack">
          <span className="field-label">{t("nameLabel")}</span>
          <input value={name} onChange={(event) => setName(event.target.value)} placeholder={t("namePlaceholder")} />
        </label>
        <div className="field-stack">
          <span className="field-label">{t("currencyLabel")}</span>
          <span className="field-help">{account && account.currency_label !== currency ? account.currency_label : t("currencyFromSettings", { currency })}</span>
        </div>
        <label className="field-stack">
          <span className="field-label">{t("descriptionLabel")}</span>
          <input value={description} onChange={(event) => setDescription(event.target.value)} placeholder={t("descriptionPlaceholder")} />
        </label>
        <p className="mobile-desktop-hint-text">{t("emptyHint")}</p>
      </div>
    </Modal>
  );
}

// ── Bussen ──────────────────────────────────────────────────────────────

type FineFilter = "pending" | "collected" | "deleted" | "all";

export function MobileFines({
  initialFines,
  initialTodoFines = null,
  todoFinesWritable = true,
  accounts,
  canWrite,
  canRefund = false,
  ownOnly,
}: {
  initialFines: AttendanceFineListItem[];
  /** Pendenzen-Bussen in derselben Liste (Feature todo_fines); null = nicht gebucht. */
  initialTodoFines?: TodoFineListItem[] | null;
  todoFinesWritable?: boolean;
  accounts: FinanceAccount[];
  canWrite: boolean;
  /** Zusätzlich finances.manage: einkassierte Busse zurückerstatten (1.13). */
  canRefund?: boolean;
  ownOnly: boolean;
}) {
  const t = useTranslations("finances");
  const tMobile = useTranslations("mobile");
  const fineTypeLabel = useMemo(() => fineTypeLabels(t), [t]);
  const locale = useLocale();
  const openMore = useOpenMore();
  const showToast = useToast();
  const { requestDelete, dialog: deleteDialog } = useFineDelete();
  const { requestReason, dialog: refundDialog } = useReasonDialog();
  const [fines, setFines] = useAllPages<AttendanceFineListItem>("/api/fines", initialFines);
  const [filter, setFilter] = useState<FineFilter>("pending");
  const [search, setSearch] = useState("");
  const [openId, setOpenId] = useState<string | null>(null);
  const [creating, setCreating] = useState(false);
  const [todoFines, setTodoFines] = useState<TodoFineListItem[]>(initialTodoFines ?? []);
  const [openTodoKey, setOpenTodoKey] = useState<string | null>(null);
  const accountName = (id: string) => accounts.find((account) => account.id === id)?.name ?? t("unknownAccount");
  // Laufende und strittige Pendenzen-Bussen zählen wie offene Bussen
  // Zurückerstattet (1.13) zählt wie erlassen: erledigt ohne Geld
  const todoBucket = (fine: TodoFineListItem) =>
    fine.status === "collected" || fine.status === "deleted" ? fine.status : fine.status === "refunded" ? "deleted" : "pending";
  const todoKey = (fine: TodoFineListItem, index: number) => fine.id ?? `${fine.todo_id}-${fine.participant_id}-${index}`;
  const visibleTodo = useMemo(() => {
    const needle = search.trim().toLowerCase();
    return todoFines
      .map((fine, index) => ({ fine, key: todoKey(fine, index) }))
      .filter(({ fine }) => filter === "all" || todoBucket(fine) === filter)
      .filter(({ fine }) => !needle || `${fine.participant_name ?? ""} ${fine.task}`.toLowerCase().includes(needle));
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [todoFines, filter, search]);
  const openTodo = visibleTodo.find((item) => item.key === openTodoKey)?.fine ?? null;

  async function actTodo(fine: TodoFineListItem, action: "collect" | "reopen") {
    if (!fine.id) return;
    try {
      const updated = await browserApiFetch<TodoFineListItem>(`/api/todo-fines/${fine.id}/${action}`, { method: "POST" });
      setTodoFines((list) => list.map((item) => (item.id === updated.id ? updated : item)));
      setOpenTodoKey(null);
    } catch (error) {
      showToast(financeErrorMessage(error, t, "todoFines.actionFailed"), "error");
    }
  }

  const visible = useMemo(() => {
    const needle = search.trim().toLowerCase();
    return fines
      .filter((fine) => (filter === "all" ? true : fine.status === filter))
      .filter((fine) => !needle || `${fine.participant_name_snapshot} ${fine.protocol_number ?? ""}`.toLowerCase().includes(needle))
      .sort((a, b) => (b.protocol_date ?? "").localeCompare(a.protocol_date ?? ""));
  }, [fines, filter, search]);
  const pending = fines.filter((fine) => fine.status === "pending");
  // Je Währung getrennt (Konten können verschiedene Währungsbezeichnungen haben)
  const pendingTotals = fineTotalsByCurrency(pending.map((fine) => ({ count: 1, amount: fine.amount, currency: fine.currency_label ?? "CHF" })));
  const pendingPeople = new Set(pending.map((fine) => fine.participant_id ?? fine.participant_name_snapshot)).size;
  const openFine = fines.find((fine) => fine.id === openId) ?? null;

  function replace(updated: AttendanceFineListItem) {
    setFines((list) => list.map((fine) => (fine.id === updated.id ? { ...fine, ...updated } : fine)));
  }

  async function collect(fine: AttendanceFineListItem) {
    try {
      const updated = await browserApiFetch<AttendanceFineListItem>(`/api/fines/${fine.id}/collect`, { method: "POST" });
      replace(updated);
      setOpenId(null);
      showToast(tMobile("fines.collected", { name: fine.participant_name_snapshot }), "success", {
        action: { label: t("reopen"), onClick: () => void reopen(fine) },
      });
    } catch (error) {
      showToast(financeErrorMessage(error, t, "collectFailed"), "error");
    }
  }

  /** Busse zurückerstatten (1.13): Begründung Pflicht, Gegenbuchung im offenen Jahr, endgültig. */
  async function refund(kind: "attendance" | "todo", id: string, name: string, amount: number, currency: string | null) {
    const reason = await requestReason({
      title: t("kasse.refund.title", { name }),
      description: t("kasse.refund.description", { amount: money(amount, currency, locale) }),
      confirmLabel: t("kasse.action.refund"),
      tone: "danger",
    });
    if (!reason) return;
    try {
      if (kind === "attendance") {
        replace(await browserApiFetch<AttendanceFineListItem>(`/api/fines/${id}/refund`, { method: "POST", body: JSON.stringify({ reason }) }));
        setOpenId(null);
      } else {
        const updated = await browserApiFetch<TodoFineListItem>(`/api/todo-fines/${id}/refund`, { method: "POST", body: JSON.stringify({ reason }) });
        setTodoFines((list) => list.map((item) => (item.id === updated.id ? updated : item)));
        setOpenTodoKey(null);
      }
      showToast(t("kasse.toast.refunded", { name }), "success");
    } catch (error) {
      showToast(financeErrorMessage(error, t, "kasse.refund.failed"), "error");
    }
  }

  async function reopen(fine: AttendanceFineListItem) {
    try {
      replace(await browserApiFetch<AttendanceFineListItem>(`/api/fines/${fine.id}/reopen`, { method: "POST" }));
    } catch (error) {
      showToast(financeErrorMessage(error, t, "reopenFailed"), "error");
    }
  }

  async function remove(fine: AttendanceFineListItem) {
    setOpenId(null);
    const outcome = await requestDelete(fine);
    if (outcome === "hard") setFines((list) => list.filter((item) => item.id !== fine.id));
    else if (outcome === "soft") await reload();
  }

  async function restore(fine: AttendanceFineListItem) {
    try {
      replace({ ...fine, ...(await restoreFine(fine.id)) });
    } catch (error) {
      showToast(financeErrorMessage(error, t, "restoreFineFailed"), "error");
    }
  }

  // Alle Seiten neu laden (das Backend erlaubt höchstens limit=200 je Seite; limit=500 ergab 422)
  async function reload() {
    try {
      setFines(await fetchAllPages<AttendanceFineListItem>("/api/fines"));
    } catch (error) {
      showToast(financeErrorMessage(error, t, "reloadFailed"), "error");
    }
  }

  return (
    <div className="mobile-page mobile-page-list">
      <MobileSubHeader title={t("finesPageTitle")} subtitle={ownOnly ? t("ownOnlyDescription") : t("allDescription")} backLabel={tMobile("tabs.more")} onBack={openMore} />
      <div className="mobile-section">
        <MobileSegmented<FineFilter>
          ariaLabel={t("colStatus")}
          value={filter}
          onChange={setFilter}
          options={[
            { value: "pending", label: t("filterPending") },
            { value: "collected", label: t("filterCollected") },
            ...(fines.some((fine) => fine.status === "deleted") ? [{ value: "deleted" as const, label: t("filterDeleted") }] : []),
            { value: "all", label: t("filterAll") },
          ]}
        />
        <MobileStat
          label={t("filterPending")}
          value={formatFineTotals(pendingTotals, (amount) => formatMoney(amount, "", locale))}
          sub={tMobile("dashboard.finePeople", { count: pendingPeople })}
        />
        <SearchInput value={search} onChange={setSearch} placeholder={t("finesSearchPlaceholder")} />
      </div>
      {visible.length > 0 || visibleTodo.length > 0 ? (
        <div className="mobile-section">
          <div className="mobile-card mobile-list-card">
            {visible.map((fine) => (
              <MobileListRow
                key={fine.id}
                onClick={() => setOpenId(fine.id)}
                leading={<MobileAvatar name={fine.participant_name_snapshot} size="sm" />}
                label={
                  <span className="mobile-row-stack">
                    <span className="mobile-row-title">{fine.participant_name_snapshot}</span>
                    <span className="mobile-row-meta">
                      {[fineTypeLabel[fine.fine_type] ?? fine.fine_type, fine.protocol_number].filter(Boolean).join(" · ")}
                    </span>
                    {filter === "all" ? (
                      <span className="mobile-row-pills">
                        <span className={fine.status === "pending" ? "mobile-overdue-pill" : "mobile-cycle-pill"}>
                          {fine.status === "collected" ? t("statusCollected") : fine.status === "deleted" ? t("statusDeleted") : fine.status === "refunded" ? t("statusRefunded") : t("statusPending")}
                        </span>
                      </span>
                    ) : null}
                  </span>
                }
                trailing={<span className="mobile-amount">{money(fine.amount, null, locale)}</span>}
              />
            ))}
            {visibleTodo.map(({ fine, key }) => (
              <MobileListRow
                key={`pending-fine:${key}`}
                onClick={() => setOpenTodoKey(key)}
                leading={<MobileAvatar name={fine.participant_name ?? "?"} size="sm" />}
                label={
                  <span className="mobile-row-stack">
                    <span className="mobile-row-title">{fine.participant_name ?? "—"}</span>
                    <span className="mobile-row-meta">{[t("todoFineReason"), fine.task].join(" · ")}</span>
                    {fine.status !== "pending" ? (
                      <span className="mobile-row-pills">
                        <span className={fine.status === "conflict" ? "mobile-overdue-pill" : "mobile-cycle-pill"}>{t(`todoFines.status.${fine.status}`)}</span>
                      </span>
                    ) : null}
                  </span>
                }
                trailing={<span className="mobile-amount">{fine.status === "conflict" ? "—" : money(fine.amount, null, locale)}</span>}
              />
            ))}
          </div>
        </div>
      ) : (
        <MobileEmpty title={fines.length || todoFines.length ? t("emptyFines") : t("noFinesTitle")} hint={fines.length ? undefined : t("noFinesHint")} />
      )}

      {canWrite ? <MobileFab label={tMobile("fines.fab")} onClick={() => setCreating(true)} /> : null}

      {openFine ? (
        <Modal
          open
          size="sheet"
          title={openFine.participant_name_snapshot}
          description={[openFine.protocol_number, openFine.protocol_date ? dateParts.dayMonth(openFine.protocol_date, locale) : null].filter(Boolean).join(" · ")}
          onClose={() => setOpenId(null)}
          className="mobile-sheet"
          footer={
            canWrite ? (
              <div className="modal-actions mobile-sheet-footer">
                {openFine.status === "pending" ? (
                  <button type="button" className="button-danger" onClick={() => void remove(openFine)}>
                    {tMobile("common.delete")}
                  </button>
                ) : null}
                {openFine.status === "deleted" && openFine.can_restore ? (
                  <button type="button" className="button-secondary" onClick={() => void restore(openFine)}>
                    {t("restoreFine")}
                  </button>
                ) : null}
                {openFine.status === "pending" ? (
                  <button type="button" className="button-primary" onClick={() => void collect(openFine)}>
                    {t("markCollected")}
                  </button>
                ) : openFine.can_reopen ? (
                  <button type="button" className="button-secondary" onClick={() => void reopen(openFine)}>
                    {t("reopen")}
                  </button>
                ) : null}
                {canRefund && openFine.status === "collected" && openFine.can_refund ? (
                  <button
                    type="button"
                    className="button-danger"
                    onClick={() => void refund("attendance", openFine.id, openFine.participant_name_snapshot, openFine.amount, openFine.currency_label)}
                  >
                    {t("kasse.action.refund")}
                  </button>
                ) : null}
              </div>
            ) : undefined
          }
        >
          <div className="mobile-card mobile-group-card">
            <MobileListRow label={t("colReason")} value={fineTypeLabel[openFine.fine_type] ?? openFine.fine_type} />
            <MobileListRow label={t("colProtocol")} value={openFine.protocol_number ?? "—"} />
            <MobileListRow label={t("colAccount")} value={accountName(openFine.account_id)} />
            <MobileListRow label={t("amountLabel")} value={<strong>{money(openFine.amount, openFine.currency_label, locale)}</strong>} />
            <MobileListRow
              label={t("colStatus")}
              value={
                openFine.status === "collected"
                  ? `${t("statusCollected")}${openFine.collected_at ? ` · ${dateParts.dayMonth(appCalendarDate(openFine.collected_at), locale)}` : ""}`
                  : openFine.status === "deleted"
                    ? `${t("statusDeleted")}${openFine.deleted_at ? ` · ${dateParts.dayMonth(appCalendarDate(openFine.deleted_at), locale)}` : ""}`
                    : openFine.status === "refunded"
                      ? `${t("statusRefunded")}${openFine.refund_reason ? ` · ${openFine.refund_reason}` : ""}`
                      : t("statusPending")
              }
            />
            {openFine.status === "deleted" && openFine.delete_comment ? (
              <MobileListRow label={t("deleteReasonLabel")} value={openFine.delete_comment} />
            ) : null}
          </div>
        </Modal>
      ) : null}
      {openTodo ? (
        <Modal
          open
          size="sheet"
          title={openTodo.participant_name ?? "—"}
          description={openTodo.task}
          onClose={() => setOpenTodoKey(null)}
          className="mobile-sheet"
          footer={
            canWrite && todoFinesWritable && (openTodo.status === "pending" || (openTodo.status === "collected" && (openTodo.can_reopen || (canRefund && openTodo.can_refund)))) ? (
              <div className="modal-actions mobile-sheet-footer">
                {openTodo.status === "pending" ? (
                  <button type="button" className="button-primary" onClick={() => void actTodo(openTodo, "collect")}>{t("markCollected")}</button>
                ) : openTodo.can_reopen ? (
                  <button type="button" className="button-secondary" onClick={() => void actTodo(openTodo, "reopen")}>{t("reopen")}</button>
                ) : null}
                {openTodo.status === "collected" && canRefund && openTodo.can_refund && openTodo.id ? (
                  <button
                    type="button"
                    className="button-danger"
                    onClick={() => void refund("todo", openTodo.id!, openTodo.participant_name ?? "—", openTodo.amount, openTodo.currency_label)}
                  >
                    {t("kasse.action.refund")}
                  </button>
                ) : null}
              </div>
            ) : undefined
          }
        >
          <div className="mobile-card mobile-group-card">
            <MobileListRow label={t("colReason")} value={`${t("todoFineReason")} · ${t("todoFines.daysLate", { count: openTodo.days_late })}`} />
            <MobileListRow label={t("todoFines.colRule")} value={openTodo.rule_name ?? (openTodo.status === "conflict" ? openTodo.matching_rules.map((rule) => rule.name).join(", ") : t("todoFines.fixedAmount"))} />
            <MobileListRow label={t("amountLabel")} value={<strong>{openTodo.status === "conflict" ? "—" : money(openTodo.amount, openTodo.currency_label, locale)}</strong>} />
            <MobileListRow label={t("colStatus")} value={t(`todoFines.status.${openTodo.status}`)} />
            {openTodo.status === "deleted" && openTodo.delete_comment ? <MobileListRow label={t("deleteReasonLabel")} value={openTodo.delete_comment} /> : null}
            {openTodo.status === "refunded" && openTodo.refund_reason ? <MobileListRow label={t("refundReasonLabel")} value={openTodo.refund_reason} /> : null}
          </div>
        </Modal>
      ) : null}
      {deleteDialog}
      {refundDialog}
      <FineCreateModal open={creating} accounts={accounts} onClose={() => setCreating(false)} onCreated={() => void reload()} />
    </div>
  );
}
