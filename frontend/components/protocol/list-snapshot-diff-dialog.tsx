"use client";

import { useEffect, useMemo, useState } from "react";
import { useTranslations } from "next-intl";

import { Badge, type BadgeVariant } from "@/components/ui/badge";
import { Modal } from "@/components/ui/modal";
import { browserApiFetch } from "@/lib/api/client";
import { diffWholeListSnapshot, type ListDiffChange } from "@/lib/protocol/list-snapshot-diff";
import { formatDateTime } from "@/lib/utils/format";
import type { WholeListSnapshot } from "@/types/api";

// «Daten aktualisieren · Änderungen prüfen» (Design 1.19): zeigt vor dem Aktualisieren, welche
// Einträge sich seit der Momentaufnahme geändert haben. Die Vorschau schreibt nichts; erst
// «Änderungen übernehmen» ruft das bestehende Aktualisieren auf (mit Rückgängig).

type Preview = {
  list_snapshot: WholeListSnapshot | null;
  participant_names?: Record<string, string>;
  list_changed_at: string | null;
};

type Props = {
  blockId: string;
  title: string;
  current: WholeListSnapshot | undefined;
  /** Namen aus dem Block (gleiche Übersetzung wie die Vorschau) */
  participantNames?: Record<string, string>;
  onClose: () => void;
  onConfirm: () => void;
};

const CHANGE_VARIANT: Record<ListDiffChange, BadgeVariant> = { changed: "warning", added: "success", removed: "danger" };

export function ListSnapshotDiffDialog({ blockId, title, current, participantNames, onClose, onConfirm }: Props) {
  const t = useTranslations("protocols.editor.blocks.listDiff");
  const tCommon = useTranslations("common");
  const [preview, setPreview] = useState<Preview | null>(null);
  const [failed, setFailed] = useState(false);

  useEffect(() => {
    let cancelled = false;
    browserApiFetch<Preview>(`/api/protocol-element-blocks/${blockId}/list-snapshot/preview`)
      .then((result) => { if (!cancelled) setPreview(result); })
      .catch(() => { if (!cancelled) setFailed(true); });
    return () => { cancelled = true; };
  }, [blockId]);

  const diff = useMemo(() => {
    if (!preview?.list_snapshot) return null;
    const names = { ...(participantNames ?? {}), ...(preview.participant_names ?? {}) };
    return diffWholeListSnapshot(current, preview.list_snapshot, names, { yes: tCommon("yes"), no: tCommon("no") });
  }, [preview, current, participantNames, tCommon]);

  const syncedAt = (current as (WholeListSnapshot & { synced_at?: string }) | undefined)?.synced_at;
  const changeCount = diff?.rows.length ?? 0;

  return (
    <Modal
      open
      title={t("title", { title })}
      onClose={onClose}
      size="wide"
      icon="reverse"
      footer={
        <>
          <button type="button" className="button-ghost" onClick={onClose}>{t("cancel")}</button>
          <button type="button" className="button-primary" disabled={!diff} onClick={onConfirm}>
            {t("confirm", { count: Math.max(changeCount, 1) })}
          </button>
        </>
      }
    >
      {syncedAt || preview?.list_changed_at ? (
        <p className="field-help list-diff-meta">
          {syncedAt ? <span>{t("syncedAt", { date: formatDateTime(syncedAt) })}</span> : null}
          {preview?.list_changed_at ? <span>{t("changedAt", { date: formatDateTime(preview.list_changed_at) })}</span> : null}
        </p>
      ) : null}
      {failed ? <p role="alert">{t("failed")}</p> : null}
      {!failed && !diff ? <p className="muted" role="status">{t("loading")}</p> : null}
      {diff && !diff.rows.length ? <p className="muted">{t("noChanges")}</p> : null}
      {diff && diff.rows.length ? (
        <div className="table-shell list-diff-shell">
          <table className="data-table list-diff-table">
            <thead>
              <tr>
                <th scope="col">{t("change")}</th>
                <th scope="col">{diff.labelColumn?.title ?? t("entry")}</th>
                {diff.columns.map((column) => (
                  <ColumnHeads key={column.id} title={column.title} before={t("before", { column: column.title })} after={t("after", { column: column.title })} />
                ))}
              </tr>
            </thead>
            <tbody>
              {diff.rows.map((row) => (
                <tr key={row.id}>
                  <td><Badge variant={CHANGE_VARIANT[row.change]}>{t(`kind.${row.change}`)}</Badge></td>
                  <th scope="row">{row.label}</th>
                  {diff.columns.map((column) => {
                    const old = row.before[column.id] ?? "";
                    const now = row.after[column.id] ?? "";
                    const differs = old !== now;
                    return [
                      <td key={`${column.id}-before`}>{old ? (differs ? <del>{old}</del> : old) : "—"}</td>,
                      <td key={`${column.id}-after`}>{now ? (differs ? <strong>{now}</strong> : now) : "—"}</td>,
                    ];
                  })}
                </tr>
              ))}
            </tbody>
          </table>
        </div>
      ) : null}
      {diff ? (
        <p className="field-help">
          {diff.unchanged ? `${t("unchanged", { count: diff.unchanged })} ` : null}
          {t("pdfHint")}
        </p>
      ) : null}
    </Modal>
  );
}

function ColumnHeads({ before, after }: { title: string; before: string; after: string }) {
  return (
    <>
      <th scope="col">{before}</th>
      <th scope="col">{after}</th>
    </>
  );
}
