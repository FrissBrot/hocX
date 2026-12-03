"use client";

import { useLocale, useTranslations } from "next-intl";

import { formatPlaceLabel, PhotoPlace, regionLabel } from "@/lib/photos/places";

import { PhotoActionIcon } from "../photo-action-icon";

export type SearchPlaceHandler = (key: string, label: string, kind: string | null) => void;

export function searchTarget(place: PhotoPlace, locale: string): { key: string; kind: string | null; label: string } | null {
  if (!place.key) return null;
  const label = place.name ?? regionLabel(place.locality_name, place.admin1_code, place.country_code, locale) ?? "";
  return { key: place.key, kind: place.name ? place.kind : place.locality_kind, label };
}

/** Ortsname in der Zeile «Ort» der Foto-Ansicht; ein Klick sucht Fotos in der Umgebung. */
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
