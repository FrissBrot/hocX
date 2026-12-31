"use client";

import { useTranslations } from "next-intl";

import { ActionIcon } from "@/components/ui/action-icons";
import { Badge } from "@/components/ui/badge";

// Stand einer eingebundenen Liste (Design 1.19 «Daten aktualisiert»): «Liste geändert» mit
// «Daten aktualisieren», nach dem Aktualisieren «Aktualisiert» mit «Rückgängig». Steht im
// Blockkopf bzw. über dem Inhalt; Status immer als Text, nie nur über die Farbe.

type Props = {
  /** Die Liste hat sich seit der Momentaufnahme geändert */
  stale: boolean;
  /** Es gibt einen vorherigen Stand («Rückgängig») */
  canUndo?: boolean;
  onRefresh?: () => void;
  onUndo?: () => void;
};

export function ListSnapshotStatus({ stale, canUndo = false, onRefresh, onUndo }: Props) {
  const t = useTranslations("protocols");
  const showUndo = canUndo && Boolean(onUndo);
  if (!stale && !showUndo) return null;
  return (
    <span className="list-snapshot-status">
      {stale ? (
        <Badge variant="warning" dot>{t("editor.blocks.listStatus.changed")}</Badge>
      ) : (
        <Badge variant="success"><ActionIcon name="check" aria-hidden="true" /> {t("editor.blocks.listStatus.updated")}</Badge>
      )}
      {stale && onRefresh ? (
        <button type="button" className="list-snapshot-refresh-button" onClick={onRefresh}>
          {t("refreshDataAction")}
        </button>
      ) : null}
      {showUndo ? (
        <button type="button" className="list-snapshot-undo-button" onClick={onUndo}>
          {t("undoAction")}
        </button>
      ) : null}
    </span>
  );
}
