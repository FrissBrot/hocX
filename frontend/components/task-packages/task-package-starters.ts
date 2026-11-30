import type { TaskPackageDueRule, TaskPackageRecurrence } from "@/types/api";

import type { TFunc } from "@/components/task-packages/task-package-labels";

// Vorlagen für den leeren Zustand («Mit einer Vorlage beginnen»). Name, Beschreibung und Aufgaben
// kommen aus den Übersetzungen (taskPackages.starters.<id>), die Regeln stehen hier. Ohne
// Verantwortliche und ohne Termin-Tags: beides ist je Verein verschieden und wird danach ergänzt.
type StarterItem = { key: string; recurrence: TaskPackageRecurrence; due_rule: TaskPackageDueRule };

export type TaskPackageStarter = { id: "summerCamp" | "leadership" | "parentsEvening"; items: StarterItem[] };

export const TASK_PACKAGE_STARTERS: TaskPackageStarter[] = [
  {
    id: "summerCamp",
    items: [
      { key: "reserveSite", recurrence: { type: "once" }, due_rule: { type: "fixed", day: 31, month: 1 } },
      { key: "budget", recurrence: { type: "once" }, due_rule: { type: "fixed", day: 31, month: 3 } },
      { key: "invitations", recurrence: { type: "once" }, due_rule: { type: "fixed", day: 15, month: 4 } },
      { key: "registerCamp", recurrence: { type: "once" }, due_rule: { type: "fixed", day: 1, month: 5 } },
      { key: "settlement", recurrence: { type: "once" }, due_rule: { type: "fixed", day: 30, month: 9 } },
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

/** Aufgaben einer Vorlage als API-Payload (Texte in der UI-Sprache). */
export function starterItemPayloads(starter: TaskPackageStarter, t: TFunc) {
  return starter.items.map((item) => ({
    task: t(`starters.${starter.id}.items.${item.key}`),
    reference_link: null,
    tags: [],
    responsible: [],
    recurrence: item.recurrence,
    due_rule: item.due_rule,
  }));
}
