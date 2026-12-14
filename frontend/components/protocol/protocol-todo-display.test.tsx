import { fireEvent, render, screen } from "@testing-library/react";
import { describe, expect, it, vi } from "vitest";

vi.mock("@/contexts/toast-context", () => ({ useToast: () => vi.fn() }));

import type { ParticipantSummary, ProtocolSummary, ProtocolTodo } from "@/types/api";
import { TodoMiniMenu } from "./protocol-editor-shared";
import { SessionTodosSection } from "./session-todos-section";
import { TodoDeleteButton, TodoDueChip, TodoProgress, isLaterAssignee, personInitials, protocolTodoDue, protocolTodoDueTone, todoDoneLabel, todoDueBadgeLabel, todoDueTriggerClass, todoLaterPeople } from "./protocol-todo-display";
import { TodoAddRow } from "./todo-add-row";

// Pendenzen im Protokoll: Fälligkeit farbig nach derselben Regel wie die Übersicht (dueInfo,
// 14 Tage), erledigte durchgestrichen an ihrer Position, Fortschritt und Initialen.

const today = "2026-11-22";
const base = { due_date: null, due_marker: null, resolved_due_date: null, todo_status_code: "open", submission_assignment_id: null };

describe("protocolTodoDueTone", () => {
  it("rot überfällig, gelb innerhalb von 14 Tagen, sonst neutral", () => {
    expect(protocolTodoDueTone({ ...base, due_date: "2026-11-21" }, today)).toBe("overdue");
    expect(protocolTodoDueTone({ ...base, due_date: "2026-11-22" }, today)).toBe("soon");
    expect(protocolTodoDueTone({ ...base, resolved_due_date: "2026-12-06" }, today)).toBe("soon");
    expect(protocolTodoDueTone({ ...base, resolved_due_date: "2026-12-07" }, today)).toBe("normal");
    expect(protocolTodoDueTone(base, today)).toBe("normal");
  });

  it("erledigte Pendenzen sind nie rot oder gelb", () => {
    const tone = protocolTodoDueTone({ ...base, due_date: "2026-01-01", todo_status_code: "done" }, today);
    expect(tone).toBe("done");
    expect(todoDueTriggerClass(tone)).toBe("todo-due-trigger");
  });
});

describe("todoDueBadgeLabel", () => {
  const t = (key: string, values?: Record<string, string | number>) =>
    key === "todoDueOverdueBadge" ? `Überfällig · ${values?.date}` : key === "todoDueToday" ? "Heute" : `In ${values?.count} Tagen`;
  it("zeigt «Überfällig · TT.MM.», «Heute», «In N Tagen», sonst den bisherigen Text", () => {
    expect(todoDueBadgeLabel(protocolTodoDue({ ...base, due_date: "2026-11-20" }, today), "20.11.2026", t)).toBe("Überfällig · 20.11.");
    expect(todoDueBadgeLabel(protocolTodoDue({ ...base, due_date: "2026-11-22" }, today), "22.11.2026", t)).toBe("Heute");
    expect(todoDueBadgeLabel(protocolTodoDue({ ...base, due_date: "2026-11-27" }, today), "27.11.2026", t)).toBe("In 5 Tagen");
    expect(todoDueBadgeLabel(protocolTodoDue({ ...base, due_date: "2027-01-10" }, today), "10.01.2027", t)).toBe("10.01.2027");
    expect(todoDueBadgeLabel(protocolTodoDue(base, today), "Kein Enddatum", t)).toBe("Kein Enddatum");
    expect(todoDueBadgeLabel(protocolTodoDue({ ...base, due_date: "2026-11-01", todo_status_code: "done" }, today), "01.11.2026", t)).toBe("01.11.2026");
  });
});

describe("TodoMiniMenu als Fälligkeits-Badge", () => {
  it("trägt die Farbklasse und öffnet weiter das Fälligkeitsmenü", () => {
    render(
      <TodoMiniMenu label="21.11.2026" triggerClassName={todoDueTriggerClass("overdue")} leading={<span>überfällig</span>}>
        {() => <button type="button">Kein Enddatum</button>}
      </TodoMiniMenu>
    );
    const trigger = screen.getByRole("button", { name: /überfällig.*21\.11\.2026/ });
    expect(trigger).toHaveClass("mini-menu-trigger", "todo-due-trigger-overdue");
    fireEvent.click(trigger);
    expect(trigger).toHaveAttribute("aria-expanded", "true");
    expect(screen.getByRole("button", { name: "Kein Enddatum" })).toBeInTheDocument();
  });

  it("setzt den Fokus beim Öffnen ins Menü und gibt ihn mit Escape an das Badge zurück", () => {
    render(
      <TodoMiniMenu label="Kein Enddatum">
        {() => <button type="button">Kein Enddatum wählen</button>}
      </TodoMiniMenu>
    );
    const trigger = screen.getByRole("button", { name: /Kein Enddatum/ });
    trigger.focus();
    fireEvent.click(trigger);
    expect(screen.getByRole("button", { name: "Kein Enddatum wählen" })).toHaveFocus();
    fireEvent.keyDown(screen.getByRole("button", { name: "Kein Enddatum wählen" }), { key: "Escape" });
    expect(trigger).toHaveAttribute("aria-expanded", "false");
    expect(trigger).toHaveFocus();
  });
});

describe("Fortschritt und Initialen", () => {
  it("zeigt nur den Satz «X offen · Y erledigt», ohne Balken (Design «Pendenzen im Protokoll»)", () => {
    render(<TodoProgress done={1} total={3} />);
    expect(screen.getByText("2 offen · 1 erledigt")).toBeInTheDocument();
    expect(screen.queryByRole("progressbar")).toBeNull();
  });

  it("bildet Initialen aus höchstens zwei Namensteilen", () => {
    expect(personInitials("anna maria muster")).toBe("AM");
    expect(personInitials(null)).toBe("");
  });
});

describe("SessionTodosSection", () => {
  const anna = { id: "pa-1", display_name: "Anna Muster", joined_at: null, left_at: null } as unknown as ParticipantSummary;
  const todo = (id: string, task: string, status: string, due?: string) => ({
    id, task, todo_status_code: status, protocol_element_block_id: "b-1", assigned_participant_id: "pa-1",
    assigned_participant_name: "Anna Muster", due_date: due ?? null, due_marker: null, due_event_id: null,
    resolved_due_date: null, tags: [],
  }) as unknown as ProtocolTodo;

  it("streicht erledigte durch, lässt sie an ihrer Stelle und färbt überfällige Fälligkeit", () => {
    vi.useFakeTimers();
    vi.setSystemTime(new Date(2026, 10, 22, 12));
    render(
      <SessionTodosSection
        sectionTag="Vorstand"
        todos={[todo("t-1", "Offen eins", "open", "2026-11-20"), todo("t-2", "Erledigt", "done"), todo("t-3", "Offen zwei", "open")]}
        isReadOnly={false}
        participants={[anna]}
        dueEvents={[]}
        protocol={{ id: "p-1", protocol_date: "2026-11-22" } as unknown as ProtocolSummary}
        onUpdate={vi.fn()}
        onDelete={vi.fn()}
        onPendingUpdate={vi.fn()}
        onPendingDone={vi.fn()}
      />
    );
    const cards = Array.from(document.querySelectorAll("article.todo-card"));
    expect(cards.map((card) => card.classList.contains("todo-card-strike"))).toEqual([false, true, false]);
    expect(screen.getAllByText("AM").length).toBeGreaterThan(0);
    const overdue = document.querySelector(".todo-due-trigger-overdue");
    expect(overdue).not.toBeNull();
    expect(overdue?.textContent).toContain("überfällig");
    // Löschen als Papierkorb je Zeile, Erledigt-Kreis mit Namen
    expect(screen.getAllByRole("button", { name: "Pendenz löschen" })).toHaveLength(3);
    expect(screen.getByRole("button", { name: "Pendenz wieder öffnen" })).toBeInTheDocument();
    vi.useRealTimers();
  });

  it("Fälligkeit nur einmal je Zeile; erledigte zeigen «Erledigt TT.MM.»", () => {
    const next = { ...todo("t-1", "Nächste", "open"), due_marker: "next_session", resolved_due_date: "2026-12-17" } as unknown as ProtocolTodo;
    const done = { ...todo("t-2", "Fertig", "done"), completed_at: new Date(2026, 11, 8, 10).toISOString() } as unknown as ProtocolTodo;
    render(
      <SessionTodosSection
        sectionTag="Vorstand"
        todos={[next, done]}
        isReadOnly={false}
        participants={[anna]}
        dueEvents={[]}
        protocol={{ id: "p-1", protocol_date: "2026-11-22" } as unknown as ProtocolSummary}
        onUpdate={vi.fn()}
        onDelete={vi.fn()}
        onPendingUpdate={vi.fn()}
        onPendingDone={vi.fn()}
      />
    );
    // je Zeile genau ein Fälligkeits-Chip (früher Menü plus zusätzliches Badge mit Datum)
    const cards = Array.from(document.querySelectorAll("article.todo-card"));
    expect(cards.map((card) => card.querySelectorAll(".todo-due-trigger").length)).toEqual([1, 1]);
    expect(document.querySelector(".pill")).toBeNull();
    expect(screen.getByText("Erledigt 08.12.")).toBeInTheDocument();
  });
});

describe("Design «Pendenzen im Protokoll»", () => {
  const t = (key: string, values?: Record<string, string | number>) => (key === "todoDoneOn" ? `Erledigt ${values?.date}` : key);

  it("«Erledigt TT.MM.» nach dem lokalen Abschlussdatum, ohne Datum nichts", () => {
    expect(todoDoneLabel(new Date(2026, 11, 8, 23, 30).toISOString(), t)).toBe("Erledigt 08.12.");
    expect(todoDoneLabel(null, t)).toBeNull();
    expect(todoDoneLabel("kein Datum", t)).toBeNull();
  });

  it("Fälligkeits-Chip: Kalender-Symbol, Text und Farbe; Farbe auch für Screenreader", () => {
    render(<TodoDueChip label="In 3 Tagen" tone="soon" />);
    const chip = screen.getByText(/In 3 Tagen/);
    expect(chip).toHaveClass("todo-chip", "todo-due-trigger-soon");
    expect(chip.querySelector("svg")).not.toBeNull();
    expect(chip).toHaveTextContent("bald fällig");
  });

  it("Löschen ist ein Symbolknopf mit Namen", () => {
    const onDelete = vi.fn();
    render(<TodoDeleteButton onDelete={onDelete} />);
    fireEvent.click(screen.getByRole("button", { name: "Pendenz löschen" }));
    expect(onDelete).toHaveBeenCalledTimes(1);
  });

  it("bündelt Personen je Block mit Anzahl, ohne andernorts abgeschlossene", () => {
    const people = todoLaterPeople([
      { assigned_participant_id: "pa-1", assigned_participant_name: "Lea Huber", closed_in_protocol_id: null },
      { assigned_participant_id: "pa-1", assigned_participant_name: "Lea Huber", closed_in_protocol_id: null },
      { assigned_participant_id: "pa-2", assigned_participant_name: "Nico Bär", closed_in_protocol_id: "p-9" },
      { assigned_participant_id: null, assigned_participant_name: null, closed_in_protocol_id: null },
    ] as never);
    expect(people).toEqual([{ id: "pa-1", name: "Lea Huber", count: 2 }]);
    const visibility = { "pa-1": { can_see: false, reason: "draft_later" }, "pa-2": { can_see: false, reason: "missing_read" } } as never;
    expect(isLaterAssignee(visibility, "pa-1")).toBe(true);
    expect(isLaterAssignee(visibility, "pa-2")).toBe(false);
    expect(isLaterAssignee(visibility, null)).toBe(false);
  });

  it("neue Pendenz: Knopf öffnet die Zeile mit Fokus, Enter legt an", () => {
    const onAdd = vi.fn();
    const onChange = vi.fn();
    render(<TodoAddRow value="" onChange={onChange} onAdd={onAdd} startOpen={false} />);
    fireEvent.click(screen.getByRole("button", { name: "Pendenz hinzufügen" }));
    const input = screen.getByRole("textbox", { name: "Neue Pendenz" });
    expect(input).toHaveFocus();
    fireEvent.change(input, { target: { value: "Lokal reservieren" } });
    expect(onChange).toHaveBeenCalledWith("Lokal reservieren");
    fireEvent.keyDown(input, { key: "Enter" });
    expect(onAdd).toHaveBeenCalledTimes(1);
    fireEvent.click(screen.getByRole("button", { name: "Hinzufügen" }));
    expect(onAdd).toHaveBeenCalledTimes(2);
  });

  it("leerer Block: Eingabezeile gleich offen", () => {
    render(<TodoAddRow value="" onChange={vi.fn()} onAdd={vi.fn()} startOpen />);
    expect(screen.getByRole("textbox", { name: "Neue Pendenz" })).toBeInTheDocument();
    expect(screen.queryByRole("button", { name: "Pendenz hinzufügen" })).toBeNull();
  });
});
