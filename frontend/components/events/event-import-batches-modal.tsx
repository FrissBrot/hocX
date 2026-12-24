"use client";

import { useCallback, useEffect, useState } from "react";
import { useLocale, useTranslations } from "next-intl";

import { Badge } from "@/components/ui/badge";
import { DataTable } from "@/components/ui/data-table";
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

  async function undo() {
    if (!target) return;
    setBusy(true);
    try {
      const result = await browserApiFetch<EventImportUndoResult>(`/api/events/import-batches/${encodeURIComponent(target)}/undo`, { method: "POST" });
      showToast(t("undone", { count: result.deleted_count, kept: result.kept_count }), "success");
      onUndone(result);
      setTarget(null);
      load();
    } catch (error) {
      showToast(apiErrorMessage(error, tCommon, "csvImportErrors", t("undoFailed")), "error");
    } finally {
      setBusy(false);
    }
  }

  function statusBadge(batch: EventImportBatch) {
    if (batch.status === "undone") return <Badge variant="neutral">{t("status.undone", { count: batch.undone_count ?? 0 })}</Badge>;
    if (batch.status === "expired") return <Badge variant="neutral">{t("status.expired")}</Badge>;
    return <Badge variant="success">{t("status.active", { date: formatDate(batch.undo_until) })}</Badge>;
  }

  const confirmView = target ? (
    <div className="grid event-import-undo">
      {planFailed ? <StatusBanner tone="error" message={planFailed} /> : null}
      {!plan && !planFailed ? <LoadState failed={false} onRetry={() => undefined} /> : null}
      {plan ? (
        plan.status !== "active" ? (
          <StatusBanner tone="info" message={plan.status === "undone" ? t("alreadyUndone") : t("expired")} />
        ) : (
          <>
            <p>{t("confirm.question", { date: formatDateTime(plan.created_at, locale) })}</p>
            <StatusBanner tone={plan.delete_count > 0 ? "warning" : "info"} message={t("confirm.deletes", { count: plan.delete_count })} />
            {plan.kept_count > 0 ? (
              <div className="grid">
                <p className="muted">{t("confirm.kept", { count: plan.kept_count })}</p>
                <ul className="event-import-kept">
                  {plan.kept.map((item) => (
                    <li key={item.id}>
                      {formatDate(item.event_date)} · {item.title}{" "}
                      <span className="muted">({t(`reason.${item.reason}`)})</span>
                    </li>
                  ))}
                  {plan.kept_hidden_count > 0 ? <li className="muted">{t("confirm.keptHidden", { count: plan.kept_hidden_count })}</li> : null}
                </ul>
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

  return (
    <Modal open={open} onClose={onClose} title={target ? t("confirm.title") : t("title")} description={target ? undefined : t("description")} size="wide">
      {confirmView ?? (
        <div className="grid">
          {batches === null ? (
            <LoadState failed={failed} onRetry={load} />
          ) : (
            <DataTable
              columns={[t("columns.date"), t("columns.person"), t("columns.source"), t("columns.count"), t("columns.status"), t("columns.action")]}
              emptyMessage={t("empty")}
            >
              {batches.map((batch) => (
                <tr key={batch.id}>
                  <td>{formatDateTime(batch.created_at, locale)}</td>
                  <td>{batch.created_by_name ?? <span className="muted">–</span>}</td>
                  <td>{t(`source.${batch.source}`)}</td>
                  <td className="num">{t("countCell", { count: batch.created_count, skipped: batch.skipped_count })}</td>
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
        </div>
      )}
    </Modal>
  );
}
