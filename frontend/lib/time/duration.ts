// Dauer und Kalenderwochen der Zeiterfassung (1.19 P7). Reine Funktionen ohne React, getestet in
// duration.test.ts. Gerechnet wird nur in ganzen Minuten (wie das Backend, time_math.py); Stunden sind
// reine Anzeige. Die Rundung je Eintrag macht ausschliesslich das Backend (rounded_minutes).

export const MAX_ENTRY_MINUTES = 1440;

function toNumber(text: string): number | null {
  if (!/^\d+([.,]\d+)?$/.test(text)) return null;
  const value = Number(text.replace(",", "."));
  return Number.isFinite(value) ? value : null;
}

/**
 * Getippte Dauer in Minuten: «1.5» / «1,5» / «1.5h» = 90, «1:30» = 90, «90m» / «90 min» = 90, «2h 15m» = 135,
 * «0:15» = 15. Eine Zahl ohne Einheit sind Stunden. Ungültiges, 0 und mehr als 24 h ergeben null.
 */
export function parseDuration(raw: string): number | null {
  const text = String(raw ?? "").trim().toLowerCase().replace(/\s+/g, " ");
  if (!text) return null;
  let minutes: number | null = null;
  const parts = text.split(":");
  if (parts.length === 2) {
    const [hoursPart, minutesPart] = parts.map((part) => part.trim());
    if (/^\d*$/.test(hoursPart) && /^\d{1,2}$/.test(minutesPart) && Number(minutesPart) < 60) {
      minutes = Number(hoursPart || "0") * 60 + Number(minutesPart);
    }
  } else if (parts.length === 1) {
    const combined = /^(\d+(?:[.,]\d+)?) ?h ?(\d+) ?(?:m|min)$/.exec(text);
    const onlyMinutes = /^(\d+) ?(?:m|min)$/.exec(text);
    const onlyHours = /^(\d+(?:[.,]\d+)?) ?(?:h|std)?$/.exec(text);
    if (combined) {
      const hours = toNumber(combined[1]);
      minutes = hours === null ? null : Math.round(hours * 60) + Number(combined[2]);
    } else if (onlyMinutes) {
      minutes = Number(onlyMinutes[1]);
    } else if (onlyHours) {
      const hours = toNumber(onlyHours[1]);
      minutes = hours === null ? null : Math.round(hours * 60);
    }
  }
  if (minutes === null || !Number.isInteger(minutes) || minutes < 1 || minutes > MAX_ENTRY_MINUTES) return null;
  return minutes;
}

/** Minuten als Stunden mit zwei Nachkommastellen («1.50»), Anzeige wie Rechnung und Stundennachweis. */
export function formatHours(minutes: number): string {
  const hundredths = Math.round((minutes * 100) / 60);
  return `${Math.floor(hundredths / 100)}.${String(hundredths % 100).padStart(2, "0")}`;
}

/** Minuten als Stunden ohne überflüssige Nullen («2.5», «4», «2.75») für die Zellen des Wochenblatts. */
export function formatHoursShort(minutes: number): string {
  return formatHours(minutes).replace(/\.?0+$/, "");
}

/** Minuten als «1:30» (Stunden:Minuten). */
export function formatClock(minutes: number): string {
  return `${Math.floor(minutes / 60)}:${String(minutes % 60).padStart(2, "0")}`;
}

/** Dauer zwischen zwei Uhrzeiten («HH:MM») abzüglich Pause; null bei unvollständig/negativ. */
export function spanMinutes(start: string, end: string, pause: number | null | undefined): number | null {
  if (!start || !end) return null;
  const toMinutes = (value: string) => {
    const [hours, mins] = value.split(":").map(Number);
    return hours * 60 + mins;
  };
  const span = toMinutes(end) - toMinutes(start) - (pause ?? 0);
  return Number.isFinite(span) && span >= 1 ? span : null;
}

// ── Kalender (lokale Daten, ISO JJJJ-MM-TT) ───────────────────────────────

function fromIso(iso: string): Date {
  const [year, month, day] = iso.slice(0, 10).split("-").map(Number);
  return new Date(Date.UTC(year, (month || 1) - 1, day || 1));
}

function toIso(date: Date): string {
  return date.toISOString().slice(0, 10);
}

/** Heutiges Datum in der lokalen Zeit des Geräts (nicht UTC). */
export function localToday(now: Date = new Date()): string {
  return `${now.getFullYear()}-${String(now.getMonth() + 1).padStart(2, "0")}-${String(now.getDate()).padStart(2, "0")}`;
}

export function addDays(iso: string, days: number): string {
  const date = fromIso(iso);
  date.setUTCDate(date.getUTCDate() + days);
  return toIso(date);
}

/** Montag der Woche, in der `iso` liegt (Woche ab Montag wie im DatePicker). */
export function mondayOf(iso: string): string {
  const weekday = (fromIso(iso).getUTCDay() + 6) % 7;
  return addDays(iso, -weekday);
}

/** Die sieben Tage Mo-So ab einem Montag. */
export function weekDays(monday: string): string[] {
  return Array.from({ length: 7 }, (_, index) => addDays(monday, index));
}

/** ISO-Kalenderwoche (1-53). */
export function isoWeek(iso: string): number {
  const date = fromIso(iso);
  const thursday = new Date(date);
  thursday.setUTCDate(date.getUTCDate() + 3 - ((date.getUTCDay() + 6) % 7));
  const firstThursday = new Date(Date.UTC(thursday.getUTCFullYear(), 0, 4));
  return 1 + Math.round(((thursday.getTime() - firstThursday.getTime()) / 86_400_000 - 3 + ((firstThursday.getUTCDay() + 6) % 7)) / 7);
}

/** Erster Tag des Monats («2027-03-01») eines Datums - Schlüssel der Monatssperre. */
export function monthStart(iso: string): string {
  return `${iso.slice(0, 7)}-01`;
}

/** Ist das Datum ein Sonntag? (Auffälligkeit in der Freigabe) */
export function isSunday(iso: string): boolean {
  return fromIso(iso).getUTCDay() === 0;
}
