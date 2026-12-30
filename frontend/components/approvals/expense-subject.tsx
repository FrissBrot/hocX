"use client";

import { useCallback, useEffect, useState } from "react";
import { useLocale, useTranslations } from "next-intl";

import { ExpenseDialog } from "@/components/approvals/expense-dialog";
import { categoryLabel } from "@/components/finances/ledger-labels";
import { DateInput } from "@/components/ui/date-input";
import { LoadState } from "@/components/ui/load-state";
import { SearchableSelect } from "@/components/ui/searchable-select";
import { SegmentedControl } from "@/components/ui/segmented-control";
import { StatusBanner } from "@/components/ui/status-banner";
import { useToast } from "@/contexts/toast-context";
import { ApiError, browserApiBaseUrl, browserApiFetch } from "@/lib/api/client";
import type { Approval } from "@/lib/approvals/types";
import { expenseFileUrl, fetchExpense, orderExpense, payExpense, setExpenseAccounts } from "@/lib/expenses/api";
import type { Expense } from "@/lib/expenses/types";
import { withBook } from "@/lib/finances/book";
import { loadPostingAccounts } from "@/lib/finances/posting-accounts";
import { localToday } from "@/lib/time/duration";
import { formatDate, formatRappen } from "@/lib/utils/format";
import type { FinanceAccount, LedgerAccountNode, PaymentOrderListResponse } from "@/types/api";

type PayMode = "cash" | "order";

function errorText(error: unknown, t: ReturnType<typeof useTranslations>): string {
  if (error instanceof ApiError && error.detail && typeof error.detail === "object" && "code" in error.detail) {
    const code = String((error.detail as { code: unknown }).code);
    if (t.has(`errors.${code}`)) return t(`errors.${code}`);
  }
  return error instanceof Error ? error.message : t("errors.generic");
}

/**
 * Gegenstand «Auslage» im Seitenbereich der Anfrage (Brief F2): Positionen mit Belegen, Aufwandkonto je Position (wer
 * entscheidet, vor dem Freigeben), Auszahlung an (IBAN maskiert ohne Kontaktdaten-Recht), nach der Freigabe Auszahlen
 * bar/von Hand oder über einen Zahlungsauftrag (Kasse). Die anfragende Person bearbeitet nach einer Rückfrage.
 */
export function ExpenseSubject({ approval, onSubjectVersion }: { approval: Approval; onSubjectVersion?: (version: number) => void }) {
  const t = useTranslations("expenses");
  const tf = useTranslations("finances");
  const locale = useLocale();
  const showToast = useToast();
  const [expense, setExpense] = useState<Expense | null>(null);
  const [failed, setFailed] = useState(false);
  const [accounts, setAccounts] = useState<LedgerAccountNode[]>([]);
  const [choice, setChoice] = useState<Record<string, string>>({});
  const [editing, setEditing] = useState(false);
  const [busy, setBusy] = useState(false);
  const [books, setBooks] = useState<{ id: string; name: string; is_archived?: boolean }[]>([]);

  const load = useCallback(async () => {
    if (!approval.subject_ref) return;
    setFailed(false);
    try {
      const next = await fetchExpense(approval.subject_ref);
      setExpense(next);
      setChoice(Object.fromEntries(next.lines.map((line) => [line.id, line.expense_account_id ?? ""])));
    } catch {
      setFailed(true);
    }
  }, [approval.subject_ref]);

  useEffect(() => {
    void load();
  }, [load, approval.revision, approval.status]);

  useEffect(() => {
    // Freigeben gilt nur für den gezeigten Stand (Buch, Konten): die Fassung geht mit dem Entscheid mit
    if (expense) onSubjectVersion?.(expense.lock_version);
  }, [expense, onSubjectVersion]);

  useEffect(() => {
    if (!expense?.can_set_accounts) return;
    browserApiFetch<{ id: string; name: string; is_archived?: boolean }[]>("/api/finance/books")
      .then((list) => setBooks((list ?? []).filter((b) => !b.is_archived)))
      .catch(() => setBooks([]));
  }, [expense?.can_set_accounts]);

  useEffect(() => {
    if (!expense?.can_set_accounts) return;
    loadPostingAccounts((url) => withBook(url, expense.book_id))
      .then((list) => setAccounts(list.filter((a) => !a.is_group && !a.is_archived && !a.is_money_account && a.kind === "expense")))
      .catch(() => setAccounts([]));
  }, [expense?.can_set_accounts, expense?.book_id]);

  if (!approval.subject_ref) return null;
  if (expense === null) return <LoadState failed={failed} onRetry={load} />;

  async function changeBook(bookId: string) {
    if (!expense || bookId === expense.book_id) return;
    setBusy(true);
    try {
      const next = await setExpenseAccounts(expense.id, [], bookId);
      setExpense(next);
      setChoice({});
    } catch (error) {
      showToast(errorText(error, t), "error");
    } finally {
      setBusy(false);
    }
  }

  async function saveAccounts() {
    if (!expense) return;
    setBusy(true);
    try {
      const lines = expense.lines.filter((line) => choice[line.id]).map((line) => ({ line_id: line.id, expense_account_id: choice[line.id] }));
      setExpense(await setExpenseAccounts(expense.id, lines));
      showToast(t("accountsSaved"), "success");
    } catch (error) {
      showToast(errorText(error, t), "error");
    } finally {
      setBusy(false);
    }
  }

  const accountLabel = (a: LedgerAccountNode) => `${a.number ? `${a.number} ` : ""}${categoryLabel(a, tf)}`;
  const accountsComplete = expense.lines.every((line) => line.expense_account_id);

  return (
    <section className="grid expense-subject" aria-labelledby="expense-subject-title">
      <h3 id="expense-subject-title" className="section-title">{t("subjectTitle")}</h3>
      {expense.project_title && <p className="muted">{t("projectValue", { project: expense.project_title })}</p>}
      {expense.can_set_accounts && books.length > 1 && (
        <div className="field-stack">
          <span className="field-label" id="expense-book">{t("bookLabel")}</span>
          <SearchableSelect options={books} getId={(b) => b.id} getLabel={(b) => b.name} value={expense.book_id}
            onChange={(b) => b && changeBook(b.id)} triggerProps={{ "aria-labelledby": "expense-book" }} disabled={busy} />
          <span className="field-help">{t("bookHelp")}</span>
        </div>
      )}
      <ul className="expense-lines-read">
        {expense.lines.map((line) => (
          <li key={line.id}>
            <div className="expense-line-head">
              <span>{formatDate(line.spent_on)} · {line.description}</span>
              <strong>{formatRappen(line.amount_rappen, locale)}</strong>
            </div>
            <ul className="expense-files">
              {expense.files.filter((file) => file.line_id === line.id).map((file) => (
                <li key={file.id}>
                  <a href={expenseFileUrl(browserApiBaseUrl, expense.id, file.id)} target="_blank" rel="noreferrer">{file.name}</a>
                </li>
              ))}
            </ul>
            {expense.can_set_accounts && (
              <div className="field-stack">
                <span className="field-label" id={`acc-${line.id}`}>{t("accountLabel")}</span>
                <SearchableSelect options={accounts} getId={(a) => a.id} getLabel={accountLabel} value={choice[line.id] ?? ""}
                  onChange={(a) => setChoice((current) => ({ ...current, [line.id]: a ? a.id : "" }))}
                  triggerProps={{ "aria-labelledby": `acc-${line.id}` }} />
              </div>
            )}
          </li>
        ))}
      </ul>
      <p><strong>{t("total", { amount: formatRappen(expense.total_rappen, locale) })}</strong></p>
      {expense.can_set_accounts && (
        <div className="grid">
          {!accountsComplete && <StatusBanner tone="info" message={t("accountsNeeded")} />}
          <button type="button" className="button-secondary" disabled={busy} onClick={saveAccounts}>{t("saveAccounts")}</button>
        </div>
      )}
      {expense.via_link && (
        <StatusBanner tone="warning" message={expense.via_link_issuer ? t("viaLinkBy", { name: expense.via_link_issuer }) : t("viaLink")} />
      )}
      <dl className="approvals-facts">
        <dt>{t("payoutTo")}</dt>
        <dd>{expense.payee_iban ?? t("noIban")}</dd>
        {expense.supplier_invoice_number && (
          <>
            <dt>{t("invoiceNumber")}</dt>
            <dd>{expense.supplier_invoice_number}</dd>
          </>
        )}
      </dl>
      {expense.status === "approved" && (
        <StatusBanner tone={expense.paid ? "success" : "info"} message={expense.paid ? t("paidBanner") : expense.in_payment_order ? t("inOrderBanner") : t("approvedBanner")} />
      )}
      {expense.can_pay && !expense.in_payment_order && <PayoutForm expense={expense} onDone={setExpense} />}
      {expense.can_edit && (
        <button type="button" className="button-primary" onClick={() => setEditing(true)}>{t("editAndResubmit")}</button>
      )}
      {editing && <ExpenseDialog expense={expense} canChooseProject={false} onClose={() => setEditing(false)} onSaved={load} />}
    </section>
  );
}

function PayoutForm({ expense, onDone }: { expense: Expense; onDone: (next: Expense) => void }) {
  const t = useTranslations("expenses");
  const showToast = useToast();
  const [mode, setMode] = useState<PayMode>("cash");
  const [money, setMoney] = useState<FinanceAccount[]>([]);
  const [orders, setOrders] = useState<{ id: string; title: string }[]>([]);
  const [account, setAccount] = useState("");
  const [order, setOrder] = useState("");
  const [paidOn, setPaidOn] = useState(localToday());
  const [busy, setBusy] = useState(false);

  useEffect(() => {
    browserApiFetch<FinanceAccount[]>(withBook("/api/finance/accounts", expense.book_id)).then((list) => setMoney(list ?? [])).catch(() => setMoney([]));
    browserApiFetch<PaymentOrderListResponse>(withBook("/api/finance/payment-orders", expense.book_id))
      .then((result) => setOrders((result.orders ?? []).filter((o) => o.status === "draft").map((o) => ({ id: o.id, title: o.title }))))
      .catch(() => setOrders([]));
  }, [expense.book_id]);

  async function run() {
    setBusy(true);
    try {
      onDone(mode === "cash" ? await payExpense(expense.id, { finance_account_id: account, paid_on: paidOn }) : await orderExpense(expense.id, order));
      showToast(mode === "cash" ? t("paidDone") : t("orderDone"), "success");
    } catch (error) {
      showToast(errorText(error, t), "error");
    } finally {
      setBusy(false);
    }
  }

  return (
    <section className="grid" aria-labelledby="expense-payout-title" data-help-id="expenses.payout">
      <h3 id="expense-payout-title" className="section-title">{t("payoutAction")}</h3>
      <SegmentedControl<PayMode> aria-label={t("payoutAction")} value={mode} onChange={setMode}
        options={[{ value: "cash", label: t("payCash") }, { value: "order", label: t("payOrder") }]} />
      {mode === "cash" ? (
        <>
          <div className="field-stack">
            <span className="field-label" id="expense-money">{t("moneyAccount")}</span>
            <SearchableSelect options={money} getId={(a) => a.id} getLabel={(a) => a.name} value={account}
              onChange={(a) => setAccount(a ? a.id : "")} triggerProps={{ "aria-labelledby": "expense-money" }} />
          </div>
          <label className="field-stack">
            <span className="field-label">{t("paidOn")}</span>
            <DateInput value={paidOn} onChange={setPaidOn} />
          </label>
        </>
      ) : orders.length ? (
        <div className="field-stack">
          <span className="field-label" id="expense-order">{t("paymentOrder")}</span>
          <SearchableSelect options={orders} getId={(o) => o.id} getLabel={(o) => o.title} value={order}
            onChange={(o) => setOrder(o ? o.id : "")} triggerProps={{ "aria-labelledby": "expense-order" }} />
        </div>
      ) : (
        <p className="muted">{t("noDraftOrder")}</p>
      )}
      <button type="button" className="button-secondary" disabled={busy || (mode === "cash" ? !account || !paidOn : !order)} onClick={run}>
        {mode === "cash" ? t("payCashButton") : t("payOrderButton")}
      </button>
    </section>
  );
}
