import { fireEvent, render, screen, waitFor, within } from "@testing-library/react";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

import type { TodoListItem } from "@/types/api";

import type { AgendaData, DashboardWidget, TodosData } from "./dashboard-types";
import { agendaDay, groupRows, todoDue, weekOffset } from "./widget-timeline";
import { AgendaWidgetBody, TodosWidgetBody, agendaBadge, todosBadge } from "./widgets-meetings";

// Widgets «Meine Pendenzen» und «Termine & Fristen» nach Design 6accd39c2348 (1.13): Gruppen,
// Fälligkeit, Abhaken mit «Rückgängig», Grössen, Nur-Lesen, leerer Zustand, Tastatur.

const api = vi.hoisted(() => vi.fn());
const toast = vi.hoisted(() => vi.fn());
vi.mock("next/navigation", () => ({ useRouter: () => ({ push: vi.fn() }) }));
vi.mock("@/lib/api/client", () => ({ browserApiFetch: api }));
vi.mock("@/contexts/toast-context", () => ({ useToast: () => toast }));
vi.mock("@/lib/inbox/inbox-store", () => ({ markInboxSubjectSeen: vi.fn(), notifyInboxChanged: vi.fn() }));

// Freitag, 4. Dezember 2026 (wie im Design)
const TODAY = new Date(2026, 11, 4, 10, 0, 0);

function todo(id: string, task: string, due: string | null, protocol: string | null = null): TodoListItem {
  return { id, task, todo_status_code: "open", todo_status_id: 1, resolved_due_date: due, protocol_number: protocol, protocol_id: protocol ? "p1" : null } as TodoListItem;
}

function widget<D>(data: D, actions: string[] = [], state: DashboardWidget["state"] = "normal"): DashboardWidget {
  return { state, actions, data: data as Record<string, unknown> };
}

const TODOS: TodosData = {
  items: [
    todo("t1", "Arbeitsweekend Hütte reservieren", "2026-10-30"),
    todo("t2", "Zeltvermietung auf Webseite", "2027-01-10", "2026/2027.3"),
    todo("t3", "Glühwurm-Inserat", "2027-07-04"),
    todo("t4", "Lagerfilm auf Webseite laden", null, "2026/2027.2"),
  ],
  open: 6,
  overdue: 1,
};

const AGENDA: AgendaData = {
  days: 28,
  items: [
    { kind: "event", id: "e1", title: "Samiglais-Izug", date: "2026-12-04", time: null, sub: "", category_id: 3 },
    { kind: "event", id: "e2", title: "Weinachtsmärt", date: "2026-12-05", time: "18:00", sub: "", category_id: 3 },
    { kind: "event", id: "e3", title: "3. Klasse", date: "2026-12-05", time: null, sub: "", category_id: 4 },
    { kind: "event", id: "e4", title: "Mariä Empfängnis", date: "2026-12-08", time: null, sub: "", category_id: 5, quiet: true },
    { kind: "deadline", id: "a1", title: "Lagerfotos Herbstlager", date: "2026-12-10", time: null, sub: "", submitted: 12, total: 18 },
    { kind: "deadline", id: "a2", title: "Lagerfotos", date: "2026-12-11", time: null, sub: "", element: "Gruppe Bär", element_ref: "manual-1", submitted: 0, total: 1 },
    { kind: "deadline", id: "a2", title: "Lagerfotos", date: "2026-12-11", time: null, sub: "", element: "Gruppe Wolf", element_ref: "manual-2", submitted: 1, total: 1 },
    { kind: "event", id: "e5", title: "Skiweekend", date: "2026-12-19", time: null, sub: "", category_id: 3 },
  ],
};

beforeEach(() => {
  vi.useFakeTimers({ toFake: ["Date"] });
  vi.setSystemTime(TODAY);
  api.mockResolvedValue({});
});

afterEach(() => {
  vi.useRealTimers();
  vi.clearAllMocks();
});

describe("widget-timeline", () => {
  it("ordnet Pendenzen nach Fälligkeit", () => {
    expect(todoDue("2026-10-30", "2026-12-04")).toEqual({ group: "overdue", tone: "bad", text: { key: "since", count: 35 } });
    expect(todoDue("2026-12-05", "2026-12-04")).toMatchObject({ group: "soon", tone: "soon", text: { key: "tomorrow" } });
    expect(todoDue("2027-01-10", "2026-12-04")).toMatchObject({ group: "soon", tone: null, text: { key: "inWeeks", count: 5 } });
    expect(todoDue("2027-07-04", "2026-12-04")).toMatchObject({ group: "later", text: { key: "year", year: 2027 } });
    expect(todoDue(null, "2026-12-04")).toMatchObject({ group: "later", text: { key: "none" } });
  });

  it("zählt Kalenderwochen ab Montag und stellt laufende Termine auf heute", () => {
    expect(weekOffset("2026-12-06", "2026-12-04")).toBe(0);
    expect(weekOffset("2026-12-07", "2026-12-04")).toBe(1);
    expect(weekOffset("2026-12-19", "2026-12-04")).toBe(2);
    expect(agendaDay("2026-11-30", "2026-12-04")).toBe("2026-12-04");
    expect(groupRows([1, 1, 2, 1], (n) => n).map((g) => g.rows.length)).toEqual([2, 1, 1]);
  });
});

describe("Meine Pendenzen", () => {
  it("zeigt Gruppen, Quelle und Fälligkeit wie im Design", () => {
    const { container } = render(<TodosWidgetBody widget={widget(TODOS, ["complete"])} />);
    const groups = [...container.querySelectorAll(".dash-group")].map((node) => node.textContent);
    expect(groups).toEqual(["Überfällig", "Nächste Wochen", "Später"]);
    const overdue = screen.getByText("Arbeitsweekend Hütte reservieren").closest("li")!;
    expect(within(overdue).getByText("Ohne Protokoll")).toBeInTheDocument();
    expect(within(overdue).getByText("seit 35 Tagen")).toBeInTheDocument();
    expect(overdue.querySelector(".dash-due-bad")).not.toBeNull();
    const next = screen.getByText("Zeltvermietung auf Webseite").closest("li")!;
    expect(within(next).getByText("Protokoll 2026/2027.3")).toBeInTheDocument();
    expect(within(next).getByText("in 5 Wochen")).toBeInTheDocument();
    expect(within(screen.getByText("Glühwurm-Inserat").closest("li")!).getByText("2027")).toBeInTheDocument();
    expect(within(screen.getByText("Lagerfilm auf Webseite laden").closest("li")!).getByText("ohne Termin")).toBeInTheDocument();
    // Vier von sechs offenen gezeigt: «2 weitere»
    expect(screen.getByText("2 weitere")).toBeInTheDocument();
  });

  it("Abhaken per Tastatur zeigt «Rückgängig» statt Toast und öffnet die Pendenz wieder", async () => {
    render(<TodosWidgetBody widget={widget(TODOS, ["complete"])} />);
    const check = screen.getByRole("checkbox", { name: "Zeltvermietung auf Webseite erledigt" });
    check.focus();
    expect(check).toHaveFocus();
    fireEvent.click(check); // Leertaste/Enter lösen auf <button> click aus
    await waitFor(() => expect(api).toHaveBeenCalledWith("/api/protocol-todos/t2", expect.objectContaining({ body: expect.stringContaining('"todo_status_id":3') })));
    expect(await screen.findByRole("status")).toHaveTextContent("Erledigt: Zeltvermietung auf Webseite");
    expect(check).toHaveAttribute("aria-checked", "true");
    expect(toast).not.toHaveBeenCalled();
    fireEvent.click(screen.getByRole("button", { name: "«Zeltvermietung auf Webseite» wieder öffnen" }));
    await waitFor(() => expect(api).toHaveBeenLastCalledWith("/api/protocol-todos/t2", expect.objectContaining({ body: expect.stringContaining('"todo_status_id":1') })));
    await waitFor(() => expect(screen.queryByRole("status")).toBeNull());
    expect(check).toHaveAttribute("aria-checked", "false");
  });

  it("Fehler beim Abhaken: Haken zurück und Fehlermeldung", async () => {
    api.mockRejectedValueOnce(new Error("Keine Verbindung"));
    render(<TodosWidgetBody widget={widget(TODOS, ["complete"])} />);
    const check = screen.getByRole("checkbox", { name: "Zeltvermietung auf Webseite erledigt" });
    fireEvent.click(check);
    await waitFor(() => expect(toast).toHaveBeenCalledWith("Keine Verbindung", "error"));
    expect(check).toHaveAttribute("aria-checked", "false");
    expect(screen.queryByRole("status")).toBeNull();
  });

  it("Nur lesen: keine Haken; Grösse S zeigt weniger Zeilen", () => {
    const many = { ...TODOS, items: [...TODOS.items, todo("t5", "Fünf", null), todo("t6", "Sechs", null)] };
    render(<TodosWidgetBody widget={widget(many, [], "read_only")} size="S" />);
    expect(screen.queryAllByRole("checkbox")).toHaveLength(0);
    expect(screen.queryByText("Fünf")).toBeNull();
    expect(screen.getByText("2 weitere")).toBeInTheDocument();
  });

  it("Kopf: Anzahl offen und überfällige", () => {
    const t = (key: string, values?: Record<string, string | number | Date>) => `${key}:${values?.count}`;
    render(<div>{todosBadge(widget(TODOS, ["complete"]), t)}</div>);
    expect(screen.getByText("timeline.openCount:6")).toBeInTheDocument();
    expect(screen.getByText("overdueCount:1")).toBeInTheDocument();
  });

  it("leer: Symbol, Titel und Hinweis", () => {
    render(<TodosWidgetBody widget={widget({ items: [], open: 0, overdue: 0 }, ["complete"], "empty")} />);
    expect(screen.getByText("Keine offenen Pendenzen")).toBeInTheDocument();
    expect(screen.getByText(/erscheinen hier, sobald das Protokoll abgeschlossen ist/)).toBeInTheDocument();
  });
});

describe("Termine & Fristen", () => {
  it("gruppiert nach Woche, Datumskachel, Kategorie und Frist mit Fortschritt", () => {
    const { container } = render(<AgendaWidgetBody widget={widget(AGENDA)} />);
    expect([...container.querySelectorAll(".dash-group")].map((node) => node.textContent)).toEqual(["Diese Woche", "Nächste Woche", "In 2 Wochen"]);
    const first = screen.getByText("Samiglais-Izug").closest("li")!;
    expect(first.querySelector(".dash-date-tile-today")).toHaveTextContent("Heute");
    expect(within(first).getByText("Leiteranlass")).toBeInTheDocument();
    // Zweiter Termin am selben Tag: Kachel versteckt, «Andere» ohne Kategorie
    const same = screen.getByText("3. Klasse").closest("li")!;
    expect(same.querySelector(".dash-date-tile-same")).not.toBeNull();
    expect(same.querySelector(".dash-event-category")).toBeNull();
    expect(screen.getByText("Mariä Empfängnis").closest("li")).toHaveClass("dash-event-quiet");
    const deadline = screen.getByText("Abgabe: Lagerfotos Herbstlager").closest("li")!;
    expect(within(deadline).getByText("12 von 18")).toBeInTheDocument();
    expect(within(deadline).getByText("Frist")).toBeInTheDocument();
    expect(within(deadline).getByRole("link")).toHaveAttribute("href", "/submission-assignments?assignment=a1");
    // Frist eines einzelnen Elements: eigene Zeile mit Element und dessen Fortschritt
    const element = screen.getByText("Abgabe: Lagerfotos · Gruppe Bär").closest("li")!;
    expect(within(element).getByText("0 von 1")).toBeInTheDocument();
    expect(within(screen.getByText("Abgabe: Lagerfotos · Gruppe Wolf").closest("li")!).getByText("1 von 1")).toBeInTheDocument();
  });

  it("Kopf: Zeitraum in Wochen", () => {
    const t = (key: string, values?: Record<string, string | number | Date>) => `${key}:${values?.count}`;
    render(<div>{agendaBadge(widget(AGENDA), t)}</div>);
    expect(screen.getByText("timeline.range:4")).toBeInTheDocument();
  });

  it("leer: Symbol, Titel und Hinweis", () => {
    render(<AgendaWidgetBody widget={widget({ items: [], days: 28 }, [], "empty")} />);
    expect(screen.getByText("In den nächsten 4 Wochen steht nichts an")).toBeInTheDocument();
    expect(screen.getByText("Termine und Abgabefristen erscheinen hier automatisch.")).toBeInTheDocument();
  });
});
