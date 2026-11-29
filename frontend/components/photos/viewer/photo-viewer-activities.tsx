"use client";

import type { Route } from "next";
import Link from "next/link";
import { useEffect, useState } from "react";
import { useTranslations } from "next-intl";

import { useToast } from "@/contexts/toast-context";
import { browserApiFetch } from "@/lib/api/client";
import { formatMarkerRange, type FileTimeMarker, type TimeMarkerLinkState } from "@/lib/photos/time-markers";

/**
 * Abschnitt «Aktivitäten» der Foto-Ansicht (Zeitmarker, hocX 1.7): die Aktivitäten, in deren
 * Zeitraum das Foto aufgenommen wurde. Mit «Aktivitäten verwalten» (time_markers.manage, vom Server
 * je Eintrag als `can_decide` gemeldet) lässt sich eine Zuordnung bestätigen
 * (bleibt auch nach einer Datumskorrektur) oder entfernen. Ohne Zuordnung und ohne Leserecht
 * (Abgabe-Fotos) erscheint der Abschnitt nicht. `refreshKey` lädt nach einer Datumskorrektur neu.
 */
export function PhotoViewerActivitiesSection({ fileId, refreshKey }: { fileId: string; refreshKey?: string | null }) {
  const t = useTranslations("photos.activities");
  const showToast = useToast();
  const [entries, setEntries] = useState<FileTimeMarker[]>([]);
  const [busy, setBusy] = useState(false);

  useEffect(() => {
    let active = true;
    browserApiFetch<FileTimeMarker[]>(`/api/stored-files/${fileId}/time-markers`).then(
      (result) => { if (active) setEntries(Array.isArray(result) ? result : []); },
      () => { if (active) setEntries([]); },
    );
    return () => { active = false; };
  }, [fileId, refreshKey]);

  async function decide(markerId: string, state: TimeMarkerLinkState) {
    if (busy) return;
    setBusy(true);
    try {
      const result = await browserApiFetch<FileTimeMarker[]>(`/api/stored-files/${fileId}/time-markers/${markerId}`, {
        method: "PUT", body: JSON.stringify({ state }),
      });
      setEntries((Array.isArray(result) ? result : []).filter((entry) => entry.state !== "rejected"));
    } catch {
      showToast(t("viewer.decideError"), "error");
    } finally {
      setBusy(false);
    }
  }

  if (entries.length === 0) return null;
  return (
    <section className="photo-viewer-section" aria-labelledby="pv-activities-title">
      <h2 className="photo-viewer-section-title" id="pv-activities-title">{t("viewer.title")}</h2>
      <ul className="photo-viewer-activities">
        {entries.map(({ marker, state, can_decide: canDecide }) => (
          <li key={marker.id} className="photo-viewer-activity">
            <div className="photo-viewer-activity-text">
              <Link className="photo-viewer-activity-title" href={`/photos/activities/${marker.id}` as Route}>{marker.title}</Link>
              <span className="photo-viewer-activity-time">
                {formatMarkerRange(marker)}
                {state === "confirmed" ? ` · ${t("viewer.confirmed")}` : ""}
              </span>
            </div>
            {canDecide ? (
              <div className="photo-viewer-activity-actions">
                {state === "auto" ? (
                  <button type="button" className="button-ghost" disabled={busy} onClick={() => void decide(marker.id, "confirmed")}>
                    {t("viewer.confirm")}
                  </button>
                ) : null}
                <button type="button" className="button-ghost" disabled={busy} aria-label={t("viewer.removeLabel", { title: marker.title })} onClick={() => void decide(marker.id, "rejected")}>
                  {t("viewer.remove")}
                </button>
              </div>
            ) : null}
          </li>
        ))}
      </ul>
    </section>
  );
}
