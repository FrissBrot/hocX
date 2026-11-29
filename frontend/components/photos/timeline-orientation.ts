// Orientierung in der Foto-Zeitleiste (photo-timeline.tsx): Umrechnung Zeitstrahl <-> Scrollposition,
// Tastatursprünge über Monate/Jahre und der Tag unter der Ortsangabe oben. Ohne DOM, damit testbar.
// Grundlage ist allein die Tageszählung (GET /api/files/timeline): offsets[i] ist der Anfang von
// days[i] im Inhalt, `scrollable` die Scrollhöhe (Inhalt minus Fensterhöhe).

import { dayIndexAt, type TimelineDay } from "./timeline-layout";

/** Abstand vom oberen Rand, ab dem ein Tag als «aktuell» gilt (Kopf liegt unter der Ortsangabe). */
export const PILL_PROBE_PX = 64;
/** Ab dieser Scrollstrecke erscheint die Ortsangabe (vorher steht der erste Tageskopf ohnehin oben). */
export const PILL_MIN_SCROLL = 40;
/** Klick so nah an einer Jahreszahl springt genau an den Jahresanfang. */
export const YEAR_SNAP_PX = 10;

const clamp = (value: number, min: number, max: number) => Math.min(max, Math.max(min, value));

/** Anteil 0..1 auf der Leiste -> Scrollposition im Inhalt (oben/unten = Anfang/Ende des Bestands). */
export function offsetAtRatio(ratio: number, scrollable: number): number {
  return clamp(ratio, 0, 1) * Math.max(0, scrollable);
}

/** Scrollposition -> Anteil 0..1 auf der Leiste. */
export function ratioAtOffset(offset: number, scrollable: number): number {
  return scrollable > 0 ? clamp(offset / scrollable, 0, 1) : 0;
}

/** Datum (ISO) an einer Stelle der Leiste - für Hinweis beim Überfahren und Ziehen. */
export function dateAtRatio(days: TimelineDay[], offsets: number[], ratio: number, scrollable: number): string | null {
  if (days.length === 0) return null;
  return days[Math.max(0, dayIndexAt(offsets, offsetAtRatio(ratio, scrollable)))].date;
}

/**
 * Anteil auf der Leiste, an dem ein Datum steht: Tag mit genau diesem Datum, sonst der erste Tag
 * dahinter in Listenreihenfolge (auf- oder absteigend sortiert); -1 ohne Treffer.
 */
export function ratioForDate(days: TimelineDay[], offsets: number[], date: string, scrollable: number): number {
  if (days.length === 0) return -1;
  const descending = days.length > 1 && days[0].date > days[days.length - 1].date;
  const index = days.findIndex((day) => (descending ? day.date <= date : day.date >= date));
  if (index < 0) return -1;
  return ratioAtOffset(offsets[index], scrollable);
}

export type PeriodStart = { key: string; index: number; offset: number };

/** Anfang (erster Tag in Listenreihenfolge) jedes Monats bzw. Jahres. */
export function periodStarts(days: TimelineDay[], offsets: number[], unit: "month" | "year"): PeriodStart[] {
  const length = unit === "year" ? 4 : 7;
  const starts: PeriodStart[] = [];
  let last = "";
  days.forEach((day, index) => {
    const key = day.date.slice(0, length);
    if (key !== last) {
      last = key;
      starts.push({ key, index, offset: offsets[index] });
    }
  });
  return starts;
}

/** Index des Monats-/Jahresabschnitts, in dem `scrollTop` liegt (-1 vor dem ersten). */
function currentPeriod(starts: PeriodStart[], scrollTop: number): number {
  let found = -1;
  for (let index = 0; index < starts.length; index += 1) {
    if (starts[index].offset <= scrollTop + 1) found = index;
    else break;
  }
  return found;
}

/**
 * Tastatur am Zeitstrahl (role="slider"): Pfeil runter/rechts bzw. hoch/links = nächster bzw.
 * vorheriger Monat, Bild ab/auf = nächstes bzw. vorheriges Jahr, Pos1/Ende = Anfang/Ende.
 * «Vorheriger» springt zuerst an den Anfang des laufenden Abschnitts, wenn man mitten darin steht.
 * Ergebnis: neue Scrollposition (auf `scrollable` begrenzt) oder null für fremde Tasten.
 */
export function scrubberKeyTarget(
  key: string,
  days: TimelineDay[],
  offsets: number[],
  scrollTop: number,
  scrollable: number,
): number | null {
  const max = Math.max(0, scrollable);
  // Vor dem Inhalt (Seitenkopf noch sichtbar) ist die Position negativ: zählt als Anfang
  scrollTop = Math.max(0, scrollTop);
  if (key === "Home") return 0;
  if (key === "End") return max;
  const forward = key === "ArrowDown" || key === "ArrowRight" || key === "PageDown";
  const backward = key === "ArrowUp" || key === "ArrowLeft" || key === "PageUp";
  if (!forward && !backward) return null;
  const starts = periodStarts(days, offsets, key.startsWith("Page") ? "year" : "month");
  if (starts.length === 0) return clamp(scrollTop, 0, max);
  const current = currentPeriod(starts, Math.min(scrollTop, max));
  if (forward) {
    const next = starts[current + 1];
    return next ? Math.min(next.offset, max) : max;
  }
  // Rückwärts: am Ende begrenzte Abschnitte (Anfang hinter `max`) zählen als bereits erreicht
  const position = Math.min(scrollTop, max);
  const here = starts[current];
  if (here && position - Math.min(here.offset, max) > 1) return Math.min(here.offset, max);
  let previous = current - 1;
  while (previous >= 0 && Math.min(starts[previous].offset, max) >= position - 1) previous -= 1;
  return previous >= 0 ? Math.min(starts[previous].offset, max) : 0;
}

/** Klick auf der Leiste: nahe einer Jahreszahl genau deren Anfang, sonst die Stelle selbst. */
export function snapToYear(y: number, years: { y: number; offset: number }[], fallback: number, tolerance = YEAR_SNAP_PX): number {
  let best: { y: number; offset: number } | null = null;
  for (const mark of years) {
    if (Math.abs(mark.y - y) <= tolerance && (!best || Math.abs(mark.y - y) < Math.abs(best.y - y))) best = mark;
  }
  return best ? best.offset : fallback;
}

/** Tag unter der Ortsangabe: der letzte, dessen Kopf über `scrollTop + PILL_PROBE_PX` liegt. */
export function pillDayIndex(offsets: number[], scrollTop: number, probe = PILL_PROBE_PX): number {
  if (offsets.length === 0) return -1;
  return Math.max(0, dayIndexAt(offsets, scrollTop + probe));
}

/** Fortschritt 0..100 % im mehrtägigen Anlass für den Balken der Ortsangabe. */
export function eventProgress(day: number | undefined, days: number | undefined): number | null {
  if (!day || !days || days <= 1) return null;
  return Math.round((clamp(day, 1, days) / days) * 100);
}
