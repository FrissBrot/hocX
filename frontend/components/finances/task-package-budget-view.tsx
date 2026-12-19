"use client";

import { useMemo, useState } from "react";
import { useLocale, useTranslations } from "next-intl";
import { useSearchParams } from "next/navigation";

import { KasseHeader } from "@/components/finances/kasse-header";
import { TaskPackagePicker, taskPackageOptionLabel } from "@/components/finances/booking-task-package-select";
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
import type {
  FinanceBook,
  FinanceTaskPackageOption,
  FiscalYear,
  LedgerAccountChart,
  LedgerAccountNode,
  TaskPackageBudgetDetail,
  TaskPackageBudgetLine,
  TaskPackageBudgetOverview,
} from "@/types/api";

type Props = {
  books: FinanceBook[];
  initialYears: FiscalYear[];
  initialOverview: TaskPackageBudgetOverview | null;
  chart: LedgerAccountChart | null;
  canManage: boolean;
  currency: string;
};

export function TaskPackageBudgetView({ books, initialYears, initialOverview, chart, canManage, currency }: Props) {
  const t = useTranslations("finances");
  const locale = useLocale();
  const showToast = useToast();
  const confirm = useConfirm();
  const bookQ = useSearchParams()?.get("book") ?? null;
  const money = (rappen: number) => formatMoney(rappen / 100, currency, locale, { currencyFirst: true });

  const current = initialYears.find((year) => year.is_current) ?? initialYears[0] ?? null;
  const [yearId, setYearId] = useState<string | null>(current?.id ?? null);
  const [overview, setOverview] = useState<TaskPackageBudgetOverview | null>(initialOverview);
  const [detail, setDetail] = useState<TaskPackageBudgetDetail | null>(null);

  const [pickerOpen, setPickerOpen] = useState(false);
  const [pickPackage, setPickPackage] = useState<FinanceTaskPackageOption | null>(null);

  const [lineModalOpen, setLineModalOpen] = useState(false);
  const [editing, setEditing] = useState<TaskPackageBudgetLine | null>(null);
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

  const yearParam = (path: string) =>
    withBook(yearId ? `${path}${path.includes("?") ? "&" : "?"}fiscal_year=${encodeURIComponent(yearId)}` : path, bookQ);

  async function loadYear(id: string | null) {
    setYearId(id);
    setDetail(null);
    const path = id ? withBook(`/api/finance/task-package-budget?fiscal_year=${encodeURIComponent(id)}`, bookQ) : withBook("/api/finance/task-package-budget", bookQ);
    setOverview(await browserApiFetch<TaskPackageBudgetOverview>(path));
  }

  async function openDetail(packageId: string) {
    try {
      const d = await browserApiFetch<TaskPackageBudgetDetail>(yearParam(`/api/finance/task-package-budget/packages/${packageId}`));
      setDetail(d);
    } catch (error) {
      showToast(errorMessage(error), "error");
    }
  }

  function addTaskPackageBudget() {
    setPickPackage(null);
    setPickerOpen(true);
  }

  async function confirmPick() {
    if (!pickPackage) return;
    setPickerOpen(false);
    await openDetail(pickPackage.id);
  }

  function openAddLine() {
    setEditing(null);
    setDraftAccount(null);
    setDraftAmount("");
    setDraftNote("");
    setFieldError("");
    setLineModalOpen(true);
  }

  function openEditLine(line: TaskPackageBudgetLine) {
    setEditing(line);
    setDraftAccount(line.account_id);
    setDraftAmount(String(line.budget_rappen / 100));
    setDraftNote(line.note ?? "");
    setFieldError("");
    setLineModalOpen(true);
  }

  async function saveLine() {
    if (busy || !detail || !draftAccount) return;
    const francs = parseAmountInput(draftAmount);
    if (francs === null) {
      setFieldError(t("taskPackageBudget.errors.invalid_amount"));
      return;
    }
    setBusy(true);
    setFieldError("");
    try {
      const next = await browserApiFetch<TaskPackageBudgetDetail>(
        yearParam(`/api/finance/task-package-budget/packages/${detail.task_package_id}/accounts/${draftAccount}`),
        { method: "PUT", body: JSON.stringify({ amount_rappen: Math.round(francs * 100), note: draftNote.trim() || null }) },
      );
      if (next) setDetail(next);
      showToast(t("taskPackageBudget.saved"), "success");
      setLineModalOpen(false);
      await loadOverviewQuietly();
    } catch (error) {
      showToast(errorMessage(error), "error");
    } finally {
      setBusy(false);
    }
  }

  async function removeLine(line: TaskPackageBudgetLine) {
    if (!detail) return;
    const ok = await confirm({
      title: t("taskPackageBudget.removeTitle"),
      message: t("taskPackageBudget.removeConfirm", { name: accountName(line) }),
      confirmLabel: t("taskPackageBudget.remove"),
      tone: "danger",
    });
    if (!ok) return;
    try {
      const next = await browserApiFetch<TaskPackageBudgetDetail>(
        yearParam(`/api/finance/task-package-budget/packages/${detail.task_package_id}/accounts/${line.account_id}`),
        { method: "DELETE" },
      );
      if (next) setDetail(next);
      showToast(t("taskPackageBudget.removed"), "success");
      await loadOverviewQuietly();
    } catch (error) {
      showToast(errorMessage(error), "error");
    }
  }

  async function loadOverviewQuietly() {
    const path = yearId ? withBook(`/api/finance/task-package-budget?fiscal_year=${encodeURIComponent(yearId)}`, bookQ) : withBook("/api/finance/task-package-budget", bookQ);
    try {
      setOverview(await browserApiFetch<TaskPackageBudgetOverview>(path));
    } catch {
      /* Übersicht bleibt stehen; der Detail-Stand ist bereits aktualisiert. */
    }
  }

  const accountName = (line: TaskPackageBudgetLine) => `${line.number ? `${line.number} ` : ""}${line.name ?? ""}`.trim() || "—";
  const errorMessage = (error: unknown) => {
    if (error instanceof ApiError && error.detail && typeof error.detail === "object") {
      const code = (error.detail as { code?: unknown }).code;
      if (code === "account_archived") return t("taskPackageBudget.errors.account_archived");
      if (code === "account_kind") return t("taskPackageBudget.errors.account_kind");
    }
    return t("taskPackageBudget.errors.generic");
  };

  const items = overview?.items ?? [];
  const closed = overview?.fiscal_year_closed ?? false;

  const overviewColumns = [
    { key: "package", label: t("taskPackageBudget.colPackage") },
    { key: "budget", label: t("taskPackageBudget.colBudget"), numeric: true },
    { key: "actual", label: t("taskPackageBudget.colActual"), numeric: true },
    { key: "remaining", label: t("taskPackageBudget.colRemaining"), numeric: true },
    { key: "state", label: t("taskPackageBudget.colState") },
  ];

  const detailColumns = [
    { key: "account", label: t("taskPackageBudget.colAccount") },
    { key: "kind", label: t("taskPackageBudget.colKind") },
    { key: "budget", label: t("taskPackageBudget.colBudget"), numeric: true },
    { key: "actual", label: t("taskPackageBudget.colActual"), numeric: true },
    { key: "remaining", label: t("taskPackageBudget.colRemaining"), numeric: true },
    { key: "usage", label: t("taskPackageBudget.colUsage"), numeric: true },
    ...(canManage ? [{ key: "actions", label: t("taskPackageBudget.colActions") }] : []),
  ];

  const detailLines = detail?.lines ?? [];

  const packageName = (row: { task_package_name: string; is_active: boolean }) =>
    row.is_active ? row.task_package_name : t("taskPackages.inactiveOption", { label: row.task_package_name });

  return (
    <div className="finance-reports">
      <KasseHeader
        active="/finances/task-package-budget"
        showAccountsTab
        openCount={null}
        lead={t("taskPackageBudget.lead")}
        books={books}
        actions={canManage && yearId ? <button type="button" className="button-primary" onClick={addTaskPackageBudget}>{t("taskPackageBudget.add")}</button> : undefined}
      />
      <div className="finance-report-panel">
        <div className="finance-report-controls">
          <label className="field">
            <span className="field-label">{t("taskPackageBudget.fiscalYear")}</span>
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
          <p className="muted">{t("taskPackageBudget.noYear")}</p>
        ) : (
          <>
            {overview && overview.over_count > 0 ? (
              <StatusBanner tone="warning" message={t("taskPackageBudget.overWarning", { count: overview.over_count })} />
            ) : null}
            {closed ? <p className="muted">{t("taskPackageBudget.closedYear")}</p> : null}

            <div className="finance-report-tiles">
              <StatTile label={t("taskPackageBudget.tileExpense")} value={money(overview?.expense_budget_rappen ?? 0)} hint={t("taskPackageBudget.tileActual", { value: money(overview?.expense_actual_rappen ?? 0) })} />
              <StatTile label={t("taskPackageBudget.tileIncome")} value={money(overview?.income_budget_rappen ?? 0)} hint={t("taskPackageBudget.tileActual", { value: money(overview?.income_actual_rappen ?? 0) })} />
              <StatTile label={t("taskPackageBudget.tilePackages")} value={String(items.length)} />
            </div>

            <DataTable columns={overviewColumns} emptyMessage={t("taskPackageBudget.empty")}>
              {items.map((row) => (
                <tr key={row.task_package_id}>
                  <td>
                    <button type="button" className="finance-link-button" onClick={() => void openDetail(row.task_package_id)}>
                      {packageName(row)}
                    </button>
                  </td>
                  <td className="num num-end">{money(row.expense_budget_rappen)}</td>
                  <td className="num num-end">{money(row.expense_actual_rappen)}</td>
                  <td className="num num-end">{money(row.expense_remaining_rappen)}</td>
                  <td>{row.over_count > 0 ? <Badge variant="warning">{t("taskPackageBudget.over")}</Badge> : <span className="muted">{t("taskPackageBudget.onTrack")}</span>}</td>
                </tr>
              ))}
            </DataTable>
          </>
        )}

        {detail ? (
          <section className="finance-report-detail" aria-label={detail.task_package_name}>
            <div className="page-header">
              <div>
                <h2 className="page-title">{packageName(detail)}</h2>
                <p className="muted">{t("taskPackageBudget.detailLead")}</p>
              </div>
              <div className="kasse-head-actions">
                {canManage && !detail.fiscal_year_closed ? (
                  <button type="button" className="button-primary" onClick={openAddLine}>{t("taskPackageBudget.addLine")}</button>
                ) : null}
                <button type="button" className="button-secondary" onClick={() => setDetail(null)}>{t("taskPackageBudget.close")}</button>
              </div>
            </div>
            {detail.over_count > 0 ? (
              <StatusBanner tone="warning" message={t("taskPackageBudget.overWarning", { count: detail.over_count })} />
            ) : null}
            <DataTable columns={detailColumns} emptyMessage={t("taskPackageBudget.detailEmpty")}>
              {detailLines.map((line) => (
                <tr key={line.line_id} className={line.subsumed ? "muted" : undefined}>
                  <td>
                    {accountName(line)}
                    {line.is_group ? <> <Badge variant="neutral">{t("taskPackageBudget.group")}</Badge></> : null}
                  </td>
                  <td>{t(line.kind === "income" ? "taskPackageBudget.kindIncome" : "taskPackageBudget.kindExpense")}</td>
                  <td className="num num-end">{money(line.budget_rappen)}</td>
                  <td className="num num-end">{money(line.actual_rappen)}</td>
                  <td className="num num-end">
                    {money(line.remaining_rappen)}
                    {line.over_budget ? <> <Badge variant="warning">{t("taskPackageBudget.over")}</Badge></> : null}
                  </td>
                  <td className="num num-end"><UsageBar permille={line.usage_permille} overBudget={line.over_budget} /></td>
                  {canManage ? (
                    <td>
                      <ActionMenu
                        ariaLabel={accountName(line)}
                        items={[
                          { label: t("taskPackageBudget.edit"), onClick: () => openEditLine(line) },
                          { label: t("taskPackageBudget.remove"), onClick: () => void removeLine(line), danger: true },
                        ]}
                      />
                    </td>
                  ) : null}
                </tr>
              ))}
            </DataTable>
          </section>
        ) : null}
      </div>

      {pickerOpen ? (
        <Modal open title={t("taskPackageBudget.addTitle")} onClose={() => setPickerOpen(false)}>
          <ModalSaveForm onSubmit={(e) => { e.preventDefault(); void confirmPick(); }}>
            <label className="field-stack">
              <span className="field-label">{t("taskPackageBudget.packageLabel")}</span>
              <TaskPackagePicker
                value={pickPackage?.id ?? null}
                selected={pickPackage}
                onChange={setPickPackage}
                nullLabel={t("taskPackageBudget.packagePlaceholder")}
                ariaLabel={t("taskPackageBudget.packageLabel")}
              />
            </label>
            {pickPackage ? <p className="muted">{taskPackageOptionLabel(pickPackage)}</p> : null}
            <div className="modal-actions">
              <button type="button" className="button-secondary" onClick={() => setPickerOpen(false)}>{t("taskPackageBudget.cancel")}</button>
              <button type="submit" className="button-primary" data-modal-save disabled={!pickPackage}>{t("taskPackageBudget.open")}</button>
            </div>
          </ModalSaveForm>
        </Modal>
      ) : null}

      {lineModalOpen ? (
        <Modal open title={editing ? t("taskPackageBudget.editTitle") : t("taskPackageBudget.addLineTitle")} onClose={() => setLineModalOpen(false)}>
          <ModalSaveForm onSubmit={(e) => { e.preventDefault(); void saveLine(); }}>
            <label className="field-stack">
              <span className="field-label">{t("taskPackageBudget.accountLabel")}</span>
              <SearchableSelect
                options={budgetable}
                getId={(node) => node.id}
                getLabel={accountLabel}
                value={draftAccount}
                onChange={(node) => setDraftAccount(node?.id ?? null)}
                placeholder={t("taskPackageBudget.accountPlaceholder")}
                disabled={editing != null}
              />
            </label>
            <label className="field-stack">
              <span className="field-label">{t("taskPackageBudget.amountLabel", { currency })}</span>
              <input
                inputMode="decimal"
                value={draftAmount}
                onChange={(e) => setDraftAmount(e.target.value)}
                placeholder={t("taskPackageBudget.amountPlaceholder")}
                autoFocus={editing != null}
              />
            </label>
            <label className="field-stack">
              <span className="field-label">{t("taskPackageBudget.noteLabel")}</span>
              <input value={draftNote} onChange={(e) => setDraftNote(e.target.value)} maxLength={2000} />
            </label>
            {fieldError ? <p className="field-error" role="alert">{fieldError}</p> : null}
            <div className="modal-actions">
              <button type="button" className="button-secondary" onClick={() => setLineModalOpen(false)}>{t("taskPackageBudget.cancel")}</button>
              <button type="submit" className="button-primary" data-modal-save disabled={busy || !draftAccount}>{t("taskPackageBudget.save")}</button>
            </div>
          </ModalSaveForm>
        </Modal>
      ) : null}
    </div>
  );
}
