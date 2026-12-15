import { isTodoDone } from "@/components/mobile/mobile-utils";
import type { TodoLinkedEvent, TodoListItem } from "@/types/api";

import { dueInfo, type TodoGroupKey, TODO_GROUP_ORDER } from "./todo-overview-utils";

// Pendenzen desselben Termins wie Sammelpendenzen zeigen (1.18): Kopf mit dem Termin, darunter jede
// Pendenz mit eigener Frist und eigener Person. Ohne Hooks; Liste (Desktop, «Meine Aufgaben») und
// Mobil nutzen dieselben Funktionen.

/**
 * «Termin dieser Pendenz» - die EINZIGE Stelle im Frontend, die entscheidet, zu welchem Termin eine
 * Pendenz gehört. Das Backend liefert ihn als `linked_event` (services/todo_event_link.py): 1.18 aus
 * der Fälligkeit «zum Termin» (`due_event_id`), ab 1.19 aus der Verknüpfung über `object_link`, bei
 * der die Pendenz ihre eigene Frist behält. Die Umstellung passiert nur im Backend.
 */
export function todoLinkedEvent(todo: TodoListItem): TodoLinkedEvent | null {
  const event = todo.linked_event ?? null;
  if (!event) return null;
  // Nach dem Bearbeiten im Popup (Antwort ohne linked_event, Fälligkeit geändert) bis zum Neuladen
  // nicht mehr unter dem alten Termin zeigen - gilt nur für den Bezug über die Fälligkeit
  if (event.via === "due_event" && todo.due_event_id !== event.id) return null;
  return event;
}

export type TodoEventBundle = {
  key: string;
  event: TodoLinkedEvent;
  todos: TodoListItem[];
  /** Massgebende Pendenz für Einordnung und Frist im Kopf: früheste offene Frist, sonst die erste */
  lead: TodoListItem;
};

export type TodoListEntry = { kind: "todo"; todo: TodoListItem } | { kind: "event"; bundle: TodoEventBundle };

export type TodoEntryGroup = { key: TodoGroupKey; entries: TodoListEntry[]; count: number };

/** Ab so vielen Pendenzen desselben Termins erscheint ein Kopf (eine einzelne bleibt eine Zeile). */
export const EVENT_BUNDLE_MIN = 2;

function sortDays(todo: TodoListItem, today: string): number {
  const days = dueInfo(todo, today).days;
  return days === null ? Number.POSITIVE_INFINITY : days;
}

/**
 * Pendenzen desselben Termins zusammenfassen. `bundleable` schliesst Zeilen aus, die eigene
 * Gruppierung haben (Sammelpendenz, Person einer Sammelpendenz als Hinweiszeile).
 */
export function bundleByEvent(todos: TodoListItem[], today: string, bundleable: (todo: TodoListItem) => boolean = () => true): TodoListEntry[] {
  const byKey = new Map<string, TodoListItem[]>();
  todos.forEach((todo) => {
    const event = bundleable(todo) ? todoLinkedEvent(todo) : null;
    if (!event) return;
    const list = byKey.get(event.id) ?? [];
    list.push(todo);
    byKey.set(event.id, list);
  });
  const emitted = new Set<string>();
  const entries: TodoListEntry[] = [];
  todos.forEach((todo) => {
    const event = bundleable(todo) ? todoLinkedEvent(todo) : null;
    const members = event ? byKey.get(event.id) ?? [] : [];
    if (!event || members.length < EVENT_BUNDLE_MIN) {
      entries.push({ kind: "todo", todo });
      return;
    }
    if (emitted.has(event.id)) return;
    emitted.add(event.id);
    const sorted = [...members].sort((a, b) => sortDays(a, today) - sortDays(b, today) || a.task.localeCompare(b.task));
    const lead = sorted.find((item) => !isTodoDone(item)) ?? sorted[0];
    entries.push({ kind: "event", bundle: { key: event.id, event: todoLinkedEvent(lead) ?? event, todos: sorted, lead } });
  });
  return entries;
}

export function entryTodos(entry: TodoListEntry): TodoListItem[] {
  return entry.kind === "todo" ? [entry.todo] : entry.bundle.todos;
}

function entryLead(entry: TodoListEntry): TodoListItem {
  return entry.kind === "todo" ? entry.todo : entry.bundle.lead;
}

/**
 * Wie groupTodos (Fälligkeitsgruppen), aber mit Termin-Köpfen: ein Termin steht in der Gruppe seiner
 * massgebenden Pendenz (früheste offene Frist), damit er nicht auf mehrere Gruppen zerfällt, wenn
 * die Pendenzen ab 1.19 eigene Fristen haben.
 */
export function groupEntries(todos: TodoListItem[], today: string, bundleable?: (todo: TodoListItem) => boolean): TodoEntryGroup[] {
  const buckets = new Map<TodoGroupKey, TodoListEntry[]>();
  bundleByEvent(todos, today, bundleable).forEach((entry) => {
    const key = dueInfo(entryLead(entry), today).group;
    const list = buckets.get(key) ?? [];
    list.push(entry);
    buckets.set(key, list);
  });
  return TODO_GROUP_ORDER.filter((key) => (buckets.get(key)?.length ?? 0) > 0).map((key) => {
    const entries = (buckets.get(key) ?? []).sort(
      (a, b) => sortDays(entryLead(a), today) - sortDays(entryLead(b), today) || entryLead(a).task.localeCompare(entryLead(b).task)
    );
    return { key, entries, count: entries.reduce((sum, entry) => sum + entryTodos(entry).length, 0) };
  });
}

/** Erledigte und alle Pendenzen eines Termin-Kopfs (Fortschritt wie bei der Sammelpendenz). */
export function bundleProgress(bundle: TodoEventBundle): { done: number; total: number } {
  return { done: bundle.todos.filter(isTodoDone).length, total: bundle.todos.length };
}
