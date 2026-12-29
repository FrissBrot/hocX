import { fireEvent, render, screen, waitFor } from "@testing-library/react";
import { beforeEach, describe, expect, it, vi } from "vitest";

const apiFetch = vi.fn();
const showToast = vi.fn();
vi.mock("@/lib/api/client", () => ({ browserApiBaseUrl: "", LONG_RUNNING_TIMEOUT_MS: 1, browserApiFetch: (...args: unknown[]) => apiFetch(...args) }));
vi.mock("@/contexts/toast-context", () => ({ useToast: () => showToast }));

import type { ParticipantSummary } from "@/types/api";
import { TodoTakeoverDialog, TodoTakeoverHint, type TakeoverCandidate } from "./event-todo-takeover";

const source: TakeoverCandidate = { id: "ev-old", title: "Leiteranlass 2025", event_date: "2025-03-15", tag: "Leiteranlass", todo_count: 3, preselect_count: 2, match: "tag" };
const bea = { id: "p-bea", display_name: "Bea Neu" } as ParticipantSummary;

const proposal = {
  can_see_people: true,
  rows: [
    { source_todo_id: "t1", task: "Saal reservieren", kind: "linked", preselected: true, already_taken: false, collective: false,
      assignee_ids: ["p-bea"], reasons: [{ code: "function", function: "Kassier" }], due_date: null, due_event: true, due_marker: null,
      offset_days: 0, due_in_past: false, file_count: 2 },
    { source_todo_id: "t2", task: "Protokoll-Pendenz", kind: "protocol", preselected: false, already_taken: false, collective: false,
      assignee_ids: [], reasons: [{ code: "gone", function: null }], due_date: "2027-03-01", due_event: false, due_marker: null,
      offset_days: -14, due_in_past: false, file_count: 0 },
    { source_todo_id: "t3", task: "Schon da", kind: "linked", preselected: false, already_taken: true, collective: true,
      assignee_ids: [], reasons: [{ code: "none", function: null }], due_date: null, due_event: true, due_marker: null,
      offset_days: 0, due_in_past: true, file_count: 0 },
  ],
};

beforeEach(() => {
  apiFetch.mockReset();
  showToast.mockReset();
  apiFetch.mockImplementation(async (url: string, init?: { method?: string; body?: string }) => {
    if (url.startsWith("/api/events/ev-new/todo-takeover/proposal")) return proposal;
    if (url === "/api/events/ev-new/todo-takeover" && init?.method === "POST") return { created: 1, skipped: 0 };
    throw new Error(url);
  });
});

describe("TodoTakeoverHint", () => {
  it("zeigt Zahl und Termin, öffnet und lässt sich ausblenden", () => {
    const onOpen = vi.fn();
    render(<TodoTakeoverHint hint={source} onOpen={onOpen} />);
    expect(screen.getByText("2 Pendenzen aus «Leiteranlass 2025» übernehmen?")).toBeTruthy();
    fireEvent.click(screen.getByRole("button", { name: "Ansehen" }));
    expect(onOpen).toHaveBeenCalled();
    fireEvent.click(screen.getByRole("button", { name: "Hinweis ausblenden" }));
    expect(screen.queryByText(/Pendenzen aus/)).toBeNull();
  });
});

describe("TodoTakeoverDialog", () => {
  it("wählt verknüpfte vor, zeigt Begründung und Herkunft und sendet nur die Auswahl", async () => {
    const onDone = vi.fn();
    render(
      <TodoTakeoverDialog eventId="ev-new" eventTitle="Leiteranlass 2027" candidates={{ suggestions: [source], others: [], hint: source }}
        participants={[bea]} initialSourceId="ev-old" onClose={vi.fn()} onDone={onDone} />,
    );
    await screen.findByDisplayValue("Saal reservieren");
    expect(apiFetch).toHaveBeenCalledWith("/api/events/ev-new/todo-takeover/proposal?source=ev-old");
    expect(screen.getByText("weil Funktion Kassier")).toBeTruthy();
    expect(screen.getByText("aus Protokoll")).toBeTruthy();
    expect(screen.getByText("bereits übernommen")).toBeTruthy();
    expect(screen.getByText("2 Dateien bleiben bei der früheren Pendenz")).toBeTruthy();
    const [first, second, third] = screen.getAllByRole("checkbox") as HTMLInputElement[];
    expect([first.checked, second.checked, third.checked]).toEqual([true, false, false]);
    expect(third.disabled).toBe(true);

    fireEvent.change(screen.getByDisplayValue("Saal reservieren"), { target: { value: "Saal reservieren 2027" } });
    fireEvent.click(screen.getByRole("button", { name: "1 Pendenz übernehmen" }));
    await waitFor(() => expect(onDone).toHaveBeenCalled());
    const [, init] = apiFetch.mock.calls.find(([url, options]) => url === "/api/events/ev-new/todo-takeover" && options?.method === "POST")!;
    expect(JSON.parse(init.body)).toEqual({
      source_event_id: "ev-old",
      items: [{ source_todo_id: "t1", task: "Saal reservieren 2027", assignee_ids: ["p-bea"], due_event: true, due_date: null, keep_marker: false }],
    });
    expect(showToast).toHaveBeenCalledWith("1 Pendenz übernommen", "success");
  });

  it("«Keine» wählt alles ab und sperrt das Übernehmen", async () => {
    render(
      <TodoTakeoverDialog eventId="ev-new" eventTitle="Leiteranlass 2027" candidates={{ suggestions: [source], others: [], hint: source }}
        participants={[bea]} initialSourceId="ev-old" onClose={vi.fn()} />,
    );
    await screen.findByDisplayValue("Saal reservieren");
    fireEvent.click(screen.getByRole("button", { name: "Keine" }));
    expect((screen.getByRole("button", { name: "Übernehmen" }) as HTMLButtonElement).disabled).toBe(true);
  });
});
