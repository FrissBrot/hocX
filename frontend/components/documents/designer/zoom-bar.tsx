"use client";

// Zoomleiste unten auf der Arbeitsfläche (Design 45feb388e3e2): − / Prozent / + / An Breite anpassen.
// Drei Knöpfe, alle per Tab erreichbar; Strg+Mausrad bleibt beim Browser.

import { useTranslations } from "next-intl";

import { StudioIcon } from "@/components/documents/designer/studio-icons";

export const ZOOM_MIN = 0.4;
export const ZOOM_MAX = 2;

export function stepZoom(zoom: number, delta: number): number {
  return Math.min(ZOOM_MAX, Math.max(ZOOM_MIN, Math.round((zoom + delta) * 10) / 10));
}

export function ZoomBar({ zoom, onZoom, onFit }: { zoom: number; onZoom: (zoom: number) => void; onFit: () => void }) {
  const t = useTranslations("documentStudio");
  return (
    <div className="studio-zoombar" role="group" aria-label={t("workspace.zoom.label")}>
      <button type="button" className="button-ghost button-icon" aria-label={t("toolbar.zoomOut")} title={t("toolbar.zoomOut")} disabled={zoom <= ZOOM_MIN} onClick={() => onZoom(stepZoom(zoom, -0.1))}>
        <StudioIcon name="minus" />
      </button>
      <span className="studio-zoombar-value num" aria-live="polite">
        {t("workspace.zoom.value", { percent: Math.round(zoom * 100) })}
      </span>
      <button type="button" className="button-ghost button-icon" aria-label={t("toolbar.zoomIn")} title={t("toolbar.zoomIn")} disabled={zoom >= ZOOM_MAX} onClick={() => onZoom(stepZoom(zoom, 0.1))}>
        <StudioIcon name="plus" />
      </button>
      <span className="studio-toolbar-divider" aria-hidden="true" />
      <button type="button" className="button-ghost button-icon" aria-label={t("workspace.zoom.fit")} title={t("workspace.zoom.fit")} onClick={onFit}>
        <StudioIcon name="fitWidth" />
      </button>
    </div>
  );
}
