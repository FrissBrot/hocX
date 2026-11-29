"use client";

import type { Route } from "next";
import Link from "next/link";
import { useTranslations } from "next-intl";

import { PhotosView } from "@/components/photos/photos-view";
import { formatMarkerRange, type TimeMarker } from "@/lib/photos/time-markers";

/** Fotos einer Aktivität: Kopf mit Zeitraum, Ort und Quelle, darunter die gefilterte Galerie. */
export function TimeMarkerPhotosView({ marker, canManage, canShare, canManageSettings }: {
  marker: TimeMarker; canManage: boolean; canShare: boolean; canManageSettings: boolean;
}) {
  const t = useTranslations("photos.activities");
  return (
    <div className="grid time-markers">
      <div className="page-header">
        <div>
          <Link className="upload-history-back" href={"/photos/activities" as Route}>{t("backToActivities")}</Link>
          <h1 className="page-title">{marker.title}</h1>
          <p className="muted">
            {formatMarkerRange(marker)}
            {marker.location ? ` · ${marker.location}` : ""}
            {marker.source_title ? ` · ${marker.source_title}` : ""}
          </p>
        </div>
        {marker.url ? (
          <div className="table-toolbar-actions">
            <a className="button-secondary" href={marker.url} target="_blank" rel="noopener noreferrer">{t("openInSource")}</a>
          </div>
        ) : null}
      </div>
      <PhotosView timeMarkerId={marker.id} canManage={canManage} canShare={canShare} canManageSettings={canManageSettings} />
    </div>
  );
}
