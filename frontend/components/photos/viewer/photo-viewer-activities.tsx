"use client";

import type { Route } from "next";
import Link from "next/link";
import { useEffect, useState } from "react";
import { useTranslations } from "next-intl";

import { browserApiFetch } from "@/lib/api/client";
import { activityLabel, formatMarkerRange, type FileTimeMarker } from "@/lib/photos/time-markers";

/**
 * Aktivität des Fotos (Zeitmarker, 0355) als Zeile im Abschnitt «Details» der Foto-Ansicht - gleich
 * wie der Termin (Zeile «Bezug»): nur Anzeige, keine Knöpfe. Die Zuordnung ist automatisch (die
 * kürzesten Aktivitäten, die die Aufnahmezeit enthalten); fest zuordnen wie beim Termin in der
 * Mehrfachauswahl («Aktivität»). Parallele Programme (mehrere gleich kurze) bleiben eine Zeile:
 * gemeinsamer Teil der Titel (`activityLabel`), sonst «A, B, +2». Eine einzelne Aktivität ist ein
 * Link auf ihre Seite. Ohne Zuordnung oder ohne Leserecht erscheint die Zeile nicht.
 * `refreshKey` lädt nach einer Datumskorrektur neu.
 */
export function PhotoViewerActivityDetail({ fileId, refreshKey }: { fileId: string; refreshKey?: string | null }) {
  const t = useTranslations("photos.activities.viewer");
  const [entries, setEntries] = useState<FileTimeMarker[]>([]);

  useEffect(() => {
    let active = true;
    browserApiFetch<FileTimeMarker[]>(`/api/stored-files/${fileId}/time-markers`).then(
      (result) => { if (active) setEntries(Array.isArray(result) ? result : []); },
      () => { if (active) setEntries([]); },
    );
    return () => { active = false; };
  }, [fileId, refreshKey]);

  const label = activityLabel(entries.map((entry) => entry.marker.title));
  if (!label || entries.length === 0) return null;
  const ranges = Array.from(new Set(entries.map((entry) => formatMarkerRange(entry.marker))));
  const text = label.kind === "title"
    ? label.title
    : label.more > 0 ? t("moreTitles", { titles: label.titles.join(", "), count: label.more }) : label.titles.join(", "); // i18n-ok: Trennzeichen zwischen Titeln
  return (
    <div className="photo-viewer-details-wide">
      <dt>{t("label")}</dt>
      <dd>
        {entries.length === 1 ? <Link href={`/photos/activities/${entries[0].marker.id}` as Route}>{text}</Link> : text}
        {ranges.length === 1 ? ` · ${ranges[0]}` : ""}
      </dd>
    </div>
  );
}
