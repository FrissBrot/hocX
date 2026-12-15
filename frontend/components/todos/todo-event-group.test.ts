import { describe, expect, it } from "vitest";

import type { TodoListItem } from "@/types/api";
import { bundleByEvent, groupEntries, todoLinkedEvent } from "./todo-event-group";

const TODAY = "2026-12-15";
const camp = { id: "e1", visible: true, title: "Sommerlager", event_date: "2027-07-10", via: "due_event" };

function todo(overrides: Partial<TodoListItem>): TodoListItem {
  return {
    id: "t", task: "Aufgabe", todo_status_id: 1, todo_status_code: "open", tags: [], due_date: null, due_event_id: null,
    resolved_due_date: null, parent_id: null, submission_assignment_id: null, ...overrides,
  } as TodoListItem;
}

describe("todoLinkedEvent («Termin dieser Pendenz»)", () => {
  it("liest den Termin aus linked_event", () => {
    expect(todoLinkedEvent(todo({ due_event_id: "e1", linked_event: camp }))).toEqual(camp);
    expect(todoLinkedEvent(todo({}))).toBeNull();
  });

  it("verwirft einen veralteten Bezug, wenn die Frist nicht mehr am Termin hängt", () => {
    expect(todoLinkedEvent(todo({ due_event_id: null, due_date: "2027-01-01", linked_event: camp }))).toBeNull();
    // Ab 1.19 (Verknüpfung) gilt der Bezug unabhängig von der Frist
    expect(todoLinkedEvent(todo({ due_event_id: null, linked_event: { ...camp, via: "link" } }))?.id).toBe("e1");
  });
});

describe("bundleByEvent / groupEntries", () => {
  const a = todo({ id: "a", task: "Zelte", due_event_id: "e1", linked_event: camp, resolved_due_date: "2027-07-10" });
  const b = todo({ id: "b", task: "Menü", due_event_id: "e1", linked_event: camp, resolved_due_date: "2027-07-10" });
  const c = todo({ id: "c", task: "Allein", resolved_due_date: "2026-12-20" });

  it("fasst ab zwei Pendenzen desselben Termins zusammen", () => {
    const entries = bundleByEvent([a, c, b], TODAY);
    expect(entries.map((entry) => (entry.kind === "todo" ? entry.todo.id : entry.bundle.todos.map((item) => item.id).join("+")))).toEqual(["b+a", "c"]);
  });

  it("lässt ausgeschlossene Zeilen (z. B. Sammelpendenzen) einzeln", () => {
    expect(bundleByEvent([a, b], TODAY, (item) => item.id !== "a").every((entry) => entry.kind === "todo")).toBe(true);
  });

  it("ordnet den Kopf nach der frühesten offenen Frist ein und zählt die Pendenzen", () => {
    const early = { ...b, resolved_due_date: "2026-12-10" };
    const groups = groupEntries([a, early, c], TODAY);
    const overdue = groups.find((group) => group.key === "overdue");
    expect(overdue?.count).toBe(2);
    expect(overdue?.entries[0].kind).toBe("event");
    expect(groups.find((group) => group.key === "soon")?.count).toBe(1);
  });
});
