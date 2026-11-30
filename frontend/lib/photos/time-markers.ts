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

/** Anzeige paralleler Aktivitäten eines Fotos als eine Zeile (0355, User-Entscheid 2026-11-29). */
export type ActivityLabel =
  | { kind: "title"; title: string }
  | { kind: "list"; titles: string[]; more: number };

// Programmnummer am Anfang («2.a», «12», «3.1.», «4b») - zählt nicht zum gemeinsamen Teil
const PROGRAMME_NUMBER = /^\d+[a-z]?(?:[.\-]\d*[a-z]?)*\.?$/i;
// Satzzeichen am Wortende und reine Trennzeichen («–», «/», «:») zählen beim Vergleich nicht
const TRAILING_PUNCTUATION = /[\s,.;:·|/\\\-–—()[\]]+$/u;

function words(title: string): string[] {
  const tokens = title.normalize("NFC").trim().split(/\s+/).filter(Boolean);
  return tokens.length > 1 && PROGRAMME_NUMBER.test(tokens[0]) ? tokens.slice(1) : tokens;
}

function wordKey(word: string): string {
  return word.replace(TRAILING_PUNCTUATION, "").toLocaleLowerCase("de");
}

/**
 * Gemeinsamer Teil der Titel paralleler Aktivitäten: das längste gemeinsame Wort-Präfix nach
 * Normalisierung (Unicode NFC, Leerraum zusammengefasst, Gross-/Kleinschreibung und Satzzeichen am
 * Wortende egal, Programmnummer am Anfang wie «2.a» ignoriert), mindestens ein Wort. Die Schreibweise
 * kommt aus dem ersten Titel (die API sortiert nach Titel), ohne Satzzeichen am Ende.
 * «Zweitageswanderung Knochenknacker» + «Zweitageswanderung Bigfoots» → «Zweitageswanderung».
 * Ohne gemeinsamen Teil: bis zu zwei Titel, der Rest als Anzahl («A, B, +2»).
 * Eine Aktivität oder lauter gleiche Titel: der Titel selbst.
 */
export function activityLabel(titles: string[]): ActivityLabel | null {
  const unique: string[] = [];
  const seen = new Set<string>();
  for (const title of titles) {
    const cleaned = title.normalize("NFC").trim().replace(/\s+/g, " ");
    const key = words(cleaned).map(wordKey).join(" ");
    if (!cleaned || seen.has(key)) continue;
    seen.add(key);
    unique.push(cleaned);
  }
  if (unique.length === 0) return null;
  if (unique.length === 1) return { kind: "title", title: unique[0] };
  const split = unique.map(words);
  const shortest = Math.min(...split.map((tokens) => tokens.length));
  let common = 0;
  while (common < shortest && split.every((tokens) => wordKey(tokens[common]) === wordKey(split[0][common]))) common += 1;
  const prefix = split[0].slice(0, common);
  while (prefix.length > 0 && wordKey(prefix[prefix.length - 1]) === "") prefix.pop();
  if (prefix.length > 0) {
    prefix[prefix.length - 1] = prefix[prefix.length - 1].replace(TRAILING_PUNCTUATION, "");
    return { kind: "title", title: prefix.join(" ") };
  }
  return { kind: "list", titles: unique.slice(0, 2), more: unique.length - 2 };
}
