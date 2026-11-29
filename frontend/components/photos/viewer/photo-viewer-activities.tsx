"use client";

import type { Route } from "next";
import Link from "next/link";
import { useEffect, useState } from "react";
import { useTranslations } from "next-intl";

import { browserApiFetch } from "@/lib/api/client";
import { formatMarkerRange, type FileTimeMarker } from "@/lib/photos/time-markers";

/**
 * Aktivität des Fotos (Zeitmarker, 0355) als Zeile im Abschnitt «Details» der Foto-Ansicht - gleich
 * wie der Termin (Zeile «Bezug»): nur Anzeige, keine Knöpfe. Die Zuordnung ist automatisch (genau
 * eine Aktivität, die kleinste, die die Aufnahmezeit enthält); fest zuordnen wie beim Termin in der
 * Mehrfachauswahl («Aktivität»). Ohne Zuordnung oder ohne Leserecht erscheint die Zeile nicht.
 * `refreshKey` lädt nach einer Datumskorrektur neu.
 */
export function PhotoViewerActivityDetail({ fileId, refreshKey }: { fileId: string; refreshKey?: string | null }) {
  const t = useTranslations("photos.activities.viewer");
  const [entry, setEntry] = useState<FileTimeMarker | null>(null);

  useEffect(() => {
    let active = true;
    browserApiFetch<FileTimeMarker[]>(`/api/stored-files/${fileId}/time-markers`).then(
      (result) => { if (active) setEntry(Array.isArray(result) && result.length > 0 ? result[0] : null); },
      () => { if (active) setEntry(null); },
    );
    return () => { active = false; };
  }, [fileId, refreshKey]);

  if (!entry) return null;
  const { marker } = entry;
  return (
    <div className="photo-viewer-details-wide">
      <dt>{t("label")}</dt>
      <dd>
        <Link href={`/photos/activities/${marker.id}` as Route}>{marker.title}</Link>
        {` · ${formatMarkerRange(marker)}`}
      </dd>
    </div>
  );
}
