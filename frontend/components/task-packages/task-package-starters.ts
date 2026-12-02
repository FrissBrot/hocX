import type { TaskPackageDueRule, TaskPackageEventTag, TaskPackageRecurrence } from "@/types/api";

import type { TFunc } from "@/components/task-packages/task-package-labels";

// Vorlagen für den leeren Zustand («Mit einer Vorlage beginnen»). Name, Beschreibung und Aufgaben
// kommen aus den Übersetzungen (taskPackages.starters.<id>), die Regeln stehen hier. Ohne
// Verantwortliche: die sind je Verein verschieden und werden danach ergänzt.
// Vorlagen mit `eventTag` gelten «pro Termin»: beim Übernehmen fragt der Dialog einmal, für welche
// Termine (Termin-Tag); die Fristen sind dann relativ zum Termin (negativ = vorher).
type StarterItem = { key: string; recurrence: TaskPackageRecurrence; due_rule: TaskPackageDueRule };

export type TaskPackageStarter = {
  id: "summerCamp" | "clubYear" | "leadership" | "parentsEvening";
  items: StarterItem[];
  /** Vorschlag für den Termin-Tag (wenn ein Termin ihn hat); nur bei Vorlagen «pro Termin» */
  eventTag?: { suggestion: string };
};

/** J+S-Lager (Jugend+Sport, J+S-spezifische Punkte): Aufgaben entstehen bis ein Jahr vor dem Lagertermin (Vorlauf 365 Tage). */
const CAMP_LEAD_DAYS = 365;

function campItem(key: string, offsetDays: number): StarterItem {
  return {
    key,
    recurrence: { type: "events", event_tags: [], create_days_before: CAMP_LEAD_DAYS },
    due_rule: { type: "offset", offset_days: offsetDays },
  };
}

export const TASK_PACKAGE_STARTERS: TaskPackageStarter[] = [
  {
    id: "summerCamp",
    eventTag: { suggestion: "Lager" },
    items: [
      campItem("datesFixed", -330),
      campItem("siteBooked", -300),
      campItem("teamCoach", -240),
      campItem("budget", -180),
      campItem("programRough", -120),
      campItem("registerCamp", -90),
      campItem("invitation", -75),
      campItem("material", -60),
      campItem("programDetail", -30),
      campItem("travel", -21),
      campItem("parentsInfo", -14),
      campItem("packing", -3),
      campItem("cleanup", 7),
      campItem("thanks", 14),
      campItem("settlement", 30),
    ],
  },
  // «Vereinsjahr» (Einrichtung 1.11, Entscheid E4): Ablauf eines Vereinsjahrs von der Planung bis
  // zur GV. Fristen relativ zum Start des Jahreszyklus (Übernahme im Assistenten und im Leerzustand).
  {
    id: "clubYear",
    items: [
      { key: "yearProgram", recurrence: { type: "once" }, due_rule: { type: "offset", offset_days: 30 } },
      { key: "memberList", recurrence: { type: "once" }, due_rule: { type: "offset", offset_days: 45 } },
      { key: "fees", recurrence: { type: "once" }, due_rule: { type: "offset", offset_days: 60 } },
      { key: "materialCheck", recurrence: { type: "once" }, due_rule: { type: "offset", offset_days: 120 } },
      { key: "budget", recurrence: { type: "once" }, due_rule: { type: "offset", offset_days: 270 } },
      { key: "annualReport", recurrence: { type: "once" }, due_rule: { type: "offset", offset_days: 300 } },
      { key: "gvPrepare", recurrence: { type: "once" }, due_rule: { type: "offset", offset_days: 320 } },
    ],
  },
  {
    id: "leadership",
    items: [
      { key: "yearPlan", recurrence: { type: "once" }, due_rule: { type: "offset", offset_days: 30 } },
      { key: "materialCheck", recurrence: { type: "monthly", day_of_month: 1 }, due_rule: { type: "offset", offset_days: 14 } },
      { key: "memberList", recurrence: { type: "once" }, due_rule: { type: "offset", offset_days: 60 } },
      { key: "annualReport", recurrence: { type: "once" }, due_rule: { type: "offset", offset_days: 300 } },
    ],
  },
  {
    id: "parentsEvening",
    items: [
      { key: "room", recurrence: { type: "once" }, due_rule: { type: "offset", offset_days: 14 } },
      { key: "invitation", recurrence: { type: "once" }, due_rule: { type: "offset", offset_days: 30 } },
      { key: "presentation", recurrence: { type: "once" }, due_rule: { type: "offset", offset_days: 45 } },
    ],
  },
];

/** Vorgeschlagener Termin-Tag: der Vorschlag der Vorlage, wenn ein Termin ihn hat (Gross-/
 * Kleinschreibung wie im Kalender), sonst leer. */
export function suggestedStarterEventTag(starter: TaskPackageStarter, eventTags: TaskPackageEventTag[]): string {
  const suggestion = starter.eventTag?.suggestion.toLocaleLowerCase();
  if (!suggestion) return "";
  return eventTags.find((info) => info.event_count > 0 && info.tag.toLocaleLowerCase() === suggestion)?.tag ?? "";
}

/** Aufgaben einer Vorlage als API-Payload (Texte in der UI-Sprache). `eventTags`: gewählte
 * Termin-Tags für Aufgaben «pro Termin». */
export function starterItemPayloads(starter: TaskPackageStarter, t: TFunc, eventTags: string[] = []) {
  return starter.items.map((item) => ({
    task: t(`starters.${starter.id}.items.${item.key}`),
    reference_link: null,
    tags: [],
    responsible: [],
    recurrence: item.recurrence.type === "events" ? { ...item.recurrence, event_tags: eventTags } : item.recurrence,
    due_rule: item.due_rule,
  }));
}
