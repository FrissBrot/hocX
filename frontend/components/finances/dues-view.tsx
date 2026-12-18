"use client";

import "@/app/styles/dues.css";

import { useState } from "react";
import { useLocale, useTranslations } from "next-intl";
import { useSearchParams } from "next/navigation";

import { KasseHeader } from "@/components/finances/kasse-header";
import { DuesTypeEditor } from "@/components/finances/dues-type-editor";
import { DuesRunWizard } from "@/components/finances/dues-run-wizard";
import { DuesPrintDialog } from "@/components/finances/dues-print-dialog";
import { DuesRunStatusBadge } from "@/components/finances/dues-status";
import { financeErrorMessage } from "@/components/finances/finance-errors";
import { Badge } from "@/components/ui/badge";
import { DataTable, DataToolbar } from "@/components/ui/data-table";
import { StatTile } from "@/components/ui/stat-tile";
import { useConfirm } from "@/contexts/confirm-context";
import { browserApiFetch } from "@/lib/api/client";
import { withBook } from "@/lib/finances/book";
import { useToast } from "@/contexts/toast-context";
import { formatDate, formatMoney } from "@/lib/utils/format";
import type { DuesRunListItem, DuesType, FinanceBook } from "@/types/api";

/**
 * Kasse › Beiträge (F5, 1.18): Beitragsarten (Tabelle) und Läufe (Liste) mit Lauf-Assistent und
 * Sammeldruck. Alle Abrufe laufen im aktiven Buch (`bk`).
 */
export function DuesView({
  books,
  initialTypes,
  initialRuns,
  currency,
  canWrite,
}: {
  books: FinanceBook[];
  initialTypes: DuesType[];
  initialRuns: DuesRunListItem[];
  currency: string;
  canWrite: boolean;
}) {
  const t = useTranslations("finances");
  const locale = useLocale();
  const showToast = useToast();
  const confirm = useConfirm();
  const bookQ = useSearchParams()?.get("book") ?? null;
  const bk = (path: string) => withBook(path, bookQ);
  const money = (rp: number | null | undefined) => (rp == null ? "–" : formatMoney(rp / 100, currency, locale, { currencyFirst: true }));

  const [types, setTypes] = useState<DuesType[]>(initialTypes);
  const [runs, setRuns] = useState<DuesRunListItem[]>(initialRuns);
  const [editorType, setEditorType] = useState<DuesType | null | "new">(null);
  const [wizardOpen, setWizardOpen] = useState(false);
  const [printRunId, setPrintRunId] = useState<string | null>(null);

  async function reloadTypes() {
    try {
      const data = await browserApiFetch<{ dues_types: DuesType[] }>(bk("/api/finance/dues/types"));
      if (data) setTypes(data.dues_types);
    } catch (error) {
      showToast(financeErrorMessage(error, t, "dues.loadFailed"), "error");
    }
  }

  async function reloadRuns() {
    try {
      const data = await browserApiFetch<{ runs: DuesRunListItem[] }>(bk("/api/finance/dues/runs"));
      if (data) setRuns(data.runs);
    } catch (error) {
      showToast(financeErrorMessage(error, t, "dues.loadFailed"), "error");
    }
  }

  async function archiveType(type: DuesType) {
    const ok = await confirm({
      title: type.is_archived ? t("dues.unarchiveTitle") : t("dues.archiveTitle"),
      message: type.is_archived ? t("dues.unarchiveMessage", { name: type.name }) : t("dues.archiveMessage", { name: type.name }),
      confirmLabel: type.is_archived ? t("dues.unarchive") : t("dues.archive"),
    });
    if (!ok) return;
    try {
      await browserApiFetch(`/api/finance/dues/types/${type.id}/archive?archived=${!type.is_archived}`, { method: "POST" });
      await reloadTypes();
    } catch (error) {
      showToast(financeErrorMessage(error, t, "dues.saveFailed"), "error");
    }
  }

  async function deleteRun(run: DuesRunListItem) {
    const ok = await confirm({
      title: t("dues.deleteRunTitle"),
      message: t("dues.deleteRunMessage", { title: run.title }),
      confirmLabel: t("dues.deleteRun"),
      tone: "danger",
    });
    if (!ok) return;
    try {
      await browserApiFetch(`/api/finance/dues/runs/${run.id}`, { method: "DELETE" });
      await reloadRuns();
    } catch (error) {
      showToast(financeErrorMessage(error, t, "dues.saveFailed"), "error");
    }
  }

  const activeTypes = types.filter((type) => !type.is_archived);
  const openRuns = runs.filter((run) => run.status === "draft" || run.status === "ready" || run.status === "issuing");
  const lastRun = runs[0] ?? null;

  return (
    <div className="finance-dues">
      <KasseHeader
        active="/finances/dues"
        showAccountsTab
        openCount={null}
        lead={t("dues.lead")}
        books={books}
        actions={
          canWrite ? (
            <button type="button" className="button-primary" onClick={() => setWizardOpen(true)} data-help-id="finances.dues.new_run">
              {t("dues.newRun")}
            </button>
          ) : undefined
        }
      />

      <section className="finance-dues-tiles" aria-label={t("dues.summaryAria")}>
        <StatTile label={t("dues.tileTypes")} value={String(activeTypes.length)} hint={t("dues.tileTypesHint")} />
        <StatTile label={t("dues.tileOpenRuns")} value={String(openRuns.length)} hint={t("dues.tileOpenRunsHint")} />
        <StatTile label={t("dues.tileLastRun")} value={lastRun ? money(lastRun.sum_rappen) : "–"} hint={lastRun ? lastRun.title : t("dues.tileNoRun")} />
      </section>

      <section className="panel">
        <DataToolbar
          title={t("dues.typesTitle")}
          actions={
            canWrite ? (
              <button type="button" className="button-secondary" onClick={() => setEditorType("new")} data-help-id="finances.dues.new_type">
                {t("dues.newType")}
              </button>
            ) : undefined
          }
        />
        <DataTable
          columns={[
            t("dues.colTypeName"),
            { key: "amount", label: t("dues.colAmount"), numeric: true },
            t("dues.colAssignment"),
            t("dues.colAccount"),
            { key: "priority", label: t("dues.colPriority"), numeric: true },
            ...(canWrite ? [{ key: "actions", label: t("dues.colActions") }] : []),
          ]}
          emptyMessage={t("dues.typesEmpty")}
        >
          {types.map((type) => (
            <tr key={type.id} className={type.is_archived ? "dues-row-archived" : undefined}>
              <td>
                {type.name}
                {type.is_archived ? <span className="dues-archived-badge"><Badge variant="neutral">{t("dues.archivedBadge")}</Badge></span> : null}
              </td>
              <td className="num num-end">{money(type.amount_rappen)}</td>
              <td>{type.assign_label}</td>
              <td>{type.income_account_name ?? "–"}</td>
              <td className="num num-end">{type.priority}</td>
              {canWrite ? (
                <td className="dues-row-actions">
                  <button type="button" className="button-secondary button-ghost" onClick={() => setEditorType(type)}>
                    {t("dues.edit")}
                  </button>
                  <button type="button" className="button-secondary button-ghost" onClick={() => void archiveType(type)}>
                    {type.is_archived ? t("dues.unarchive") : t("dues.archive")}
                  </button>
                </td>
              ) : null}
            </tr>
          ))}
        </DataTable>
      </section>

      <section className="panel">
        <DataToolbar title={t("dues.runsTitle")} />
        <DataTable
          columns={[
            t("dues.colRunTitle"),
            t("dues.colRunStatus"),
            { key: "progress", label: t("dues.colRunProgress"), numeric: true },
            { key: "sum", label: t("dues.colRunSum"), numeric: true },
            t("dues.colRunIssueDate"),
            ...(canWrite ? [{ key: "actions", label: t("dues.colActions") }] : []),
          ]}
          emptyMessage={t("dues.runsEmpty")}
        >
          {runs.map((run) => (
            <tr key={run.id}>
              <td>
                {run.title}
                {run.is_followup ? <span className="muted"> · {t("dues.followupLabel")}</span> : null}
              </td>
              <td>
                <DuesRunStatusBadge status={run.status} />
              </td>
              <td className="num num-end">{t("dues.progress", { done: run.issued_count, total: run.total_count })}</td>
              <td className="num num-end">{money(run.sum_rappen)}</td>
              <td className="num">{run.issue_date ? formatDate(run.issue_date) : "–"}</td>
              {canWrite ? (
                <td className="dues-row-actions">
                  {run.status === "issued" || run.status === "issuing" ? (
                    <button type="button" className="button-secondary button-ghost" onClick={() => setPrintRunId(run.id)} data-help-id="finances.dues.print">
                      {t("dues.print")}
                    </button>
                  ) : null}
                  {run.status === "draft" || run.status === "ready" ? (
                    <button type="button" className="button-secondary button-ghost" onClick={() => void deleteRun(run)}>
                      {t("dues.deleteRun")}
                    </button>
                  ) : null}
                </td>
              ) : null}
            </tr>
          ))}
        </DataTable>
      </section>

      {editorType !== null ? (
        <DuesTypeEditor
          bk={bk}
          currency={currency}
          type={editorType === "new" ? null : editorType}
          onClose={() => setEditorType(null)}
          onSaved={async () => {
            setEditorType(null);
            await reloadTypes();
          }}
        />
      ) : null}

      {wizardOpen ? (
        <DuesRunWizard
          bk={bk}
          currency={currency}
          types={activeTypes}
          onClose={() => setWizardOpen(false)}
          onFinished={async () => {
            setWizardOpen(false);
            await reloadRuns();
          }}
          onPrint={(runId) => setPrintRunId(runId)}
        />
      ) : null}

      {printRunId ? (
        <DuesPrintDialog bk={bk} runId={printRunId} onClose={() => setPrintRunId(null)} />
      ) : null}
    </div>
  );
}
