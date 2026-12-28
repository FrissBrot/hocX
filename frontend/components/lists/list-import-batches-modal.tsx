"use client";

import { useCallback, useEffect, useState } from "react";
import { useLocale, useTranslations } from "next-intl";

import { useListImportError } from "@/components/lists/list-import-cells";
import { Badge } from "@/components/ui/badge";
import { DataTable } from "@/components/ui/data-table";
import { LoadState } from "@/components/ui/load-state";
import { Modal } from "@/components/ui/modal";
import { StatusBanner } from "@/components/ui/status-banner";
import { useToast } from "@/contexts/toast-context";
import { browserApiFetch } from "@/lib/api/client";
import { formatDate, formatDateTime } from "@/lib/utils/format";
import type { ListImportBatch, ListImportUndoPreview, ListImportUndoResult } from "@/lib/lists/list-import";

/**
 * Importe einer Liste (1.20, T6; Entscheid E6 «Rückgängig wie beim Termin-Import»): Stapel mit Herkunft (auch die
 * Quelldatei aus «Dateien», wenn lesbar) und «Rückgängig» innerhalb von 30 Tagen. Gelöscht werden nur angelegte
 * Einträge, die seither nicht verändert und nicht verknüpft wurden; geänderte (Schlüsselspalte) bleiben. Ein Dialog
 * mit zwei Ansichten wie EventImportBatchesModal. `undoBatchId` öffnet direkt die Rückfrage (Toast nach dem Import).
 */
export function ListImportBatchesModal({
  open,
  onClose,
  listId,
  listName,
  undoBatchId,
  onUndone,
}: {
  open: boolean;
  onClose: () => void;
  listId: string;
  listName: string;
  undoBatchId?: string | null;
  onUndone: (result: ListImportUndoResult) => void;
}) {
  const t = useTranslations("listsFromFile.batches");
  const locale = useLocale();
  const showToast = useToast();
  const importError = useListImportError();
  const [batches, setBatches] = useState<ListImportBatch[] | null>(null);
  const [failed, setFailed] = useState(false);
  const [target, setTarget] = useState<string | null>(undoBatchId ?? null);
  const [plan, setPlan] = useState<ListImportUndoPreview | null>(null);
  const [planFailed, setPlanFailed] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);

  const load = useCallback(() => {
    setFailed(false);
    browserApiFetch<ListImportBatch[]>(`/api/lists/${encodeURIComponent(listId)}/import-batches`)
      .then(setBatches)
      .catch(() => setFailed(true));
  }, [listId]);

  useEffect(() => {
    if (open) load();
  }, [open, load]);

  useEffect(() => {
    setTarget(undoBatchId ?? null);
  }, [undoBatchId]);

  useEffect(() => {
    if (!target) {
      setPlan(null);
      return;
    }
    let active = true;
    setPlan(null);
    setPlanFailed(null);
    browserApiFetch<ListImportUndoPreview>(`/api/list-import-batches/${encodeURIComponent(target)}/undo-preview`)
      .then((loaded) => active && setPlan(loaded))
      .catch((error) => active && setPlanFailed(importError(error, t("loadFailed"))));
    return () => {
      active = false;
    };
    // eslint-disable-next-line react-hooks/exhaustive-deps -- importError ist eine neue Funktion je Render
  }, [target, t]);

  async function undo() {
    if (!target) return;
    setBusy(true);
    try {
      const result = await browserApiFetch<ListImportUndoResult>(`/api/list-import-batches/${encodeURIComponent(target)}/undo`, { method: "POST" });
      showToast(t("undone", { count: result.deleted_count, kept: result.kept_count }), "success");
      onUndone(result);
      setTarget(null);
      load();
    } catch (error) {
      showToast(importError(error, t("undoFailed")), "error");
    } finally {
      setBusy(false);
    }
  }

  function statusBadge(batch: ListImportBatch) {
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
            {plan.updated_count > 0 ? <p className="muted">{t("confirm.updated", { count: plan.updated_count })}</p> : null}
            {plan.kept_count > 0 ? (
              <div className="grid">
                <p className="muted">{t("confirm.kept", { count: plan.kept_count })}</p>
                <ul className="event-import-kept">
                  {plan.kept.map((item) => (
                    <li key={item.id}>
                      {item.label || t("confirm.unnamed")} <span className="muted">({t(`reason.${item.reason}`)})</span>
                    </li>
                  ))}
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
    <Modal
      open={open}
      onClose={onClose}
      title={target ? t("confirm.title") : t("title", { name: listName })}
      description={target ? undefined : t("description")}
      size="wide"
    >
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
                  <td className="num">{formatDateTime(batch.created_at, locale)}</td>
                  <td>{batch.created_by_name ?? <span className="muted">–</span>}</td>
                  <td>
                    {t(`source.${batch.source}`)}
                    {batch.source_file ? <span className="muted"> · {batch.source_file.name}</span> : null}
                  </td>
                  <td className="num">{t("countCell", { count: batch.created_count, updated: batch.updated_count })}</td>
                  <td>{statusBadge(batch)}</td>
                  <td>
                    {batch.status === "active" && batch.created_count > 0 ? (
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
