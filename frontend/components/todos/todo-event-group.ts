import { isTodoDone } from "@/components/mobile/mobile-utils";
import type { TodoLinkedEvent, TodoListItem } from "@/types/api";

// Pendenzen desselben Termins wie Sammelpendenzen zeigen (1.18): Kopf mit dem Termin, darunter jede
// Pendenz mit eigener Frist und eigener Person. Ohne Hooks; Liste (Desktop, «Meine Aufgaben») und
// Mobil nutzen dieselben Funktionen, je Fälligkeitsgruppe.

/**
 * «Termin dieser Pendenz» - die EINZIGE Stelle im Frontend, die entscheidet, zu welchem Termin eine
 * Pendenz gehört. Das Backend liefert ihn als `linked_event` (services/todo_event_link.py): 1.18 aus
 * der Fälligkeit «zum Termin» (`due_event_id`), ab 1.19 aus der Verknüpfung über `object_link`, bei
 * der die Pendenz ihre eigene Frist behält. Die Umstellung passiert nur im Backend.
 */
export function todoLinkedEvent(todo: TodoListItem): TodoLinkedEvent | null {
  const event = todo.linked_event ?? null;
  // Nach dem Bearbeiten im Popup (Antwort ohne linked_event, Fälligkeit geändert) bis zum Neuladen
  // nicht mehr unter dem alten Termin zeigen - gilt nur für den Bezug über die Fälligkeit
  return event && (event.via !== "due_event" || todo.due_event_id === event.id) ? event : null;
}

export type TodoEventBundle = {
  key: string;
  event: TodoLinkedEvent;
  todos: TodoListItem[];
  /** Massgebende Pendenz für die Frist im Kopf: die erste offene, sonst die erste */
  lead: TodoListItem;
};

export type TodoListEntry = { kind: "todo"; todo: TodoListItem } | { kind: "event"; bundle: TodoEventBundle };

/**
 * Pendenzen desselben Termins (ab zwei) zu einem Kopf zusammenfassen; die Reihenfolge der Liste
 * bleibt, der Kopf steht an der Stelle seiner ersten Pendenz. `bundleable` schliesst Zeilen mit
 * eigener Gruppierung aus (Sammelpendenz, Person einer Sammelpendenz als Hinweiszeile).
 */
export function bundleByEvent(todos: TodoListItem[], bundleable: (todo: TodoListItem) => boolean = () => true): TodoListEntry[] {
  const keyOf = (todo: TodoListItem) => (bundleable(todo) ? todoLinkedEvent(todo)?.id : undefined);
  const byKey = new Map<string, TodoListItem[]>();
  todos.forEach((todo) => {
    const key = keyOf(todo);
    if (key) byKey.set(key, [...(byKey.get(key) ?? []), todo]);
  });
  const entries: TodoListEntry[] = [];
  todos.forEach((todo) => {
    const key = keyOf(todo);
    const members = key ? byKey.get(key) ?? [] : [];
    if (!key || members.length < 2) entries.push({ kind: "todo", todo });
    else if (members[0] === todo) {
      const lead = members.find((item) => !isTodoDone(item)) ?? todo;
      entries.push({ kind: "event", bundle: { key, event: todoLinkedEvent(lead) as TodoLinkedEvent, todos: members, lead } });
    }
  });
  return entries;
}

/** Erledigte und alle Pendenzen eines Termin-Kopfs (Fortschritt wie bei der Sammelpendenz). */
export function bundleProgress(bundle: TodoEventBundle): { done: number; total: number } {
  return { done: bundle.todos.filter(isTodoDone).length, total: bundle.todos.length };
}

/** Neue Menge mit `key` umgeschaltet (Auf-/Zuklappen von Sammelpendenzen und Termin-Köpfen). */
export function toggledSet(current: Set<string>, key: string): Set<string> {
  const next = new Set(current);
  if (next.has(key)) next.delete(key);
  else next.add(key);
  return next;
}
