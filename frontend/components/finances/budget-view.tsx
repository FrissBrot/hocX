"use client";

import { useMemo, useState } from "react";
import { useLocale, useTranslations } from "next-intl";
import { useSearchParams } from "next/navigation";

import { KasseHeader } from "@/components/finances/kasse-header";
import { UsageBar } from "@/components/finances/usage-bar";
import { ActionMenu } from "@/components/ui/action-menu";
import { Badge } from "@/components/ui/badge";
import { DataTable } from "@/components/ui/data-table";
import { Modal, ModalSaveForm } from "@/components/ui/modal";
import { SearchableSelect } from "@/components/ui/searchable-select";
import { StatTile } from "@/components/ui/stat-tile";
import { StatusBanner } from "@/components/ui/status-banner";
import { useConfirm } from "@/contexts/confirm-context";
import { useToast } from "@/contexts/toast-context";
import { ApiError, browserApiFetch } from "@/lib/api/client";
import { withBook } from "@/lib/finances/book";
import { parseAmountInput } from "@/lib/utils/amount";
import { formatMoney } from "@/lib/utils/format";
import type { Budget, BudgetLine, FinanceBook, FiscalYear, LedgerAccountChart, LedgerAccountNode } from "@/types/api";

type Props = {
  books: FinanceBook[];
  initialYears: FiscalYear[];
  initialBudget: Budget | null;
  chart: LedgerAccountChart | null;
  canManage: boolean;
  currency: string;
};

export function BudgetView({ books, initialYears, initialBudget, chart, canManage, currency }: Props) {
  const t = useTranslations("finances");
  const locale = useLocale();
  const showToast = useToast();
  const confirm = useConfirm();
  const bookQ = useSearchParams()?.get("book") ?? null;
  const bk = (path: string) => withBook(path, bookQ);
  const money = (rappen: number) => formatMoney(rappen / 100, currency, locale, { currencyFirst: true });

  const current = initialYears.find((year) => year.is_current) ?? initialYears[0] ?? null;
  const [yearId, setYearId] = useState<string | null>(current?.id ?? null);
  const [budget, setBudget] = useState<Budget | null>(initialBudget);
  const [modalOpen, setModalOpen] = useState(false);
  const [editing, setEditing] = useState<BudgetLine | null>(null);
  const [draftAccount, setDraftAccount] = useState<string | null>(null);
  const [draftAmount, setDraftAmount] = useState("");
  const [draftNote, setDraftNote] = useState("");
  const [fieldError, setFieldError] = useState("");
  const [busy, setBusy] = useState(false);

  // Budgetierbar: Ertrags- und Aufwandkonten und ihre Gruppen (Entscheid 18.12.: beide Ebenen).
  const budgetable = useMemo(
    () => (chart?.accounts ?? []).filter((node) => (node.kind === "income" || node.kind === "expense") && !node.is_archived),
    [chart],
  );
  const accountLabel = (node: LedgerAccountNode) =>
    `${node.number ? `${node.number} ` : ""}${node.name ?? ""}`.trim() || (node.number ?? "—");

  async function loadYear(id: string | null) {
    setYearId(id);
    const path = id ? bk(`/api/finance/budget?fiscal_year=${encodeURIComponent(id)}`) : bk("/api/finance/budget");
    setBudget(await browserApiFetch<Budget>(path));
  }

  function openAdd() {
    setEditing(null);
    setDraftAccount(null);
    setDraftAmount("");
    setDraftNote("");
    setFieldError("");
    setModalOpen(true);
  }

  function openEdit(line: BudgetLine) {
    setEditing(line);
    setDraftAccount(line.account_id);
    setDraftAmount(String(line.budget_rappen / 100));
    setDraftNote(line.note ?? "");
    setFieldError("");
    setModalOpen(true);
  }

  async function save() {
    if (busy || !yearId || !draftAccount) return;
    const francs = parseAmountInput(draftAmount);
    if (francs === null) {
      setFieldError(t("budget.errors.invalid_amount"));
      return;
    }
    setBusy(true);
    setFieldError("");
    try {
      const next = await browserApiFetch<Budget>(
        bk(`/api/finance/budget/accounts/${draftAccount}?fiscal_year=${encodeURIComponent(yearId)}`),
        { method: "PUT", body: JSON.stringify({ amount_rappen: Math.round(francs * 100), note: draftNote.trim() || null }) },
      );
      if (next) setBudget(next);
      showToast(t("budget.saved"), "success");
      setModalOpen(false);
    } catch (error) {
      showToast(budgetErrorMessage(error), "error");
    } finally {
      setBusy(false);
    }
  }

  async function remove(line: BudgetLine) {
    if (!yearId) return;
    const ok = await confirm({
      title: t("budget.removeTitle"),
      message: t("budget.removeConfirm", { name: accountName(line) }),
      confirmLabel: t("budget.remove"),
      tone: "danger",
    });
    if (!ok) return;
    try {
      const next = await browserApiFetch<Budget>(
        bk(`/api/finance/budget/accounts/${line.account_id}?fiscal_year=${encodeURIComponent(yearId)}`),
        { method: "DELETE" },
      );
      if (next) setBudget(next);
      showToast(t("budget.removed"), "success");
    } catch (error) {
      showToast(budgetErrorMessage(error), "error");
    }
  }

  const accountName = (line: BudgetLine) => `${line.number ? `${line.number} ` : ""}${line.name ?? ""}`.trim() || "—";
  const budgetErrorMessage = (error: unknown) => {
    if (error instanceof ApiError && error.detail && typeof error.detail === "object") {
      const code = (error.detail as { code?: unknown }).code;
      if (code === "decision_managed") return t("budget.errors.decision_managed");
    }
    return t("budget.errors.generic");
  };
  const lines = budget?.lines ?? [];
  const closed = budget?.fiscal_year_closed ?? false;

  const columns = [
    "budget.colAccount",
    { key: "kind", label: t("budget.colKind") },
    { key: "budget", label: t("budget.colBudget"), numeric: true },
    { key: "actual", label: t("budget.colActual"), numeric: true },
    { key: "remaining", label: t("budget.colRemaining"), numeric: true },
    { key: "usage", label: t("budget.colUsage"), numeric: true },
    ...(canManage ? [{ key: "actions", label: t("budget.colActions") }] : []),
  ].map((c) => (typeof c === "string" ? { key: c, label: t(c) } : c));

  return (
    <div className="finance-reports">
      <KasseHeader
        active="/finances/budget"
        showAccountsTab
        openCount={null}
        lead={t("budget.lead")}
        books={books}
        actions={canManage && yearId ? <button type="button" className="button-primary" onClick={openAdd}>{t("budget.add")}</button> : undefined}
      />
      <div className="finance-report-panel">
        <div className="finance-report-controls">
          <label className="field">
            <span className="field-label">{t("budget.fiscalYear")}</span>
            <SearchableSelect
              options={initialYears}
              getId={(year) => year.id}
              getLabel={(year) => year.label}
              value={yearId}
              onChange={(year) => void loadYear(year?.id ?? null)}
            />
          </label>
        </div>

        {!yearId ? (
          <p className="muted">{t("budget.noYear")}</p>
        ) : (
          <>
            {budget && budget.over_count > 0 ? (
              <StatusBanner tone="warning" message={t("budget.overWarning", { count: budget.over_count })} />
            ) : null}
            {closed ? <p className="muted">{t("budget.closedYear")}</p> : null}

            <div className="finance-report-tiles">
              <StatTile label={t("budget.tileIncome")} value={money(budget?.income_budget_rappen ?? 0)} hint={t("budget.tileActual", { value: money(budget?.income_actual_rappen ?? 0) })} />
              <StatTile label={t("budget.tileExpense")} value={money(budget?.expense_budget_rappen ?? 0)} hint={t("budget.tileActual", { value: money(budget?.expense_actual_rappen ?? 0) })} />
              <StatTile label={t("budget.tileOver")} value={String(budget?.over_count ?? 0)} />
            </div>

            <DataTable columns={columns} emptyMessage={t("budget.empty")}>
              {lines.map((line) => (
                <tr key={line.line_id} className={line.subsumed ? "muted" : undefined}>
                  <td>
                    {accountName(line)}
                    {line.is_group ? <> <Badge variant="neutral">{t("budget.group")}</Badge></> : null}
                    {line.from_decision ? (
                      <> <Badge variant="info">
                        {(line.decision_count ?? 0) > 1 ? t("budget.fromDecisionCount", { count: line.decision_count ?? 0 }) : t("budget.fromDecision")}
                      </Badge></>
                    ) : null}
                    {line.replaced_manual_budget ? <> <Badge variant="neutral">{t("budget.replacedManual")}</Badge></> : null}
                  </td>
                  <td>{t(line.kind === "income" ? "budget.kindIncome" : "budget.kindExpense")}</td>
                  <td className="num num-end">{money(line.budget_rappen)}</td>
                  <td className="num num-end">{money(line.actual_rappen)}</td>
                  <td className="num num-end">
                    {money(line.remaining_rappen)}
                    {line.over_budget ? <> <Badge variant="warning">{t("budget.over")}</Badge></> : null}
                  </td>
                  <td className="num num-end"><UsageBar permille={line.usage_permille} overBudget={line.over_budget} /></td>
                  {canManage ? (
                    <td>
                      {line.from_decision ? (
                        <span className="muted">{t("budget.fromDecision")}</span>
                      ) : (
                        <ActionMenu
                          ariaLabel={accountName(line)}
                          items={[
                            { label: t("budget.edit"), onClick: () => openEdit(line) },
                            { label: t("budget.remove"), onClick: () => void remove(line), danger: true },
                          ]}
                        />
                      )}
                    </td>
                  ) : null}
                </tr>
              ))}
            </DataTable>
          </>
        )}
      </div>

      {modalOpen ? (
        <Modal open title={editing ? t("budget.editTitle") : t("budget.addTitle")} onClose={() => setModalOpen(false)}>
          <ModalSaveForm onSubmit={(e) => { e.preventDefault(); void save(); }}>
            <label className="field-stack">
              <span className="field-label">{t("budget.accountLabel")}</span>
              <SearchableSelect
                options={budgetable}
                getId={(node) => node.id}
                getLabel={accountLabel}
                value={draftAccount}
                onChange={(node) => setDraftAccount(node?.id ?? null)}
                placeholder={t("budget.accountPlaceholder")}
                disabled={editing != null}
              />
            </label>
            <label className="field-stack">
              <span className="field-label">{t("budget.amountLabel", { currency })}</span>
              <input
                inputMode="decimal"
                value={draftAmount}
                onChange={(e) => setDraftAmount(e.target.value)}
                placeholder={t("budget.amountPlaceholder")}
                autoFocus={editing != null}
              />
            </label>
            <label className="field-stack">
              <span className="field-label">{t("budget.noteLabel")}</span>
              <input value={draftNote} onChange={(e) => setDraftNote(e.target.value)} maxLength={2000} />
            </label>
            {fieldError ? <p className="field-error" role="alert">{fieldError}</p> : null}
            <div className="modal-actions">
              <button type="button" className="button-secondary" onClick={() => setModalOpen(false)}>{t("budget.cancel")}</button>
              <button type="submit" className="button-primary" data-modal-save disabled={busy || !draftAccount}>{t("budget.save")}</button>
            </div>
          </ModalSaveForm>
        </Modal>
      ) : null}
    </div>
  );
}
