"use client";

import { useState } from "react";
import { useLocale, useTranslations } from "next-intl";

import { formatPlaceLabel, PhotoPlace, regionLabel } from "@/lib/photos/places";

import { PhotoActionIcon } from "../photo-action-icon";
import { PhotoPlaceDialog } from "../photo-place-dialog";

export type SearchPlaceHandler = (key: string, label: string, kind: string | null) => void;

function searchTarget(place: PhotoPlace, locale: string): { key: string; kind: string | null; label: string } | null {
  if (!place.key) return null;
  const label = place.name ?? regionLabel(place.locality_name, place.admin1_code, place.country_code, locale) ?? "";
  return { key: place.key, kind: place.name ? place.kind : place.locality_kind, label };
}

/** Ort unter dem Dateinamen der Foto-Ansicht; ein Klick sucht Fotos in der Umgebung. */
export function PhotoViewerPlaceLink({ place, onSearchPlace }: { place: PhotoPlace | null | undefined; onSearchPlace?: SearchPlaceHandler }) {
  const t = useTranslations("photos.places");
  const locale = useLocale();
  const label = formatPlaceLabel(place, t, locale);
  if (!place || !label) return null;
  const target = searchTarget(place, locale);
  if (!onSearchPlace || !target) {
    return (
      <span className="photo-viewer-place" title={label}>
        <PhotoActionIcon name="place" />
        <span className="photo-viewer-place-label">{label}</span>
      </span>
    );
  }
  return (
    <button
      type="button"
      className="photo-viewer-place"
      title={t("searchAroundTitle", { place: label })}
      onClick={() => onSearchPlace(target.key, target.label, target.kind)}
    >
      <PhotoActionIcon name="place" />
      <span className="photo-viewer-place-label">{label}</span>
    </button>
  );
}

/** Karte «Ort» unter «Wann & wo» der Seitenleiste, gleich aufgebaut wie das Aufnahmedatum
 * (Herkunft · Wert · Aktion · Notiz): Fotos in der Umgebung zeigen, Ort von Hand setzen (nur ohne
 * GPS, photos.manage). Koordinaten und Quellenangabe der Ortsdaten stehen unter «Details». */
export function PhotoViewerPlaceBox({
  fileId,
  place,
  hasGps,
  canManage,
  onSearchPlace,
  onChanged,
}: {
  fileId: string;
  place: PhotoPlace | null | undefined;
  /** Die Datei hat GPS-Koordinaten (für die Notiz, wenn dazu kein Ort bekannt ist). */
  hasGps: boolean;
  canManage: boolean;
  onSearchPlace?: SearchPlaceHandler;
  onChanged: () => void;
}) {
  const t = useTranslations("photos.places");
  const locale = useLocale();
  const [dialogOpen, setDialogOpen] = useState(false);
  const label = formatPlaceLabel(place, t, locale);
  const target = place ? searchTarget(place, locale) : null;
  const canSet = canManage && place?.source !== "gps";
  const source = place && label ? place.source : "none";
  const note = source === "gps" ? t("gpsNote") : source === "manual" ? t("manualNote") : hasGps ? t("noneGpsNote") : t("noneNote");
  return (
    <div className={`photo-date-box photo-place-box photo-place-box-${source}`}>
      <div className="photo-date-box-head">
        <span className="photo-date-box-kicker">
          <PhotoActionIcon name="place" />
          {t("kicker", { source: source === "gps" ? t("sourceGps") : source === "manual" ? t("sourceManual") : t("sourceNone") })}
        </span>
        {canSet ? (
          <button
            type="button"
            className="photo-date-box-action"
            aria-label={place ? t("change") : undefined}
            onClick={() => setDialogOpen(true)}
          >
            {place ? t("edit") : t("set")}
          </button>
        ) : null}
      </div>
      <strong className="photo-date-box-value photo-place-box-value">{label ?? t("none")}</strong>
      {label && target && onSearchPlace ? (
        <button type="button" className="button-secondary photo-place-box-search" onClick={() => onSearchPlace(target.key, target.label, target.kind)}>
          <PhotoActionIcon name="search" />
          {t("searchAround")}
        </button>
      ) : null}
      <span className="photo-date-box-note">{note}</span>
      {dialogOpen ? (
        <PhotoPlaceDialog
          open
          fileIds={[fileId]}
          allowClear={place?.source === "manual"}
          onClose={() => setDialogOpen(false)}
          onDone={onChanged}
        />
      ) : null}
    </div>
  );
}
