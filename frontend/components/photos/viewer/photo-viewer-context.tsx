"use client";

import type { Route } from "next";
import Link from "next/link";
import { ReactNode, useEffect, useState } from "react";
import { useLocale, useTranslations } from "next-intl";

import { browserApiFetch } from "@/lib/api/client";
import { formatPlaceLabel, type PhotoPlace } from "@/lib/photos/places";
import { activityLabel, formatMarkerRange, type FileTimeMarker } from "@/lib/photos/time-markers";
import { formatCaptureDateTime, formatDate } from "@/lib/utils/format";
import { isVideoItem } from "@/lib/utils/video";
import type { FileOverviewItem, StoredFileMetadata } from "@/types/api";
import { PhotoCaptureDateDialog } from "../photo-capture-date-dialog";
import { PhotoPlaceDialog } from "../photo-place-dialog";
import { PhotoViewerPlaceLink, searchTarget, type SearchPlaceHandler } from "./photo-viewer-place";
import { captureDateKind } from "./viewer-logic";

// Symbole der Kontextzeilen (24er-Raster wie PhotoActionIcon, Design «hocX Ablage Aktionen»)
const CONTEXT_ICONS = {
  clock: "M12 7v5l3 2M21 12a9 9 0 1 1-18 0 9 9 0 0 1 18 0Z",
  calendar: "M4 6h16v14H4zM4 10h16M8 3v4m8-4v4",
  flag: "M5 21V4M5 4h11l-2 4 2 4H5",
  place: "M12 21s-6.5-5.6-6.5-11a6.5 6.5 0 0 1 13 0c0 5.4-6.5 11-6.5 11ZM12 12.5a2.5 2.5 0 1 0 0-5 2.5 2.5 0 0 0 0 5Z",
} as const;

type Tone = "neutral" | "accent" | "warning";

/** Eine Kontextzeile: Symbol · Bezeichnung / Wert / Zusatz · eine kleine Aktion rechts. */
export function ContextRow({
  icon,
  tone = "neutral",
  label,
  value,
  empty = false,
  sub,
  action,
  testId,
}: {
  icon: keyof typeof CONTEXT_ICONS;
  tone?: Tone;
  label: string;
  value: ReactNode;
  empty?: boolean;
  sub?: ReactNode;
  action?: ReactNode;
  testId?: string;
}) {
  return (
    <div className={`photo-viewer-ctx-row photo-viewer-ctx-row-${tone}`} data-testid={testId}>
      <span className="photo-viewer-ctx-icon" aria-hidden="true">
        <svg viewBox="0 0 24 24" width="16" height="16" fill="none" stroke="currentColor" strokeWidth="1.9" strokeLinecap="round" strokeLinejoin="round">
          <path d={CONTEXT_ICONS[icon]} />
        </svg>
      </span>
      <span className="photo-viewer-ctx-main">
        <span className="photo-viewer-ctx-label">{label}</span>
        <span className={`photo-viewer-ctx-value${empty ? " photo-viewer-ctx-value-empty" : ""}`}>{value}</span>
        {sub ? <span className="photo-viewer-ctx-sub">{sub}</span> : null}
      </span>
      {action ? <span className="photo-viewer-ctx-action">{action}</span> : null}
    </div>
  );
}

/** Kontext der Foto-Ansicht (Design «hocX Ablage Aktionen», Teil Foto-Ansicht): Aufnahmedatum, Termin,
 * Aktivität (nur wenn zugeordnet) und Ort als ruhige Zeilen mit je einer Aktion rechts. Ersetzt die
 * Karten «Wann & wo» und die Zeilen «Bezug»/«Aktivität» aus «Details». */
export function PhotoViewerContext({
  item,
  metadata,
  place,
  canManage,
  onCaptureDateChanged,
  onSearchPlace,
  onPlaceChanged,
}: {
  item: FileOverviewItem;
  metadata: StoredFileMetadata | null;
  place: PhotoPlace | null | undefined;
  canManage: boolean;
  /** Aufnahmedatum im Dialog geändert (oder rückgängig gemacht): Metadaten neu laden. */
  onCaptureDateChanged: (fileId: string) => void;
  onSearchPlace?: SearchPlaceHandler;
  onPlaceChanged?: () => void;
}) {
  const t = useTranslations("photos.viewer");
  const video = isVideoItem(item);
  return (
    <section className="photo-viewer-section photo-viewer-ctx" aria-label={t("ctx.label")}>
      <CaptureDateRow key={`date-${item.id}`} item={item} metadata={metadata} onChanged={onCaptureDateChanged} />
      <EventRow item={item} />
      {/* Aktivität (Zeitmarker, 0355): gibt es nur für Fotos; lädt nach einer Datumskorrektur neu */}
      {video ? null : (
        <ActivityRow
          fileId={item.id}
          refreshKey={metadata && metadata.id === item.id ? `${metadata.capture_corrected_at ?? ""}|${metadata.exif_taken_at ?? ""}` : null}
        />
      )}
      <PlaceRow
        key={`place-${item.id}`}
        fileId={item.id}
        place={place}
        hasGps={Boolean(metadata?.gps)}
        canManage={canManage}
        onSearchPlace={onSearchPlace}
        onChanged={() => onPlaceChanged?.()}
      />
    </section>
  );
}

/** Aufnahmedatum: Herkunft (EXIF, geschätzt, korrigiert, unbekannt), Wert und «Ändern». Geändert wird im
 * Dialog «Aufnahmedatum ändern» der Galerie (Setzen, Termin, Verschieben, Zurücksetzen, Vorschau,
 * Rückgängig) - dieselbe Korrektur wie bisher (capture_date.py, das ursprüngliche Datum bleibt). */
function CaptureDateRow({ item, metadata: loaded, onChanged }: { item: FileOverviewItem; metadata: StoredFileMetadata | null; onChanged: (fileId: string) => void }) {
  const t = useTranslations("photos.viewer");
  const tc = useTranslations("photos.captureCorrection");
  const locale = useLocale();
  const [dialogOpen, setDialogOpen] = useState(false);
  // Nur die Metadaten DIESES Fotos (beim Blättern kommen sie verzögert)
  const metadata = loaded && loaded.id === item.id ? loaded : null;
  const dialog = dialogOpen ? (
    <PhotoCaptureDateDialog
      open
      fileIds={[item.id]}
      referenceItems={[item]}
      onClose={() => setDialogOpen(false)}
      onDone={() => onChanged(item.id)}
    />
  ) : null;

  if (!metadata) {
    return <ContextRow icon="clock" label={t("ctx.captureDate")} value="…" empty />;
  }
  const kind = captureDateKind(metadata);
  const corrected = metadata.capture_corrected_at;
  let value: string;
  if (kind === "corrected" && corrected) {
    value = metadata.capture_corrected_has_time ? formatCaptureDateTime(corrected, null, locale) : formatDate(corrected.slice(0, 10));
  } else if (kind === "exif") value = formatCaptureDateTime(metadata.exif_taken_at, metadata.exif_taken_offset, locale);
  else if (kind === "estimated") value = formatDate(metadata.estimated_taken_on);
  else value = t("dateBox.unknownValue");

  // Zusatz: woher das Datum stammt bzw. was ursprünglich galt, und der Stand der Bilddatei (0203)
  const notes: string[] = [];
  if (kind === "corrected") {
    if (metadata.exif_taken_at) notes.push(tc("originalExif", { value: formatCaptureDateTime(metadata.exif_taken_at, metadata.exif_taken_offset, locale) }));
    else if (metadata.estimated_taken_on) notes.push(tc("originalEstimated", { value: formatDate(metadata.estimated_taken_on) }));
    else notes.push(tc("originalNone"));
  } else if (kind !== "exif") notes.push(t(`dateBox.${kind}Note`));
  // Anzeigedatum vom Termin einer Abgabe (1.19 B++): weich, gilt nur ohne Korrektur von Hand
  if (kind !== "corrected" && metadata.display_date) notes.push(t("dateBox.displayNote", { date: formatDate(metadata.display_date) }));
  const fileState = metadata.capture_file_state;
  if (fileState === "pending") notes.push(tc("fileStatePending"));
  else if (corrected && fileState === "written") notes.push(tc("fileStateWritten"));
  else if (corrected && fileState === "unsupported") notes.push(tc("fileStateUnsupported"));
  else if (corrected && fileState === "failed") notes.push(tc("fileStateFailed"));
  // Videos: die Korrektur wird nicht in die Datei geschrieben (anders als bei JPEG/HEIC).
  if (isVideoItem(item)) notes.push(t("video.captureDateHint"));

  return (
    <>
      <ContextRow
        icon="clock"
        tone={kind === "estimated" ? "warning" : kind === "corrected" ? "accent" : "neutral"}
        label={t("dateBox.kicker", { source: t(`dateBox.${kind}Kicker`) })}
        value={value}
        empty={kind === "unknown"}
        sub={notes.length > 0 ? notes.map((note) => <span key={note} className="photo-viewer-ctx-note">{note}</span>) : null}
        action={metadata.can_edit_capture_date ? (
          <button type="button" className="photo-viewer-ctx-link" aria-label={t("ctx.changeDate")} onClick={() => setDialogOpen(true)}>
            {t("dateBox.change")}
          </button>
        ) : null}
        testId="photo-viewer-ctx-date"
      />
      {dialog}
    </>
  );
}

/** Termin bzw. Bezug (Protokoll, Abgabe): Titel, Datum(sbereich), «Öffnen». */
function EventRow({ item }: { item: FileOverviewItem }) {
  const t = useTranslations("photos.viewer");
  const gallery = item.source === "gallery_upload";
  if (!gallery && !item.context_label) return null;
  const start = item.ref_date ? formatDate(item.ref_date) : "";
  const end = item.ref_end_date && item.ref_end_date !== item.ref_date ? formatDate(item.ref_end_date) : "";
  const range = start && end ? t("ctx.eventRange", { start, end }) : start;
  return (
    <ContextRow
      icon="calendar"
      label={gallery ? t("ctx.event") : t("refLabel")}
      value={item.context_label ?? t("ctx.noEvent")}
      empty={!item.context_label}
      sub={item.context_label && range ? range : null}
      action={item.context_label && item.ref_href ? (
        <Link className="photo-viewer-ctx-link" href={item.ref_href as Route} aria-label={t("ctx.openEvent", { title: item.context_label })}>
          {t("ctx.open")}
        </Link>
      ) : null}
      testId="photo-viewer-ctx-event"
    />
  );
}

/** Aktivität (Zeitmarker): automatisch die kürzesten Aktivitäten, die die Aufnahmezeit enthalten.
 * Parallele Programme bleiben eine Zeile (gemeinsamer Teil der Titel, sonst «A, B, +2»). Eine einzelne
 * Aktivität führt mit «n Fotos» zu ihrer Seite. Ohne Zuordnung oder ohne Leserecht keine Zeile. */
function ActivityRow({ fileId, refreshKey }: { fileId: string; refreshKey?: string | null }) {
  const t = useTranslations("photos.viewer");
  const tActivity = useTranslations("photos.activities.viewer");
  const [loaded, setLoaded] = useState<{ fileId: string; entries: FileTimeMarker[] } | null>(null);

  useEffect(() => {
    let active = true;
    browserApiFetch<FileTimeMarker[]>(`/api/stored-files/${fileId}/time-markers`).then(
      (result) => { if (active) setLoaded({ fileId, entries: Array.isArray(result) ? result : [] }); },
      () => { if (active) setLoaded({ fileId, entries: [] }); },
    );
    return () => { active = false; };
  }, [fileId, refreshKey]);

  // Beim Blättern keine Aktivität des vorigen Fotos zeigen
  const entries = loaded && loaded.fileId === fileId ? loaded.entries : [];
  const label = activityLabel(entries.map((entry) => entry.marker.title));
  if (!label || entries.length === 0) return null;
  const ranges = Array.from(new Set(entries.map((entry) => formatMarkerRange(entry.marker))));
  const text = label.kind === "title"
    ? label.title
    : label.more > 0 ? tActivity("moreTitles", { titles: label.titles.join(", "), count: label.more }) : label.titles.join(", "); // i18n-ok: Trennzeichen zwischen Titeln
  const single = entries.length === 1 ? entries[0].marker : null;
  return (
    <ContextRow
      icon="flag"
      tone="accent"
      label={tActivity("label")}
      value={text}
      sub={ranges.length === 1 ? ranges[0] : null}
      action={single ? (
        <Link
          className="photo-viewer-ctx-link"
          href={`/photos/activities/${single.id}` as Route}
          aria-label={t("ctx.activityPhotosLabel", { count: single.photo_count, title: single.title })}
        >
          {t("ctx.activityPhotos", { count: single.photo_count })}
        </Link>
      ) : null}
      testId="photo-viewer-ctx-activity"
    />
  );
}

/** Ort: Name (Klick sucht Fotos in der Umgebung) oder «Kein Ort»; rechts «Ort setzen»/«Ändern» (nur
 * ohne GPS und mit photos.manage), bei GPS-Orten «Umgebung». Koordinaten und Quellenangabe der
 * Ortsdaten stehen unter «Details». */
function PlaceRow({
  fileId,
  place,
  hasGps,
  canManage,
  onSearchPlace,
  onChanged,
}: {
  fileId: string;
  place: PhotoPlace | null | undefined;
  hasGps: boolean;
  canManage: boolean;
  onSearchPlace?: SearchPlaceHandler;
  onChanged: () => void;
}) {
  const t = useTranslations("photos.places");
  const tViewer = useTranslations("photos.viewer");
  const locale = useLocale();
  const [dialogOpen, setDialogOpen] = useState(false);
  const label = formatPlaceLabel(place, t, locale);
  const canSet = canManage && place?.source !== "gps";
  const source = place && label ? place.source : "none";
  const note = source === "gps" ? t("gpsNote") : source === "manual" ? t("manualNote") : hasGps ? t("noneGpsNote") : t("noneNote");
  const target = place && label ? searchTarget(place, locale) : null;

  let action: ReactNode = null;
  if (canSet) {
    action = (
      <button type="button" className="photo-viewer-ctx-link" aria-label={place ? t("change") : undefined} onClick={() => setDialogOpen(true)}>
        {place ? t("edit") : t("set")}
      </button>
    );
  } else if (target && onSearchPlace) {
    action = (
      <button
        type="button"
        className="photo-viewer-ctx-link"
        aria-label={t("searchAround")}
        title={t("searchAroundTitle", { place: label ?? target.label })}
        onClick={() => onSearchPlace(target.key, target.label, target.kind)}
      >
        {tViewer("ctx.nearby")}
      </button>
    );
  }

  return (
    <>
      <ContextRow
        icon="place"
        tone={source === "manual" ? "accent" : "neutral"}
        label={t("kicker", { source: source === "gps" ? t("sourceGps") : source === "manual" ? t("sourceManual") : t("sourceNone") })}
        value={label ? <PhotoViewerPlaceLink place={place ?? null} onSearchPlace={onSearchPlace} /> : t("none")}
        empty={!label}
        sub={note}
        action={action}
        testId="photo-viewer-ctx-place"
      />
      {dialogOpen ? (
        <PhotoPlaceDialog open fileIds={[fileId]} allowClear={place?.source === "manual"} onClose={() => setDialogOpen(false)} onDone={onChanged} />
      ) : null}
    </>
  );
}
