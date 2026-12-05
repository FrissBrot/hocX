// Gruppen und Fälligkeitstexte der Widgets «Meine Pendenzen» und «Termine & Fristen»
// (Design 6accd39c2348 «hocX Widgets Pendenzen und Termine», 1.13). Reine Funktionen ohne React,
// Texte entscheidet die Komponente über die Schlüssel unter dashboard.timeline.

import type { DashboardWidgetSize } from "./dashboard-types";
import { daysBetween } from "@/components/mobile/mobile-utils";

/** Bis so viele Tage voraus gilt eine Pendenz als «Nächste Wochen», danach «Später». */
export const TODO_SOON_DAYS = 42;
/** Ab dieser Nähe (Tage) ist die Fälligkeit hervorgehoben (warning). */
export const TODO_WARN_DAYS = 3;

/** Zeilen je Grösse (der Server liefert höchstens TODOS_LIMIT bzw. AGENDA_LIMIT). */
export const TODO_ROWS: Record<DashboardWidgetSize, number> = { S: 4, M: 6, L: 8, XL: 8 };
export const AGENDA_ROWS: Record<DashboardWidgetSize, number> = { S: 5, M: 8, L: 10, XL: 10 };

export type TodoGroup = "overdue" | "soon" | "later";

export type DueText =
  | { key: "since"; count: number }
  | { key: "today" | "tomorrow" | "none" }
  | { key: "inDays" | "inWeeks"; count: number }
  | { key: "year"; year: number };

export type TodoDue = { group: TodoGroup; tone: "bad" | "soon" | null; text: DueText };

/** Gruppe, Ton und Relativtext einer Pendenz zum Stichtag `today` (beides ISO). */
export function todoDue(due: string | null | undefined, today: string): TodoDue {
  if (!due) return { group: "later", tone: null, text: { key: "none" } };
  const diff = daysBetween(today, due.slice(0, 10));
  if (diff < 0) return { group: "overdue", tone: "bad", text: { key: "since", count: -diff } };
  const tone = diff <= TODO_WARN_DAYS ? "soon" : null;
  if (diff === 0) return { group: "soon", tone, text: { key: "today" } };
  if (diff === 1) return { group: "soon", tone, text: { key: "tomorrow" } };
  const group: TodoGroup = diff <= TODO_SOON_DAYS ? "soon" : "later";
  const year = Number(due.slice(0, 4));
  if (group === "later" && year !== Number(today.slice(0, 4))) return { group, tone, text: { key: "year", year } };
  if (diff < 14) return { group, tone, text: { key: "inDays", count: diff } };
  return { group, tone, text: { key: "inWeeks", count: Math.round(diff / 7) } };
}

/** Montag der Woche eines ISO-Datums (Woche ab Montag wie der Kalender). */
function mondayOf(iso: string): string {
  const [year, month, day] = iso.slice(0, 10).split("-").map(Number);
  const date = new Date(Date.UTC(year, month - 1, day));
  date.setUTCDate(date.getUTCDate() - ((date.getUTCDay() + 6) % 7));
  return date.toISOString().slice(0, 10);
}

/** 0 = diese Woche, 1 = nächste Woche, n = in n Wochen (Kalenderwochen ab Montag). */
export function weekOffset(iso: string, today: string): number {
  return Math.max(0, Math.round(daysBetween(mondayOf(today), mondayOf(iso)) / 7));
}

/** Angezeigtes Datum eines Termins: laufende mehrtägige Termine stehen bei heute. */
export function agendaDay(date: string, today: string): string {
  return date.slice(0, 10) < today ? today : date.slice(0, 10);
}

/** Gruppiert Zeilen in Reihenfolge nach einem Schlüssel (Reihenfolge der ersten Vorkommen). */
export function groupRows<T, K extends string | number>(rows: T[], keyOf: (row: T) => K): { key: K; rows: T[] }[] {
  const groups: { key: K; rows: T[] }[] = [];
  for (const row of rows) {
    const key = keyOf(row);
    const last = groups[groups.length - 1];
    if (last && last.key === key) last.rows.push(row);
    else groups.push({ key, rows: [row] });
  }
  return groups;
}

/** «30.10.» bzw. je Sprache Tag und Monat zweistellig (Fälligkeit der Pendenzen). */
export function shortDayMonth(iso: string, intlLocale: string): string {
  const [year, month, day] = iso.slice(0, 10).split("-").map(Number);
  return new Intl.DateTimeFormat(intlLocale, { day: "2-digit", month: "2-digit", timeZone: "UTC" }).format(new Date(Date.UTC(year, month - 1, day)));
}
