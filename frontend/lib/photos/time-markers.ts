// Aktivitäten (Zeitmarker, hocX 1.7): Typen und Zeit-Hilfen. Zeiten sind Wanduhrzeit ohne Zone
// («2026-07-12T14:00», backend schemas/connections.py) und werden nie über `Date` in die Zone des
// Browsers umgerechnet - sonst stünde eine Aktivität für Reisende eine Stunde daneben.

import { formatDate } from "@/lib/utils/format";

export type TimeMarkerKind = "period" | "day" | "activity" | "event" | "other";
/** Zuordnung Foto → Aktivität (0355): automatisch (kleinste passende) oder fest (Mehrfachauswahl). */
export type TimeMarkerLinkState = "auto" | "manual";

export type TimeMarker = {
  id: string;
  origin: "external" | "manual" | "csv";
  kind: TimeMarkerKind;
  title: string;
  description: string | null;
  location: string | null;
  url: string | null;
  starts_at: string;
  ends_at: string;
  all_day: boolean;
  tz: string;
  source_id: string | null;
  source_title: string | null;
  provider: string | null;
  photo_count: number;
  metadata: Record<string, unknown>;
  editable: boolean;
};

export type TimeMarkerPage = { items: TimeMarker[]; total: number };
export type TimeMarkerSource = { id: string; title: string; provider: string; connection_name: string };
/** Aktivität eines Fotos (GET /api/stored-files/{id}/time-markers: höchstens ein Eintrag). */
export type FileTimeMarker = { marker: TimeMarker; state: TimeMarkerLinkState };

/** Kalendertag um `days` verschieben (reine Datumsrechnung in UTC, ohne Zeitzone). */
export function shiftIsoDay(day: string, days: number): string {
  const [year, month, date] = day.split("-").map(Number);
  return new Date(Date.UTC(year, month - 1, date + days)).toISOString().slice(0, 10);
}

/** Letzter Tag eines ganztägigen Markers: das Ende ist exklusiv (Folgetag 00:00). */
export function lastAllDayDate(marker: Pick<TimeMarker, "starts_at" | "ends_at">): string {
  const last = shiftIsoDay(marker.ends_at.slice(0, 10), -1);
  const first = marker.starts_at.slice(0, 10);
  return last < first ? first : last;
}

/** «12.07.2026, 14:00–16:30», über Mitternacht mit beiden Daten, ganztägig nur Datum(sbereich). */
export function formatMarkerRange(marker: Pick<TimeMarker, "starts_at" | "ends_at" | "all_day">): string {
  const startDay = marker.starts_at.slice(0, 10);
  const endDay = marker.ends_at.slice(0, 10);
  if (marker.all_day) {
    const last = lastAllDayDate(marker);
    return last === startDay ? formatDate(startDay) : `${formatDate(startDay)} – ${formatDate(last)}`;
  }
  const startTime = marker.starts_at.slice(11, 16);
  const endTime = marker.ends_at.slice(11, 16);
  if (startDay === endDay) return `${formatDate(startDay)}, ${startTime}–${endTime}`;
  return `${formatDate(startDay)}, ${startTime} – ${formatDate(endDay)}, ${endTime}`;
}
