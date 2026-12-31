"use client";

// Texterkennung-Status einer Datei (1.19, Design Nr. 85): sechs Zustände, immer Symbol und Wort;
// bei «nicht lesbar» steht der Grund darunter. Quelle: Kurzstatus des Dokuments im Dateien-Tab
// (extraction_status = Ergebnis der Extraktion bzw. Stand des Auftrags) oder die gezeigte Version.
import { useTranslations } from "next-intl";

import { Badge, type BadgeVariant } from "@/components/ui/badge";
import type { DocumentSummary, DocumentVersionRead, FileOverviewItem } from "@/types/api";

export type TextStatusKey = "searchable" | "reading" | "waiting" | "noText" | "unreadable" | "notPlanned";

const VARIANT: Record<TextStatusKey, BadgeVariant> = {
  searchable: "success",
  reading: "info",
  waiting: "neutral",
  noText: "neutral",
  unreadable: "warning",
  notPlanned: "neutral",
};

// Feste Gründe aus dem Backend (document_read_service.EXTRACTION_REASONS)
const REASONS = new Set(["too_many_pages_for_ocr", "image_too_large_for_ocr", "ocr_unavailable", "input_too_large"]);

export function textStatusFromExtraction(status: string | null | undefined): TextStatusKey {
  switch (status) {
    case "ready":
      return "searchable";
    case "running":
      return "reading";
    case "queued":
      return "waiting";
    case "empty":
      return "noText";
    case "ocr_required":
    case "failed":
    case "blocked":
      return "unreadable";
    default:
      return "notPlanned";
  }
}

export function textStatusOf(item: Pick<FileOverviewItem, "document" | "document_pending">): { key: TextStatusKey; reason: string | null } {
  const document: DocumentSummary | null | undefined = item.document;
  if (!document) return { key: item.document_pending ? "waiting" : "notPlanned", reason: null };
  const key = textStatusFromExtraction(document.extraction_status);
  const reason = key === "unreadable" ? reasonCode(document.extraction_status === "blocked" ? "blocked" : document.extraction_reason) : null;
  return { key, reason };
}

export function textStatusOfVersion(version: DocumentVersionRead): { key: TextStatusKey; reason: string | null } {
  const key = textStatusFromExtraction(version.extraction?.status ?? version.extract_job.status);
  const reason = key === "unreadable" ? reasonCode(version.extract_job.status === "blocked" ? "blocked" : version.extraction?.error) : null;
  return { key, reason };
}

function reasonCode(code: string | null | undefined): string | null {
  if (code === "blocked") return "blocked";
  return code && REASONS.has(code) ? code : null;
}

/** Badge «durchsuchbar», «wird gelesen» … und bei «nicht lesbar» der Grund klein darunter. */
export function TextStatusBadge({ status, showReason = true }: { status: { key: TextStatusKey; reason: string | null }; showReason?: boolean }) {
  const t = useTranslations("files.textStatus");
  return (
    <span className="file-text-status">
      <Badge variant={VARIANT[status.key]} dot>{t(`label.${status.key}`)}</Badge>
      {showReason && status.key === "unreadable" ? (
        <span className="file-text-status-reason">{t(`reasonShort.${status.reason ?? "unknown"}`)}</span>
      ) : null}
    </span>
  );
}
