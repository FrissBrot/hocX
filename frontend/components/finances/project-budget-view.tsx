"use client";

import { useMemo, useState } from "react";
import { useLocale, useTranslations } from "next-intl";
import { useSearchParams } from "next/navigation";

import { EventPicker, eventOptionLabel } from "@/components/finances/booking-event-select";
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
import { formatDate, formatMoney } from "@/lib/utils/format";
import type {
  FinanceBook,
  FinanceEventOption,
  FiscalYear,
  LedgerAccountChart,
  LedgerAccountNode,
  ProjectBudgetDetail,
  ProjectBudgetLine,
  ProjectBudgetOverview,
} from "@/types/api";

type Props = {
  books: FinanceBook[];
  initialYears: FiscalYear[];
  initialOverview: ProjectBudgetOverview | null;
  chart: LedgerAccountChart | null;
  canManage: boolean;
  currency: string;
};

export function ProjectBudgetView({ books, initialYears, initialOverview, chart, canManage, currency }: Props) {
  const t = useTranslations("finances");
  const locale = useLocale();
  const showToast = useToast();
  const confirm = useConfirm();
  const bookQ = useSearchParams()?.get("book") ?? null;
  const money = (rappen: number) => formatMoney(rappen / 100, currency, locale, { currencyFirst: true });

  const current = initialYears.find((year) => year.is_current) ?? initialYears[0] ?? null;
  const [yearId, setYearId] = useState<string | null>(current?.id ?? null);
  const [overview, setOverview] = useState<ProjectBudgetOverview | null>(initialOverview);
  const [detail, setDetail] = useState<ProjectBudgetDetail | null>(null);

  const [pickerOpen, setPickerOpen] = useState(false);
  const [pickEvent, setPickEvent] = useState<FinanceEventOption | null>(null);

  const [lineModalOpen, setLineModalOpen] = useState(false);
  const [editing, setEditing] = useState<ProjectBudgetLine | null>(null);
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
    const path = id ? withBook(`/api/finance/project-budget?fiscal_year=${encodeURIComponent(id)}`, bookQ) : withBook("/api/finance/project-budget", bookQ);
    setOverview(await browserApiFetch<ProjectBudgetOverview>(path));
  }

  async function openDetail(eventId: string) {
    try {
      const d = await browserApiFetch<ProjectBudgetDetail>(yearParam(`/api/finance/project-budget/events/${eventId}`));
      setDetail(d);
    } catch (error) {
      showToast(errorMessage(error), "error");
    }
  }

  function addProjectBudget() {
    setPickEvent(null);
    setPickerOpen(true);
  }

  async function confirmPick() {
    if (!pickEvent) return;
    setPickerOpen(false);
    await openDetail(pickEvent.id);
  }

  function openAddLine() {
    setEditing(null);
    setDraftAccount(null);
    setDraftAmount("");
    setDraftNote("");
    setFieldError("");
    setLineModalOpen(true);
  }

  function openEditLine(line: ProjectBudgetLine) {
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
      setFieldError(t("projectBudget.errors.invalid_amount"));
      return;
    }
    setBusy(true);
    setFieldError("");
    try {
      const next = await browserApiFetch<ProjectBudgetDetail>(
        yearParam(`/api/finance/project-budget/events/${detail.event_id}/accounts/${draftAccount}`),
        { method: "PUT", body: JSON.stringify({ amount_rappen: Math.round(francs * 100), note: draftNote.trim() || null }) },
      );
      if (next) setDetail(next);
      showToast(t("projectBudget.saved"), "success");
      setLineModalOpen(false);
      await loadOverviewQuietly();
    } catch (error) {
      showToast(errorMessage(error), "error");
    } finally {
      setBusy(false);
    }
  }

  async function removeLine(line: ProjectBudgetLine) {
    if (!detail) return;
    const ok = await confirm({
      title: t("projectBudget.removeTitle"),
      message: t("projectBudget.removeConfirm", { name: accountName(line) }),
      confirmLabel: t("projectBudget.remove"),
      tone: "danger",
    });
    if (!ok) return;
    try {
      const next = await browserApiFetch<ProjectBudgetDetail>(
        yearParam(`/api/finance/project-budget/events/${detail.event_id}/accounts/${line.account_id}`),
        { method: "DELETE" },
      );
      if (next) setDetail(next);
      showToast(t("projectBudget.removed"), "success");
      await loadOverviewQuietly();
    } catch (error) {
      showToast(errorMessage(error), "error");
    }
  }

  async function loadOverviewQuietly() {
    const path = yearId ? withBook(`/api/finance/project-budget?fiscal_year=${encodeURIComponent(yearId)}`, bookQ) : withBook("/api/finance/project-budget", bookQ);
    try {
      setOverview(await browserApiFetch<ProjectBudgetOverview>(path));
    } catch {
      /* Übersicht bleibt stehen; der Detail-Stand ist bereits aktualisiert. */
    }
  }

  const accountName = (line: ProjectBudgetLine) => `${line.number ? `${line.number} ` : ""}${line.name ?? ""}`.trim() || "—";
  const errorMessage = (error: unknown) => {
    if (error instanceof ApiError && error.detail && typeof error.detail === "object") {
      const code = (error.detail as { code?: unknown }).code;
      if (code === "account_archived") return t("projectBudget.errors.account_archived");
      if (code === "account_kind") return t("projectBudget.errors.account_kind");
    }
    return t("projectBudget.errors.generic");
  };

  const items = overview?.items ?? [];
  const closed = overview?.fiscal_year_closed ?? false;

  const overviewColumns = [
    { key: "event", label: t("projectBudget.colEvent") },
    { key: "budget", label: t("projectBudget.colBudget"), numeric: true },
    { key: "actual", label: t("projectBudget.colActual"), numeric: true },
    { key: "remaining", label: t("projectBudget.colRemaining"), numeric: true },
    { key: "state", label: t("projectBudget.colState") },
  ];

  const detailColumns = [
    { key: "account", label: t("projectBudget.colAccount") },
    { key: "kind", label: t("projectBudget.colKind") },
    { key: "budget", label: t("projectBudget.colBudget"), numeric: true },
    { key: "actual", label: t("projectBudget.colActual"), numeric: true },
    { key: "remaining", label: t("projectBudget.colRemaining"), numeric: true },
    { key: "usage", label: t("projectBudget.colUsage"), numeric: true },
    ...(canManage ? [{ key: "actions", label: t("projectBudget.colActions") }] : []),
  ];

  const detailLines = detail?.lines ?? [];

  return (
    <div className="finance-reports">
      <KasseHeader
        active="/finances/project-budget"
        showAccountsTab
        openCount={null}
        lead={t("projectBudget.lead")}
        books={books}
        actions={canManage && yearId ? <button type="button" className="button-primary" onClick={addProjectBudget}>{t("projectBudget.add")}</button> : undefined}
      />
      <div className="finance-report-panel">
        <div className="finance-report-controls">
          <label className="field">
            <span className="field-label">{t("projectBudget.fiscalYear")}</span>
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
          <p className="muted">{t("projectBudget.noYear")}</p>
        ) : (
          <>
            {overview && overview.over_count > 0 ? (
              <StatusBanner tone="warning" message={t("projectBudget.overWarning", { count: overview.over_count })} />
            ) : null}
            {closed ? <p className="muted">{t("projectBudget.closedYear")}</p> : null}

            <div className="finance-report-tiles">
              <StatTile label={t("projectBudget.tileExpense")} value={money(overview?.expense_budget_rappen ?? 0)} hint={t("projectBudget.tileActual", { value: money(overview?.expense_actual_rappen ?? 0) })} />
              <StatTile label={t("projectBudget.tileIncome")} value={money(overview?.income_budget_rappen ?? 0)} hint={t("projectBudget.tileActual", { value: money(overview?.income_actual_rappen ?? 0) })} />
              <StatTile label={t("projectBudget.tileCamps")} value={String(items.length)} />
            </div>

            <DataTable columns={overviewColumns} emptyMessage={t("projectBudget.empty")}>
              {items.map((row) => (
                <tr key={row.event_id}>
                  <td>
                    <button type="button" className="finance-link-button" onClick={() => void openDetail(row.event_id)}>
                      {row.is_cancelled
                        ? t("events.cancelledOption", { label: `${row.event_title} · ${formatDate(row.event_date)}` })
                        : `${row.event_title} · ${formatDate(row.event_date)}`}
                    </button>
                  </td>
                  <td className="num num-end">{money(row.expense_budget_rappen)}</td>
                  <td className="num num-end">{money(row.expense_actual_rappen)}</td>
                  <td className="num num-end">{money(row.expense_remaining_rappen)}</td>
                  <td>{row.over_count > 0 ? <Badge variant="warning">{t("projectBudget.over")}</Badge> : <span className="muted">{t("projectBudget.onTrack")}</span>}</td>
                </tr>
              ))}
            </DataTable>
          </>
        )}

        {detail ? (
          <section className="finance-report-detail" aria-label={detail.event_title}>
            <div className="page-header">
              <div>
                <h2 className="page-title">{detail.event_title} · {formatDate(detail.event_date)}</h2>
                <p className="muted">{t("projectBudget.detailLead")}</p>
              </div>
              <div className="kasse-head-actions">
                {canManage && !detail.fiscal_year_closed ? (
                  <button type="button" className="button-primary" onClick={openAddLine}>{t("projectBudget.addLine")}</button>
                ) : null}
                <button type="button" className="button-secondary" onClick={() => setDetail(null)}>{t("projectBudget.close")}</button>
              </div>
            </div>
            {detail.over_count > 0 ? (
              <StatusBanner tone="warning" message={t("projectBudget.overWarning", { count: detail.over_count })} />
            ) : null}
            <DataTable columns={detailColumns} emptyMessage={t("projectBudget.detailEmpty")}>
              {detailLines.map((line) => (
                <tr key={line.line_id} className={line.subsumed ? "muted" : undefined}>
                  <td>
                    {accountName(line)}
                    {line.is_group ? <> <Badge variant="neutral">{t("projectBudget.group")}</Badge></> : null}
                  </td>
                  <td>{t(line.kind === "income" ? "projectBudget.kindIncome" : "projectBudget.kindExpense")}</td>
                  <td className="num num-end">{money(line.budget_rappen)}</td>
                  <td className="num num-end">{money(line.actual_rappen)}</td>
                  <td className="num num-end">
                    {money(line.remaining_rappen)}
                    {line.over_budget ? <> <Badge variant="warning">{t("projectBudget.over")}</Badge></> : null}
                  </td>
                  <td className="num num-end"><UsageBar permille={line.usage_permille} overBudget={line.over_budget} /></td>
                  {canManage ? (
                    <td>
                      <ActionMenu
                        ariaLabel={accountName(line)}
                        items={[
                          { label: t("projectBudget.edit"), onClick: () => openEditLine(line) },
                          { label: t("projectBudget.remove"), onClick: () => void removeLine(line), danger: true },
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
        <Modal open title={t("projectBudget.addTitle")} onClose={() => setPickerOpen(false)}>
          <ModalSaveForm onSubmit={(e) => { e.preventDefault(); void confirmPick(); }}>
            <label className="field-stack">
              <span className="field-label">{t("projectBudget.eventLabel")}</span>
              <EventPicker
                value={pickEvent?.id ?? null}
                selected={pickEvent}
                onChange={setPickEvent}
                nullLabel={t("projectBudget.eventPlaceholder")}
                ariaLabel={t("projectBudget.eventLabel")}
              />
            </label>
            {pickEvent ? <p className="muted">{eventOptionLabel(pickEvent)}</p> : null}
            <div className="modal-actions">
              <button type="button" className="button-secondary" onClick={() => setPickerOpen(false)}>{t("projectBudget.cancel")}</button>
              <button type="submit" className="button-primary" data-modal-save disabled={!pickEvent}>{t("projectBudget.open")}</button>
            </div>
          </ModalSaveForm>
        </Modal>
      ) : null}

      {lineModalOpen ? (
        <Modal open title={editing ? t("projectBudget.editTitle") : t("projectBudget.addLineTitle")} onClose={() => setLineModalOpen(false)}>
          <ModalSaveForm onSubmit={(e) => { e.preventDefault(); void saveLine(); }}>
            <label className="field-stack">
              <span className="field-label">{t("projectBudget.accountLabel")}</span>
              <SearchableSelect
                options={budgetable}
                getId={(node) => node.id}
                getLabel={accountLabel}
                value={draftAccount}
                onChange={(node) => setDraftAccount(node?.id ?? null)}
                placeholder={t("projectBudget.accountPlaceholder")}
                disabled={editing != null}
              />
            </label>
            <label className="field-stack">
              <span className="field-label">{t("projectBudget.amountLabel", { currency })}</span>
              <input
                inputMode="decimal"
                value={draftAmount}
                onChange={(e) => setDraftAmount(e.target.value)}
                placeholder={t("projectBudget.amountPlaceholder")}
                autoFocus={editing != null}
              />
            </label>
            <label className="field-stack">
              <span className="field-label">{t("projectBudget.noteLabel")}</span>
              <input value={draftNote} onChange={(e) => setDraftNote(e.target.value)} maxLength={2000} />
            </label>
            {fieldError ? <p className="field-error" role="alert">{fieldError}</p> : null}
            <div className="modal-actions">
              <button type="button" className="button-secondary" onClick={() => setLineModalOpen(false)}>{t("projectBudget.cancel")}</button>
              <button type="submit" className="button-primary" data-modal-save disabled={busy || !draftAccount}>{t("projectBudget.save")}</button>
            </div>
          </ModalSaveForm>
        </Modal>
      ) : null}
    </div>
  );
}
