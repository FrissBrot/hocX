"use client";

import "@/app/styles/event-import.css";
import { useCallback, useEffect, useState } from "react";
import { useLocale, useTranslations } from "next-intl";

import { Badge } from "@/components/ui/badge";
import { DataTable } from "@/components/ui/data-table";
import { EmptyState } from "@/components/ui/empty-state";
import { LoadState } from "@/components/ui/load-state";
import { Modal } from "@/components/ui/modal";
import { StatusBanner } from "@/components/ui/status-banner";
import { useToast } from "@/contexts/toast-context";
import { browserApiFetch } from "@/lib/api/client";
import { apiErrorMessage } from "@/lib/api/error-message";
import { formatDate, formatDateTime } from "@/lib/utils/format";
import type { EventImportBatch, EventImportUndoPreview, EventImportUndoResult } from "@/types/api";

/**
 * Importe der Terminseite (1.19 I1, Entscheid E7): Übersicht der Import-Stapel und «Rückgängig» innerhalb
 * von 30 Tagen. Gelöscht werden nur Termine, die seither nicht verändert und nicht verknüpft wurden; die
 * übrigen nennt die Rückfrage. Ein Dialog mit zwei Ansichten (Liste, Rückfrage) statt Dialog im Dialog.
 * `undoBatchId` öffnet direkt die Rückfrage (Aktion «Rückgängig» im Toast nach dem Import).
 */
export function EventImportBatchesModal({
  open,
  onClose,
  undoBatchId,
  onUndone,
}: {
  open: boolean;
  onClose: () => void;
  undoBatchId?: string | null;
  onUndone: (result: EventImportUndoResult) => void;
}) {
  const t = useTranslations("eventImport.importBatches");
  const tCommon = useTranslations("common");
  const locale = useLocale();
  const showToast = useToast();
  const [batches, setBatches] = useState<EventImportBatch[] | null>(null);
  const [failed, setFailed] = useState(false);
  const [target, setTarget] = useState<string | null>(undoBatchId ?? null);
  const [plan, setPlan] = useState<EventImportUndoPreview | null>(null);
  const [planFailed, setPlanFailed] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);
  // Fehlgeschlagenes Rückgängig (Design 1.19 Nr. 123): Hinweis über der Liste mit «Nochmals», nichts gelöscht
  const [undoFailed, setUndoFailed] = useState<{ id: string; message: string } | null>(null);

  const load = useCallback(() => {
    setFailed(false);
    browserApiFetch<EventImportBatch[]>("/api/events/import-batches")
      .then(setBatches)
      .catch(() => setFailed(true));
  }, []);

  useEffect(() => {
    if (open) load();
  }, [open, load]);

  useEffect(() => {
    if (!target) {
      setPlan(null);
      return;
    }
    let active = true;
    setPlan(null);
    setPlanFailed(null);
    browserApiFetch<EventImportUndoPreview>(`/api/events/import-batches/${encodeURIComponent(target)}/undo-preview`)
      .then((loaded) => active && setPlan(loaded))
      .catch((error) => active && setPlanFailed(apiErrorMessage(error, tCommon, "csvImportErrors", t("loadFailed"))));
    return () => {
      active = false;
    };
  }, [target, t, tCommon]);

  async function undo(id: string | null = target) {
    if (!id) return;
    setBusy(true);
    setUndoFailed(null);
    try {
      const result = await browserApiFetch<EventImportUndoResult>(`/api/events/import-batches/${encodeURIComponent(id)}/undo`, { method: "POST" });
      showToast(t("undone", { count: result.deleted_count, kept: result.kept_count }), "success");
      onUndone(result);
      setTarget(null);
      load();
    } catch (error) {
      setUndoFailed({ id, message: apiErrorMessage(error, tCommon, "csvImportErrors", t("undoFailed")) });
      setTarget(null);
      load();
    } finally {
      setBusy(false);
    }
  }

  function statusBadge(batch: EventImportBatch) {
    if (batch.status === "undone") return <Badge variant="neutral">{t("status.undone", { count: batch.undone_count ?? 0 })}</Badge>;
    if (batch.status === "expired") return <Badge variant="neutral">{t("status.expired")}</Badge>;
    return <Badge variant="success">{t("status.active", { date: formatDate(batch.undo_until) })}</Badge>;
  }

  const targetBatch = batches?.find((batch) => batch.id === target) ?? null;
  const confirmView = target ? (
    <div className="grid event-import-undo">
      {planFailed ? <StatusBanner tone="error" message={planFailed} /> : null}
      {!plan && !planFailed ? <LoadState failed={false} onRetry={() => undefined} /> : null}
      {plan ? (
        plan.status !== "active" ? (
          <StatusBanner tone="info" message={plan.status === "undone" ? t("alreadyUndone") : t("expired")} />
        ) : (
          <>
            {targetBatch ? (
              <p className="muted">{t("confirm.summary", { source: t(`source.${targetBatch.source}`), count: targetBatch.created_count })}</p>
            ) : null}
            <StatusBanner tone={plan.delete_count > 0 ? "warning" : "info"} message={t("confirm.deletes", { count: plan.delete_count })} />
            {plan.kept_count > 0 ? (
              <div className="grid">
                <strong>{t("confirm.keptTitle", { count: plan.kept_count })}</strong>
                <ul className="event-import-kept">
                  {plan.kept.map((item) => (
                    <li key={item.id}>
                      <span className="event-import-kept-title">
                        {item.title} <span className="muted num">{formatDate(item.event_date)}</span>
                      </span>
                      <Badge variant="neutral">{t(`reason.${item.reason}`)}</Badge>
                    </li>
                  ))}
                </ul>
                {plan.kept_hidden_count > 0 ? <p className="muted">{t("confirm.keptHidden", { count: plan.kept_hidden_count })}</p> : null}
              </div>
            ) : null}
          </>
        )
      ) : null}
      <div className="modal-actions">
        <button type="button" className="button-ghost" onClick={() => (undoBatchId ? onClose() : setTarget(null))}>
          {t("confirm.back")}
        </button>
        {plan?.status === "active" ? (
          <button type="button" className="button-danger" disabled={busy || plan.delete_count === 0} onClick={() => void undo()}>
            {t("confirm.action", { count: plan.delete_count })}
          </button>
        ) : null}
      </div>
    </div>
  ) : null;

  const confirmTitle = plan?.status === "active" ? t("confirm.question", { date: formatDate(plan.created_at) }) : t("confirm.title");
  return (
    <Modal open={open} onClose={onClose} title={target ? confirmTitle : t("title")} description={target ? undefined : t("description")} size="wide">
      {confirmView ?? (
        <div className="grid">
          {undoFailed ? (
            <div className="event-free-import-question">
              <StatusBanner tone="error" message={t("undoFailedNothing", { message: undoFailed.message })} />
              <div className="event-free-import-question-actions">
                <button type="button" className="button-secondary" disabled={busy} onClick={() => void undo(undoFailed.id)}>
                  {t("retry")}
                </button>
              </div>
            </div>
          ) : null}
          {batches === null ? (
            <LoadState failed={failed} onRetry={load} />
          ) : batches.length === 0 ? (
            <EmptyState title={t("emptyTitle")} description={t("emptyText")} />
          ) : (
            <DataTable columns={[t("columns.import"), t("columns.source"), { key: "count", label: t("columns.count"), numeric: true }, t("columns.status"), t("columns.action")]}>
              {batches.map((batch) => (
                <tr key={batch.id}>
                  <td>
                    <span className="event-import-batch-cell">
                      <span className="num">{formatDateTime(batch.created_at, locale)}</span>
                      <span className="muted">{batch.created_by_name ?? "–"}</span>
                    </span>
                  </td>
                  <td>{t(`source.${batch.source}`)}</td>
                  <td className="num num-end">
                    <span className="event-import-batch-cell">
                      <span>{batch.created_count}</span>
                      {batch.skipped_count > 0 ? <span className="muted">{t("skippedCell", { count: batch.skipped_count })}</span> : null}
                    </span>
                  </td>
                  <td>{statusBadge(batch)}</td>
                  <td>
                    {batch.status === "active" ? (
                      <button type="button" className="button-secondary" onClick={() => setTarget(batch.id)}>
                        {t("undo")}
                      </button>
                    ) : null}
                  </td>
                </tr>
              ))}
            </DataTable>
          )}
          {batches?.some((batch) => batch.status === "expired") ? <p className="muted">{t("expiredNote")}</p> : null}
        </div>
      )}
    </Modal>
  );
}
