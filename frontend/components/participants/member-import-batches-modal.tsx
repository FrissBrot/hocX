"use client";

import { useCallback, useEffect, useState } from "react";
import { useLocale, useTranslations } from "next-intl";

import { useMemberImportUndo } from "@/components/assistant/member-import";
import { Badge } from "@/components/ui/badge";
import { DataTable } from "@/components/ui/data-table";
import { LoadState } from "@/components/ui/load-state";
import { Modal } from "@/components/ui/modal";
import { useToast } from "@/contexts/toast-context";
import { browserApiFetch } from "@/lib/api/client";
import { apiErrorMessage } from "@/lib/api/error-message";
import { formatDate, formatDateTime } from "@/lib/utils/format";

type MemberImportBatch = {
  id: string; created_at: string; created_by_name: string | null; source: string; created_count: number; updated_count: number;
  skipped_count: number; status: "active" | "undone" | "expired"; undone_count: number | null; undo_until: string;
};

/**
 * Mitglieder-Importe der Personenseite (1.20 I8): Stapel der Importe über den Assistenten und «Rückgängig» innerhalb von
 * 30 Tagen (Rückfrage zeigt, was gelöscht bzw. zurückgesetzt wird und was bleibt). Recht «Personen verwalten».
 */
export function MemberImportBatchesModal({ open, onClose, onUndone }: { open: boolean; onClose: () => void; onUndone: () => void }) {
  const t = useTranslations("memberImport.batches");
  const tCommon = useTranslations("common");
  const locale = useLocale();
  const showToast = useToast();
  const undoBatch = useMemberImportUndo();
  const [batches, setBatches] = useState<MemberImportBatch[] | null>(null);
  const [failed, setFailed] = useState(false);
  const [busy, setBusy] = useState(false);

  const load = useCallback(() => {
    setFailed(false);
    browserApiFetch<MemberImportBatch[]>("/api/member-imports").then(setBatches).catch(() => setFailed(true));
  }, []);

  useEffect(() => {
    if (open) load();
  }, [open, load]);

  async function undo(batchId: string) {
    setBusy(true);
    try {
      const result = await undoBatch(batchId);
      if (result) {
        showToast(t("undone", { deleted: result.deleted_count, restored: result.restored_count }), "success");
        onUndone();
      }
      load();
    } catch (error) {
      showToast(apiErrorMessage(error, tCommon, "csvImportErrors", t("undoFailed")), "error");
    } finally {
      setBusy(false);
    }
  }

  function statusBadge(batch: MemberImportBatch) {
    if (batch.status === "undone") return <Badge variant="neutral">{t("status.undone")}</Badge>;
    if (batch.status === "expired") return <Badge variant="neutral">{t("status.expired")}</Badge>;
    return <Badge variant="success">{t("status.active", { date: formatDate(batch.undo_until) })}</Badge>;
  }

  return (
    <Modal open={open} onClose={onClose} title={t("title")} description={t("intro")} size="wide">
      <div className="grid">
        {batches === null ? (
          <LoadState failed={failed} onRetry={load} />
        ) : (
          <DataTable columns={[t("date"), t("by"), t("counts"), t("statusLabel"), ""]} emptyMessage={t("empty")}>
            {batches.map((batch) => (
              <tr key={batch.id}>
                <td>{formatDateTime(batch.created_at, locale)}</td>
                <td>{batch.created_by_name ?? <span className="muted">–</span>}</td>
                <td className="num">{t("countsValue", { created: batch.created_count, updated: batch.updated_count })}</td>
                <td>{statusBadge(batch)}</td>
                <td>
                  {batch.status === "active" ? (
                    <button type="button" className="button-secondary" disabled={busy} onClick={() => void undo(batch.id)}>{t("undo")}</button>
                  ) : null}
                </td>
              </tr>
            ))}
          </DataTable>
        )}
      </div>
    </Modal>
  );
}
