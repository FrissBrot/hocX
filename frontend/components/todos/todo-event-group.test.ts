import { describe, expect, it } from "vitest";

import type { TodoListItem } from "@/types/api";
import { bundleByEvent, todoLinkedEvent } from "./todo-event-group";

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

describe("bundleByEvent", () => {
  const a = todo({ id: "a", task: "Zelte", due_event_id: "e1", linked_event: camp, resolved_due_date: "2027-07-10" });
  const b = todo({ id: "b", task: "Menü", due_event_id: "e1", linked_event: camp, resolved_due_date: "2027-07-10" });
  const c = todo({ id: "c", task: "Allein", resolved_due_date: "2026-12-20" });
  const ids = (entries: ReturnType<typeof bundleByEvent>) =>
    entries.map((entry) => (entry.kind === "todo" ? entry.todo.id : entry.bundle.todos.map((item) => item.id).join("+")));

  it("fasst ab zwei Pendenzen desselben Termins an der Stelle der ersten zusammen", () => {
    expect(ids(bundleByEvent([a, c, b]))).toEqual(["a+b", "c"]);
  });

  it("lässt ausgeschlossene Zeilen (z. B. Sammelpendenzen) einzeln", () => {
    expect(ids(bundleByEvent([a, b], (item) => item.id !== "a"))).toEqual(["a", "b"]);
  });

  it("nimmt die erste offene Pendenz als massgebend", () => {
    const [entry] = bundleByEvent([{ ...a, todo_status_code: "done" }, b]);
    expect(entry.kind === "event" && entry.bundle.lead.id).toBe("b");
  });
});
