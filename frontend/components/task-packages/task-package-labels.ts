import { formatDate } from "@/lib/utils/format";
import { EligibleResponsibleList, eligibleResponsibleList, listParticipantIds, listTextValue } from "@/lib/utils/responsible-lists";
import {
  CycleConfigSummary,
  ParticipantSummary,
  StructuredListDefinition,
  StructuredListEntry,
  TaskPackageDueRule,
  TaskPackageRecurrence,
  TaskPackageResponsible,
} from "@/types/api";

// Reine Hilfsfunktionen ohne eigene Komponente: `t` kommt vom Aufrufer
// (useTranslations("taskPackages")), siehe section-tabs.ts für dasselbe Muster.
export type TFunc = (key: string, values?: Record<string, string | number | Date>) => string;

/** Startjahr des Zyklus, in dem `today` liegt - gleiche Regel wie cycle_utils.get_cycle_year im Backend. */
export function currentCycleYear(config: Pick<CycleConfigSummary, "reset_month" | "reset_day">, today: Date = new Date()): number {
  const boundary = (year: number) => {
    const lastDay = new Date(year, config.reset_month, 0).getDate();
    return new Date(year, config.reset_month - 1, Math.min(config.reset_day, lastDay));
  };
  const day = new Date(today.getFullYear(), today.getMonth(), today.getDate());
  const thisYear = boundary(day.getFullYear());
  const start = day <= thisYear ? boundary(day.getFullYear() - 1) : thisYear;
  start.setDate(start.getDate() + 1);
  return start.getFullYear();
}

export function weekdayLabel(weekday: number, t: TFunc): string {
  return t(`weekdays.${weekday}`);
}

/** Termin-Tags einer Wiederholung «pro Termin»; liest auch das Altformat `event_tag` (vor 1.10). */
export function eventTagsOf(recurrence: TaskPackageRecurrence): string[] {
  const raw = recurrence.event_tags?.length ? recurrence.event_tags : recurrence.event_tag ? [recurrence.event_tag] : [];
  const result: string[] = [];
  for (const tag of raw) {
    const trimmed = tag.trim();
    if (trimmed && !result.includes(trimmed)) result.push(trimmed);
  }
  return result;
}

/** Kommagetrennter TagInput-Wert → bereinigte Tags ohne Duplikate. */
export function splitTags(value: string): string[] {
  const result: string[] = [];
  for (const tag of value.split(",")) {
    const trimmed = tag.trim();
    if (trimmed && !result.includes(trimmed)) result.push(trimmed);
  }
  return result;
}

export function quotedTags(tags: string[], t: TFunc): string {
  return tags.map((tag) => t("quotedTag", { tag })).join(", ");
}

export function recurrenceLabel(recurrence: TaskPackageRecurrence, t: TFunc): string {
  switch (recurrence.type) {
    case "monthly":
      return t("recurrenceSummary.monthly", { day: recurrence.day_of_month ?? 1 });
    case "weekly":
      return t("recurrenceSummary.weekly", { weekday: weekdayLabel(recurrence.weekday ?? 0, t) });
    case "events": {
      const tags = eventTagsOf(recurrence);
      return tags.length ? t("recurrenceSummary.events", { tags: quotedTags(tags, t) }) : t("recurrenceSummary.eventsMissing");
    }
    default:
      return t("recurrenceSummary.once");
  }
}

/** Zweite Zeile in der Tabelle: wann die Pendenz eines Termins entsteht. */
export function recurrenceDetail(recurrence: TaskPackageRecurrence, t: TFunc): string {
  if (recurrence.type !== "events") return "";
  if (recurrence.create_days_before == null) return t("recurrenceDetail.immediate");
  return t("recurrenceDetail.lead", { days: recurrence.create_days_before });
}

/** Höchster Vorlauf in Tagen, gleiche Grenze wie TaskPackageRecurrence.create_days_before im Backend. */
export const CREATE_DAYS_BEFORE_MAX = 3650;

/** Fälligkeit liegt vor dem Erstelldatum (Pendenz ist beim Anlegen schon überfällig) - nur ein Hinweis. */
export function dueBeforeCreation(recurrence: TaskPackageRecurrence, dueRule: TaskPackageDueRule): boolean {
  if (recurrence.type !== "events" || recurrence.create_days_before == null || dueRule.type !== "offset") return false;
  return (dueRule.offset_days ?? 0) < -recurrence.create_days_before;
}

export function dueRuleLabel(dueRule: TaskPackageDueRule, recurrence: TaskPackageRecurrence, t: TFunc): string {
  if (dueRule.type === "fixed") {
    const day = String(dueRule.day ?? 1).padStart(2, "0");
    const month = String(dueRule.month ?? 1).padStart(2, "0");
    return t("dueSummary.fixed", { date: `${day}.${month}.` });
  }
  if (dueRule.type === "offset") {
    const anchor = recurrence.type === "once" ? t("anchor.cycleStart") : recurrence.type === "events" ? t("anchor.event") : t("anchor.occurrence");
    const days = dueRule.offset_days ?? 0;
    if (days === 0) return t("dueSummary.sameDay", { anchor });
    return days > 0 ? t("dueSummary.after", { days, anchor }) : t("dueSummary.before", { days: -days, anchor });
  }
  return t("dueSummary.none");
}

export type ResponsibleContext = {
  listsById: Map<string, StructuredListDefinition>;
  entriesByList: Record<string, StructuredListEntry[]>;
  participantsById: Map<string, ParticipantSummary>;
};

/** Ämtli-Zeile als "Lagerleitung (Anna, Ben)", feste Person als Name. */
export function responsibleLabel(responsible: TaskPackageResponsible, context: ResponsibleContext, t: TFunc): string {
  if (responsible.participant_id) {
    return context.participantsById.get(responsible.participant_id)?.display_name ?? t("unknownPerson");
  }
  const definition = responsible.list_definition_id ? context.listsById.get(responsible.list_definition_id) : undefined;
  const meta = definition ? eligibleResponsibleList(definition) : null;
  const entry = context.entriesByList[responsible.list_definition_id ?? ""]?.find((item) => item.id === responsible.list_entry_id);
  if (!meta || !entry) {
    return t("unknownEntry");
  }
  return entryLabel(entry, meta, context.participantsById, t);
}

export function entryLabel(
  entry: StructuredListEntry,
  meta: EligibleResponsibleList,
  participantsById: Map<string, ParticipantSummary>,
  t: TFunc
): string {
  const text = listTextValue(entry, meta.textColumn) || t("emptyRow");
  const names = listParticipantIds(entry, meta.participantColumn, meta.participantValueType)
    .map((id) => participantsById.get(id)?.display_name)
    .filter((name): name is string => !!name);
  return names.length ? t("entryWithPeople", { entry: text, people: names.join(", ") }) : text;
}

export function previewDate(value: string | null): string {
  // formatDate liefert bei fehlendem Datum "" (nie null): ohne Datum bleibt die Zelle sonst leer
  return value ? formatDate(value) : "—";
}

/** Zweite Zeile «Verantwortlich»: Herkunft je Eintrag (Ämtliliste mit Besetzung oder feste Person). */
export function responsibleDetail(responsible: TaskPackageResponsible[], context: ResponsibleContext, t: TFunc): string {
  return responsible
    .map((entry) => {
      if (entry.participant_id) return t("responsibleFixed");
      const definition = entry.list_definition_id ? context.listsById.get(entry.list_definition_id) : undefined;
      return definition ? t("responsibleFromList", { list: definition.name }) : t("unknownEntry");
    })
    .join(" / ");
}

function isoDate(value: Date): string {
  const month = String(value.getMonth() + 1).padStart(2, "0");
  const day = String(value.getDate()).padStart(2, "0");
  return `${value.getFullYear()}-${month}-${day}`;
}

function parseIso(value: string): Date {
  const [year, month, day] = value.split("-").map(Number);
  return new Date(year, month - 1, day);
}

function addDays(value: string, days: number): string {
  const date = parseIso(value);
  date.setDate(date.getDate() + days);
  return isoDate(date);
}

function clampedDate(year: number, month: number, day: number): Date {
  return new Date(year, month - 1, Math.min(day, new Date(year, month, 0).getDate()));
}

/** Erster Tag des Zyklus mit Startjahr `cycleYear` (wie cycle_bounds im Backend: Tag nach dem Stichtag). */
export function cycleStartDate(config: Pick<CycleConfigSummary, "reset_month" | "reset_day">, cycleYear: number): string {
  let start = clampedDate(cycleYear, config.reset_month, config.reset_day);
  start.setDate(start.getDate() + 1);
  if (start.getFullYear() !== cycleYear) {
    start = clampedDate(cycleYear - 1, config.reset_month, config.reset_day);
    start.setDate(start.getDate() + 1);
  }
  return isoDate(start);
}

/** Fälligkeit «festes Datum» innerhalb des Zyklus (wie due_date_for im Backend). */
function fixedDueInCycle(config: Pick<CycleConfigSummary, "reset_month" | "reset_day">, cycleYear: number, month: number, day: number): string | null {
  const start = cycleStartDate(config, cycleYear);
  const end = addDays(cycleStartDate(config, cycleYear + 1), -1);
  const startYear = parseIso(start).getFullYear();
  for (const year of [startYear, startYear + 1]) {
    const candidate = isoDate(clampedDate(year, month, day));
    if (candidate >= start && candidate <= end) return candidate;
  }
  return null;
}

export type ExampleContext = {
  /** Erster zugewiesener Zyklus des Pakets (für «Einmal pro Zyklus») */
  cycle: { config: CycleConfigSummary; label: string; year: number } | null;
  /** Termin-Tags mit nächstem Termindatum */
  eventTags: { tag: string; next_date: string | null }[];
  today?: Date;
};

/** «Beispiel: …» unten im Aufgaben-Dialog, aus echten Daten (nächster Termin, laufender Zyklus,
 * nächstes Wiederholungsdatum). null, wenn es kein sinnvolles Beispiel gibt. */
export function itemExample(recurrence: TaskPackageRecurrence, dueRule: TaskPackageDueRule, context: ExampleContext, t: TFunc): string | null {
  const today = isoDate(context.today ?? new Date());
  const dueFor = (anchor: string): string | null => {
    if (dueRule.type === "offset") return addDays(anchor, dueRule.offset_days ?? 0);
    if (dueRule.type === "fixed" && context.cycle) {
      return fixedDueInCycle(context.cycle.config, context.cycle.year, dueRule.month ?? 1, dueRule.day ?? 1);
    }
    return null;
  };
  const dueValues = (anchor: string) => {
    const due = dueFor(anchor);
    return { hasDue: due ? "yes" : "no", due: due ? formatDate(due) : "" };
  };
  if (recurrence.type === "events") {
    const tags = eventTagsOf(recurrence);
    const next = context.eventTags
      .filter((info) => tags.includes(info.tag) && info.next_date)
      .sort((a, b) => (a.next_date ?? "").localeCompare(b.next_date ?? ""))[0];
    if (!next?.next_date) return null;
    const lead = recurrence.create_days_before;
    const createDate = lead == null ? null : addDays(next.next_date, -lead);
    return t("example.events", {
      tag: next.tag,
      date: formatDate(next.next_date),
      lead: lead == null ? "none" : createDate && createDate <= today ? "reached" : "later",
      createDate: createDate ? formatDate(createDate) : "",
      ...dueValues(next.next_date),
    });
  }
  if (recurrence.type === "once") {
    if (!context.cycle) return t("example.onceNoCycle");
    const start = cycleStartDate(context.cycle.config, context.cycle.year);
    return t("example.once", { cycle: context.cycle.label, date: formatDate(start), ...dueValues(start) });
  }
  let nextDate: string;
  if (recurrence.type === "monthly") {
    const base = parseIso(today);
    const day = recurrence.day_of_month ?? 1;
    let candidate = clampedDate(base.getFullYear(), base.getMonth() + 1, day);
    if (isoDate(candidate) < today) candidate = clampedDate(base.getFullYear(), base.getMonth() + 2, day);
    nextDate = isoDate(candidate);
  } else {
    const base = parseIso(today);
    const weekday = recurrence.weekday ?? 0;
    const current = (base.getDay() + 6) % 7;
    base.setDate(base.getDate() + ((weekday - current + 7) % 7));
    nextDate = isoDate(base);
  }
  return t("example.recurring", { date: formatDate(nextDate), ...dueValues(nextDate) });
}
