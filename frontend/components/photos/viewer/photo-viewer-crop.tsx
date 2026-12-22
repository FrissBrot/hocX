"use client";

import { useEffect, useState } from "react";
import { useTranslations } from "next-intl";

import { Badge, type BadgeVariant } from "@/components/ui/badge";
import { useToast } from "@/contexts/toast-context";
import { browserApiBaseUrl, browserApiFetch } from "@/lib/api/client";
import type { DocumentCrop } from "@/types/api";

const STATUS_VARIANT: Record<DocumentCrop["status"], BadgeVariant> = {
  proposed: "info",
  accepted: "success",
  adjusted: "success",
  rejected: "neutral",
};

/**
 * Zuschnitt-Vorschlag (1.19 B+) für Bilder aus Dateien/Abgaben mit Texterkennung: hocX hat den Rand
 * erkannt, entzerrt und zugeschnitten und liest den Text daraus. Das Original bleibt unverändert.
 * Minimal: Vorschau, Status, «Übernehmen» / «Verwerfen» (Ecken anpassen bietet nur die API - eigenes
 * Design steht aus). Ohne Vorschlag (404) erscheint nichts.
 */
export function PhotoViewerCrop({ documentId, canManage }: { documentId: string | null | undefined; canManage: boolean }) {
  const t = useTranslations("photos.viewer.crop");
  const showToast = useToast();
  const [crop, setCrop] = useState<DocumentCrop | null>(null);
  const [busy, setBusy] = useState(false);

  useEffect(() => {
    let cancelled = false;
    setCrop(null);
    if (!documentId) return;
    browserApiFetch<DocumentCrop>(`/api/documents/${documentId}/crop`)
      .then((loaded) => { if (!cancelled) setCrop(loaded); })
      .catch(() => { if (!cancelled) setCrop(null); });
    return () => { cancelled = true; };
  }, [documentId]);

  if (!documentId || !crop) return null;

  async function decide(action: "accept" | "reject") {
    setBusy(true);
    try {
      const updated = await browserApiFetch<DocumentCrop>(`/api/documents/${documentId}/crop`, {
        method: "POST",
        body: JSON.stringify({ action }),
      });
      setCrop(updated);
      showToast(t(action === "accept" ? "accepted" : "rejected"), "success");
    } catch {
      showToast(t("error"), "error");
    } finally {
      setBusy(false);
    }
  }

  return (
    <section className="photo-viewer-section" aria-labelledby="pv-crop-title">
      <div className="photo-viewer-section-head">
        <h2 className="photo-viewer-section-title" id="pv-crop-title">{t("title")}</h2>
        <Badge variant={STATUS_VARIANT[crop.status]}>{t(`status.${crop.status}`)}</Badge>
      </div>
      <p className="photo-viewer-field-hint">{crop.processing ? t("processing") : t("hint")}</p>
      {crop.preview_url ? (
        <img className="photo-viewer-crop-preview" src={`${browserApiBaseUrl}${crop.preview_url}`} alt={t("previewAlt")} loading="lazy" decoding="async" />
      ) : null}
      {canManage && crop.status === "proposed" ? (
        <div className="photo-viewer-crop-actions">
          <button type="button" className="button-primary" disabled={busy} onClick={() => void decide("accept")}>{t("accept")}</button>
          <button type="button" className="button-secondary" disabled={busy} onClick={() => void decide("reject")}>{t("reject")}</button>
        </div>
      ) : null}
    </section>
  );
}
