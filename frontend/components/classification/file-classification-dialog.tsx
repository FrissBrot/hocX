"use client";

import { useTranslations } from "next-intl";

import { ClassificationDialog } from "@/components/classification/classification-dialog";
import { useToast } from "@/contexts/toast-context";
import { browserApiFetch } from "@/lib/api/client";

// Grösse je Aufruf wie bei den übrigen Mehrfachaktionen der Dateien
const CHUNK = 200;

type BulkResult = { updated_ids: string[]; skipped_ids: string[]; unchanged_ids: string[] };

/**
 * Stufe einer oder mehrerer Dateien bzw. Bilder ändern (1.16, K5) - Ablage, Galerie und Abgaben,
 * einzeln (Detailansicht) und per Mehrfachauswahl. Dateien mit Protokollbezug und Exporte folgen
 * ihrem Zusammenhang; das Backend lässt sie aus (Hinweis im Toast).
 */
export function FileClassificationDialog({
  open,
  fileIds,
  current,
  onClose,
  onDone,
  objectName,
}: {
  open: boolean;
  fileIds: string[];
  /** Dateiname im Kopf (eine Datei) */
  objectName?: string;
  /** Gewählte Stufe (eine Datei) bzw. `null` bei Mehrfachauswahl */
  current: number | null;
  onClose: () => void;
  onDone?: (level: number, updatedIds: string[]) => void;
}) {
  const t = useTranslations("files.classification");
  const showToast = useToast();

  async function submit(level: number, reason: string | null) {
    const updated: string[] = [];
    let skipped = 0;
    for (let start = 0; start < fileIds.length; start += CHUNK) {
      const result = await browserApiFetch<BulkResult>("/api/files/bulk-classification", {
        method: "POST",
        body: JSON.stringify({ file_ids: fileIds.slice(start, start + CHUNK), classification: level, reason }),
        stepUpDescription: t("stepUpDescription"),
      });
      updated.push(...(result?.updated_ids ?? []));
      skipped += result?.skipped_ids.length ?? 0;
    }
    if (updated.length > 0) showToast(t("savedToast", { count: updated.length }), "success");
    if (skipped > 0) showToast(t("skippedToast", { count: skipped }), "info");
    onDone?.(level, updated);
  }

  return (
    <ClassificationDialog
      open={open}
      onClose={onClose}
      title={fileIds.length > 1 ? t("bulkTitle", { count: fileIds.length }) : undefined}
      objectName={fileIds.length === 1 ? objectName : undefined}
      description={t("fileDescription")}
      current={current}
      onSubmit={submit}
    />
  );
}
