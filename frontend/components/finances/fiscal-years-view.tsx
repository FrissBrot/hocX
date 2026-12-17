"use client";

import { useEffect, useMemo, useRef, useState } from "react";
import { useSearchParams } from "next/navigation";
import { useLocale, useTranslations } from "next-intl";

import { KasseHeader } from "@/components/finances/kasse-header";
import { ActionMenu, type ActionMenuItem } from "@/components/ui/action-menu";
import { Badge } from "@/components/ui/badge";
import { DataTable, DataToolbar } from "@/components/ui/data-table";
import { Modal, ModalSaveForm } from "@/components/ui/modal";
import { useReasonDialog } from "@/components/ui/reason-dialog";
import { DateInput } from "@/components/ui/date-input";
import { Select } from "@/components/ui/select";
import { StatusBanner } from "@/components/ui/status-banner";
import { HelpPopover } from "@/components/ui/help-popover";
import { useConfirm } from "@/contexts/confirm-context";
import { useToast } from "@/contexts/toast-context";
import { browserApiFetch } from "@/lib/api/client";
import { withBook } from "@/lib/finances/book";
import { formatDate, formatMoney } from "@/lib/utils/format";
import type { FinanceBook, FiscalYear, LedgerBalanceRow, LedgerBalances, LedgerCategory } from "@/types/api";

import { financeErrorMessage } from "./finance-errors";
import { categoryLabel } from "./ledger-labels";

type Props = {
  initialYears: FiscalYear[];
  initialCategories: LedgerCategory[];
  currency: string;
  /** finances.manage mit vollem Feature «finance»: abschliessen, Kategorien pflegen. */
  canWrite: boolean;
  /** Zusätzlich «Abgeschlossene Daten ändern» (history.edit): Geschäftsjahr wiedereröffnen. */
  canReopen: boolean;
  readOnly?: boolean;
  openFineCount?: number | null;
  /** Finanzbücher der Organisation (FB, 1.18): Umschalter im Kopf ab dem zweiten Buch. */
  books?: FinanceBook[];
};

type CategoryDraft = { id: string | null; name: string; number: string; kind: "income" | "expense" };
type RangeDraft = { year: FiscalYear; start: string; end: string };

function todayIso(): string {
  const now = new Date();
  return `${now.getFullYear()}-${String(now.getMonth() + 1).padStart(2, "0")}-${String(now.getDate()).padStart(2, "0")}`;
}

/**
 * Kasse › Jahre (1.13): Geschäftsjahre am Hauptzyklus abschliessen/wiedereröffnen, Auswertung je
 * Kategorie (aus dem Hauptbuch, Beträge in Rappen) und Kategorien mit Vorlagen pflegen.
 */
export function FiscalYearsView({ initialYears, initialCategories, currency, canWrite, canReopen, readOnly = false, openFineCount = null, books = [] }: Props) {
  const t = useTranslations("finances");
  const tCommon = useTranslations("common");
  // Aktives Buch (FB, 1.18): aus ?book= (sonst Standard); scoped Jahre/Kategorien/Salden dieser Ansicht.
  const bookQ = useSearchParams()?.get("book") ?? null;
  const bk = (path: string) => withBook(path, bookQ);
  const locale = useLocale();
  const confirm = useConfirm();
  const showToast = useToast();
  const { requestReason, dialog: reasonDialog } = useReasonDialog();
  const [years, setYears] = useState(initialYears);
  const [categories, setCategories] = useState(initialCategories);
  const [selectedYearId, setSelectedYearId] = useState<string | null>(
    initialYears.find((year) => year.is_current)?.id ?? initialYears[0]?.id ?? null
  );
  const [balances, setBalances] = useState<LedgerBalances | null>(null);
  const [busy, setBusy] = useState(false);
  const [draft, setDraft] = useState<CategoryDraft | null>(null);
  const [rangeDraft, setRangeDraft] = useState<RangeDraft | null>(null);
  const requestRef = useRef(0);

  const money = (rappen: number, inCurrency: string = balances?.currency || currency) =>
    formatMoney(rappen / 100, inCurrency, locale, { currencyFirst: true });
  const selectedYear = years.find((year) => year.id === selectedYearId) ?? null;

  useEffect(() => {
    if (!selectedYearId) return;
    const requestId = ++requestRef.current;
    browserApiFetch<LedgerBalances>(bk(`/api/finance/ledger/balances?fiscal_year_id=${encodeURIComponent(selectedYearId)}`))
      .then((data) => { if (requestId === requestRef.current) setBalances(data ?? null); })
      .catch((error) => {
        if (requestId === requestRef.current) setBalances(null);
        showToast(financeErrorMessage(error, t, "fiscalYears.loadFailed"), "error");
      });
  }, [selectedYearId, showToast, t]);

  async function reloadYears() {
    const data = await browserApiFetch<FiscalYear[]>(bk("/api/finance/fiscal-years")).catch(() => null);
    if (data) setYears(data);
  }

  async function closeYear(year: FiscalYear) {
    // Vorzeitig (vor oder am letzten Tag): ausdrücklich sagen, bis wann danach alles gesperrt ist
    const early = year.end_date >= todayIso();
    const ok = await confirm({
      title: t("fiscalYears.closeTitle", { label: year.label }),
      message: early
        ? t("fiscalYears.closeEarlyMessage", { label: year.label, end: formatDate(year.end_date) })
        : t("fiscalYears.closeMessage", { label: year.label }),
      tone: "danger",
      confirmLabel: t("fiscalYears.close"),
    });
    if (!ok) return;
    setBusy(true);
    try {
      await browserApiFetch<FiscalYear>(`/api/finance/fiscal-years/${year.id}/close`, { method: "POST" });
      await reloadYears();
      showToast(t("fiscalYears.closed", { label: year.label }), "success");
    } catch (error) {
      showToast(financeErrorMessage(error, t, "fiscalYears.closeFailed"), "error");
    } finally {
      setBusy(false);
    }
  }

  async function reopenYear(year: FiscalYear) {
    const reason = await requestReason({
      title: t("fiscalYears.reopenTitle", { label: year.label }),
      description: t("fiscalYears.reopenDescription"),
      confirmLabel: t("fiscalYears.reopen"),
      tone: "danger",
    });
    if (!reason) return;
    setBusy(true);
    try {
      await browserApiFetch<FiscalYear>(`/api/finance/fiscal-years/${year.id}/reopen`, { method: "POST", body: JSON.stringify({ reason }) });
      await reloadYears();
      showToast(t("fiscalYears.reopened", { label: year.label }), "success");
    } catch (error) {
      showToast(financeErrorMessage(error, t, "fiscalYears.reopenFailed"), "error");
    } finally {
      setBusy(false);
    }
  }

  async function saveRange() {
    if (!rangeDraft || busy) return;
    setBusy(true);
    try {
      await browserApiFetch<FiscalYear>(`/api/finance/fiscal-years/${rangeDraft.year.id}`, {
        method: "PATCH",
        body: JSON.stringify({ start_date: rangeDraft.start, end_date: rangeDraft.end }),
      });
      setRangeDraft(null);
      await reloadYears();
      showToast(t("fiscalYears.rangeSaved"), "success");
    } catch (error) {
      showToast(financeErrorMessage(error, t, "fiscalYears.rangeFailed"), "error");
    } finally {
      setBusy(false);
    }
  }

  // ── Kategorien ──────────────────────────────────────────────────────────────

  async function reloadCategories() {
    const data = await browserApiFetch<LedgerCategory[]>(bk("/api/finance/categories")).catch(() => null);
    if (data) setCategories(data);
  }

  async function saveCategory() {
    if (!draft || busy) return;
    setBusy(true);
    try {
      if (draft.id) {
        await browserApiFetch(`/api/finance/categories/${draft.id}`, {
          method: "PATCH",
          body: JSON.stringify({ name: draft.name.trim(), number: draft.number.trim() || null }),
        });
      } else {
        await browserApiFetch(bk("/api/finance/categories"), {
          method: "POST",
          body: JSON.stringify({ name: draft.name.trim(), kind: draft.kind, number: draft.number.trim() || null }),
        });
      }
      setDraft(null);
      await reloadCategories();
      showToast(t("categories.saved"), "success");
    } catch (error) {
      showToast(financeErrorMessage(error, t, "categories.saveFailed"), "error");
    } finally {
      setBusy(false);
    }
  }

  async function setArchived(category: LedgerCategory, archived: boolean) {
    try {
      await browserApiFetch(`/api/finance/categories/${category.id}`, { method: "PATCH", body: JSON.stringify({ is_archived: archived }) });
      await reloadCategories();
      showToast(archived ? t("categories.archived") : t("categories.restored"), "success");
    } catch (error) {
      showToast(financeErrorMessage(error, t, "categories.saveFailed"), "error");
    }
  }

  async function deleteCategory(category: LedgerCategory) {
    const ok = await confirm({
      message: t("categories.deleteConfirm", { name: categoryLabel(category, t) }),
      tone: "danger",
      confirmLabel: tCommon("delete"),
    });
    if (!ok) return;
    try {
      await browserApiFetch(`/api/finance/categories/${category.id}`, { method: "DELETE" });
      await reloadCategories();
      showToast(t("categories.deleted"), "success");
    } catch (error) {
      showToast(financeErrorMessage(error, t, "categories.deleteFailed"), "error");
    }
  }

  async function applyYouthTemplate() {
    setBusy(true);
    try {
      const data = await browserApiFetch<LedgerCategory[]>(bk("/api/finance/categories/apply-template"), {
        method: "POST",
        body: JSON.stringify({ template: "youth" }),
      });
      if (data) setCategories(data);
      showToast(t("categories.templateApplied"), "success");
    } catch (error) {
      showToast(financeErrorMessage(error, t, "categories.saveFailed"), "error");
    } finally {
      setBusy(false);
    }
  }

  const categoryRows = useMemo(
    () => [...categories].sort((a, b) => kindOrder(a.kind) - kindOrder(b.kind) || (a.number ?? "").localeCompare(b.number ?? "")),
    [categories]
  );

  return (
    <div className="grid kasse">
      <KasseHeader active="/finances/years" showAccountsTab openCount={openFineCount} lead={t("kasse.leadYears")} books={books} />
      {readOnly ? <StatusBanner tone="info" message={t("readOnlyBanner")} /> : null}

      <section className="section-card finance-years" aria-label={t("fiscalYears.title")}>
        <DataToolbar
          title={t("fiscalYears.title")}
          description={t("fiscalYears.description")}
          actions={
            <HelpPopover topic={t("fiscalYears.helpTopic")} docs={{ page: "finanzen", anchor: "geschaeftsjahr" }}>{t("fiscalYears.help")}</HelpPopover>
          }
        />
        <DataTable
          columns={[t("fiscalYears.colYear"), t("fiscalYears.colPeriod"), t("fiscalYears.colStatus"), ""]}
          emptyMessage={t("fiscalYears.empty")}
        >
          {years.map((year) => {
            const items: ActionMenuItem[] = [{ label: t("fiscalYears.show"), onClick: () => setSelectedYearId(year.id) }];
            if (canWrite && year.can_close) items.push({ label: t("fiscalYears.close"), onClick: () => void closeYear(year), disabled: busy });
            if (canWrite && year.can_edit_range) {
              items.push({ label: t("fiscalYears.editRange"), onClick: () => setRangeDraft({ year, start: year.start_date, end: year.end_date }), disabled: busy });
            }
            if (canWrite && canReopen && year.status === "closed") {
              items.push({ label: t("fiscalYears.reopen"), onClick: () => void reopenYear(year), danger: true, separatorBefore: true, disabled: busy });
            }
            return (
              <tr key={year.id} className={year.id === selectedYearId ? "finance-year-row-selected" : undefined}>
                <td>
                  <button type="button" className="table-row-link" aria-pressed={year.id === selectedYearId} onClick={() => setSelectedYearId(year.id)}>
                    {year.label}
                  </button>{" "}
                  {year.is_current ? <Badge variant="info">{t("fiscalYears.current")}</Badge> : null}
                  {year.assumed ? <> <Badge variant="warning">{t("fiscalYears.assumed")}</Badge></> : null}
                </td>
                <td className="muted">{t("fiscalYears.period", { start: formatDate(year.start_date), end: formatDate(year.end_date) })}</td>
                <td>
                  {year.status === "closed" ? (
                    <Badge variant="neutral" dot>{t("fiscalYears.statusClosed")}</Badge>
                  ) : (
                    <Badge variant="success" dot>{t("fiscalYears.statusOpen")}</Badge>
                  )}
                  {year.assumed && year.status === "open" ? (
                    <span className="finance-year-reopened muted">{t("fiscalYears.assumedHint")}</span>
                  ) : null}
                  {year.status === "closed" && year.closed_early ? (
                    <span className="finance-year-reopened muted">{t("fiscalYears.closedEarlyNote", { end: formatDate(year.end_date) })}</span>
                  ) : null}
                  {year.reopen_reason && year.status === "open" ? (
                    <span className="finance-year-reopened muted">{t("fiscalYears.reopenedNote", { reason: year.reopen_reason })}</span>
                  ) : null}
                </td>
                <td className="finance-year-actions">
                  {canWrite && year.can_close ? (
                    <button type="button" className="button-secondary" disabled={busy} onClick={() => void closeYear(year)}>
                      {t("fiscalYears.close")}
                    </button>
                  ) : null}
                  <ActionMenu ariaLabel={t("fiscalYears.actionsLabel", { label: year.label })} items={items} />
                </td>
              </tr>
            );
          })}
        </DataTable>
      </section>

      {selectedYear ? (
        <section className="section-card finance-year-report" aria-labelledby="finance-year-report-title">
          <h2 id="finance-year-report-title" className="finance-section-title">{t("fiscalYears.reportTitle", { label: selectedYear.label })}</h2>
          {balances ? (
            <>
              {balances.names_frozen ? <p className="muted finance-year-frozen">{t("fiscalYears.namesFrozen")}</p> : null}
              <YearReport
                rows={balances.rows}
                totals={balances}
                money={(rappen) => money(rappen, balances.currency || currency)}
                t={t}
              />
              {(balances.foreign ?? []).map((section) => (
                <section key={section.currency} className="finance-year-foreign" aria-label={t("fiscalYears.foreignTitle", { currency: section.currency })}>
                  <h3 className="finance-section-title">{t("fiscalYears.foreignTitle", { currency: section.currency })}</h3>
                  <p className="muted">{t("fiscalYears.foreignHint")}</p>
                  <YearReport rows={section.rows} totals={section} money={(rappen) => money(rappen, section.currency)} t={t} />
                </section>
              ))}
            </>
          ) : (
            <p className="muted">{tCommon("loading")}</p>
          )}
        </section>
      ) : null}

      <section className="section-card finance-categories" aria-label={t("categories.title")}>
        <DataToolbar
          title={t("categories.title")}
          description={t("categories.description")}
          actions={
            canWrite ? (
              <>
                <button type="button" className="button-secondary button-ghost" disabled={busy} onClick={() => void applyYouthTemplate()}>
                  {t("categories.applyYouth")}
                </button>
                <button type="button" className="button-primary" onClick={() => setDraft({ id: null, name: "", number: "", kind: "expense" })}>
                  {t("categories.add")}
                </button>
              </>
            ) : null
          }
        />
        <DataTable columns={[t("categories.colName"), t("categories.colKind"), t("categories.colUsage"), ""]} emptyMessage={t("categories.empty")}>
          {categoryRows.map((category) => {
            const label = categoryLabel(category, t);
            const items: ActionMenuItem[] = [];
            if (canWrite) {
              items.push({
                label: t("categories.rename"),
                onClick: () => setDraft({ id: category.id, name: category.name ?? label, number: category.number ?? "", kind: category.kind === "income" ? "income" : "expense" }),
              });
              if (!category.is_system) {
                items.push(
                  category.is_archived
                    ? { label: t("categories.restore"), onClick: () => void setArchived(category, false) }
                    : { label: t("categories.archive"), onClick: () => void setArchived(category, true) }
                );
                if (category.usage_count === 0) {
                  items.push({ label: tCommon("delete"), onClick: () => void deleteCategory(category), danger: true, separatorBefore: true });
                }
              }
            }
            return (
              <tr key={category.id} className={category.is_archived ? "finance-category-archived" : undefined}>
                <td>
                  {category.number ? <span className="finance-category-number num">{category.number}</span> : null}
                  {label}{" "}
                  {category.is_archived ? <Badge variant="neutral">{t("categories.archivedBadge")}</Badge> : null}
                </td>
                <td>{t(`categories.kinds.${category.kind}`)}</td>
                <td className="muted">{t("transactionCount", { count: category.usage_count })}</td>
                <td>{items.length ? <ActionMenu ariaLabel={t("categories.actionsLabel", { name: label })} items={items} /> : null}</td>
              </tr>
            );
          })}
        </DataTable>
      </section>

      <Modal
        open={draft !== null}
        onClose={() => setDraft(null)}
        title={draft?.id ? t("categories.editTitle") : t("categories.newTitle")}
        description={t("categories.modalDescription")}
      >
        {draft ? (
          <ModalSaveForm className="grid" onSubmit={(event) => { event.preventDefault(); return saveCategory(); }}>
            <label className="field-stack">
              <span className="field-label">{t("categories.nameLabel")}</span>
              <input value={draft.name} maxLength={120} autoFocus required onChange={(event) => setDraft({ ...draft, name: event.target.value })} />
            </label>
            {!draft.id ? (
              <label className="field-stack">
                <span className="field-label">{t("categories.kindLabel")}</span>
                <Select value={draft.kind} onChange={(event) => setDraft({ ...draft, kind: event.target.value as "income" | "expense" })}>
                  <option value="income">{t("categories.kinds.income")}</option>
                  <option value="expense">{t("categories.kinds.expense")}</option>
                </Select>
              </label>
            ) : null}
            <label className="field-stack">
              <span className="field-label">{t("categories.numberLabel")}</span>
              <input value={draft.number} maxLength={12} inputMode="numeric" onChange={(event) => setDraft({ ...draft, number: event.target.value })} />
              <span className="field-help">{t("categories.numberHelp")}</span>
            </label>
            <div className="modal-actions">
              <button type="button" className="button-ghost" onClick={() => setDraft(null)}>{tCommon("cancel")}</button>
              <button data-modal-save type="submit" className="button-primary" disabled={busy || !draft.name.trim()}>{tCommon("save")}</button>
            </div>
          </ModalSaveForm>
        ) : null}
      </Modal>
      <Modal
        open={rangeDraft !== null}
        onClose={() => setRangeDraft(null)}
        title={rangeDraft ? t("fiscalYears.rangeTitle", { label: rangeDraft.year.label }) : ""}
        description={t("fiscalYears.rangeDescription")}
      >
        {rangeDraft ? (
          <ModalSaveForm className="grid" onSubmit={(event) => { event.preventDefault(); return saveRange(); }}>
            <div className="two-col">
              <label className="field-stack">
                <span className="field-label">{t("fiscalYears.rangeStart")}</span>
                <DateInput value={rangeDraft.start} onChange={(value) => setRangeDraft({ ...rangeDraft, start: value })} />
              </label>
              <label className="field-stack">
                <span className="field-label">{t("fiscalYears.rangeEnd")}</span>
                <DateInput value={rangeDraft.end} min={rangeDraft.start || undefined} onChange={(value) => setRangeDraft({ ...rangeDraft, end: value })} />
              </label>
            </div>
            <div className="modal-actions">
              <button type="button" className="button-ghost" onClick={() => setRangeDraft(null)}>{tCommon("cancel")}</button>
              <button data-modal-save type="submit" className="button-primary" disabled={busy || !rangeDraft.start || !rangeDraft.end || rangeDraft.end < rangeDraft.start}>
                {tCommon("save")}
              </button>
            </div>
          </ModalSaveForm>
        ) : null}
      </Modal>
      {reasonDialog}
    </div>
  );
}

type Totals = Pick<LedgerBalances, "income_rappen" | "expense_rappen" | "result_rappen">;

/** Auswertung einer Währung: Summen, Einnahmen/Ausgaben je Kategorie, Bestand der Geldkonten. */
function YearReport({
  rows,
  totals,
  money,
  t,
}: {
  rows: LedgerBalanceRow[];
  totals: Totals;
  money: (rappen: number) => string;
  t: (key: string, values?: Record<string, string | number>) => string;
}) {
  const incomeRows = rows.filter((row) => row.kind === "income" && row.balance_rappen !== 0);
  const expenseRows = rows.filter((row) => row.kind === "expense" && row.balance_rappen !== 0);
  const moneyRows = rows.filter((row) => row.kind === "asset");
  return (
    <>
      <dl className="finance-period-totals finance-year-totals">
        <div><dt>{t("periodIncome")}</dt><dd className="finance-amount-pos">{money(totals.income_rappen)}</dd></div>
        <div><dt>{t("periodExpenses")}</dt><dd className="finance-amount-neg">{money(totals.expense_rappen)}</dd></div>
        <div>
          <dt>{t("fiscalYears.result")}</dt>
          <dd className={totals.result_rappen < 0 ? "finance-balance-negative" : undefined}>{money(totals.result_rappen)}</dd>
        </div>
      </dl>
      <div className="finance-year-report-grid">
        <DataTable columns={[t("fiscalYears.colIncomeCategory"), { key: "amount", label: t("colAmount"), numeric: true }]} emptyMessage={t("fiscalYears.noIncome")}>
          {incomeRows.map((row) => (
            <tr key={row.account_id}>
              <td>{row.number ? <span className="finance-category-number num">{row.number}</span> : null}{categoryLabel(row, t)}</td>
              <td className="finance-tx-cell-right num num-end">{money(row.balance_rappen)}</td>
            </tr>
          ))}
        </DataTable>
        <DataTable columns={[t("fiscalYears.colExpenseCategory"), { key: "amount", label: t("colAmount"), numeric: true }]} emptyMessage={t("fiscalYears.noExpense")}>
          {expenseRows.map((row) => (
            <tr key={row.account_id}>
              <td>{row.number ? <span className="finance-category-number num">{row.number}</span> : null}{categoryLabel(row, t)}</td>
              <td className="finance-tx-cell-right num num-end">{money(row.balance_rappen)}</td>
            </tr>
          ))}
        </DataTable>
      </div>
      <DataTable columns={[t("fiscalYears.colAccount"), { key: "opening", label: t("fiscalYears.colOpening"), numeric: true }, { key: "closing", label: t("fiscalYears.colClosing"), numeric: true }]}>
        {moneyRows.map((row) => (
          <tr key={row.account_id}>
            <td>{row.finance_account_name ?? ""}</td>
            <td className="finance-tx-cell-right num num-end">{money(row.opening_rappen)}</td>
            <td className="finance-tx-cell-right num num-end">{money(row.opening_rappen + row.balance_rappen)}</td>
          </tr>
        ))}
      </DataTable>
    </>
  );
}

function kindOrder(kind: LedgerCategory["kind"]): number {
  return kind === "income" ? 0 : kind === "expense" ? 1 : 2;
}
