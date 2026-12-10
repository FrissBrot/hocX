import { cleanup, fireEvent, render, screen, waitFor } from "@testing-library/react";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import type { ParticipantSummary, TodoListItem } from "@/types/api";

const api = vi.hoisted(() => vi.fn());
const toast = vi.hoisted(() => vi.fn());
vi.mock("@/lib/api/client", () => ({
  ApiError: class ApiError extends Error { constructor(message: string, public kind?: string, public status?: number, public detail?: unknown) { super(message); } },
  browserApiFetch: (url: string, init?: { method?: string }) => api(url, init),
}));
vi.mock("@/contexts/toast-context", () => ({ useToast: () => toast }));
vi.mock("@/lib/inbox/inbox-store", () => ({ useInboxSubjectSeen: vi.fn() }));
vi.mock("next/navigation", () => ({ useRouter: () => ({ push: vi.fn() }) }));
vi.mock("@/contexts/confirm-context", () => ({ useConfirm: () => vi.fn().mockResolvedValue(true) }));
vi.mock("@/components/ui/rich-text-editor", () => ({
  RichTextEditor: ({ value, onChange, readOnly }: { value: string; onChange: (value: string) => void; readOnly?: boolean }) =>
    <textarea aria-label="Notizen-Editor" value={value} readOnly={readOnly} onChange={(event) => onChange(event.target.value)} />,
}));
import { collectiveCounts, collectiveStatusCode, TodoCollectiveModal } from "./todo-collective";

const members = [
  { todo_id: "c1", participant_id: "p1", name: "Lea Huber", todo_status_code: "done", completed_at: "2026-11-12T10:00:00Z" },
  { todo_id: "c2", participant_id: "p2", name: "Nico Bär", todo_status_code: "in_progress", completed_at: null },
  { todo_id: "c3", participant_id: "p3", name: "Mia Frei", todo_status_code: "open", completed_at: null },
];
const parent = {
  id: "parent-1", task: "Erste-Hilfe-Kurs besuchen", tags: ["Ausbildung"], todo_status_id: 2, todo_status_code: "in_progress",
  completion_mode: "individual", collective_total: 3, collective_done: 1, collective_members: members, protocol_id: null,
  due_date: "2027-01-31", resolved_due_date: "2027-01-31",
} as unknown as TodoListItem;
const people = [{ id: "p1", display_name: "Lea Huber" }, { id: "p4", display_name: "Sara Keller" }] as ParticipantSummary[];

beforeEach(() => {
  vi.clearAllMocks();
  api.mockImplementation((url: string, init?: { method?: string }) => Promise.resolve(url.endsWith("/details") && !init?.method ? { notes: "Kosten übernimmt die Organisation", files: [] } : parent));
});
afterEach(cleanup);

describe("collective helpers", () => {
  it("counts people and derives the parent status like the database trigger", () => {
    expect(collectiveCounts(members)).toMatchObject({ total: 3, done: 1, inProgress: 1, open: 1, closed: 1 });
    expect(collectiveStatusCode(members, "open")).toBe("in_progress");
    expect(collectiveStatusCode([{ ...members[0] }, { ...members[1], todo_status_code: "cancelled" }], "open")).toBe("done");
    expect(collectiveStatusCode([{ ...members[2], todo_status_code: "cancelled" }], "open")).toBe("cancelled");
    expect(collectiveStatusCode([{ ...members[2] }], "done")).toBe("open");
  });
});

describe("TodoCollectiveModal", () => {
  function mount(onUpdated = vi.fn()) {
    render(<TodoCollectiveModal todo={parent} canEdit participants={people} tagSuggestions={[]} onClose={vi.fn()} onSaved={vi.fn()} onUpdated={onUpdated} onDeleted={vi.fn()} />);
    return onUpdated;
  }

  it("lists every person with status and filters open ones", () => {
    mount();
    expect(screen.getByText("Lea Huber")).toBeInTheDocument();
    expect(screen.getByText("Nico Bär")).toBeInTheDocument();
    fireEvent.click(screen.getByRole("tab", { name: /Erledigt/ }));
    expect(screen.queryByText("Nico Bär")).toBeNull();
    expect(screen.getByText("Lea Huber")).toBeInTheDocument();
  });

  it("closes the open ones after confirming", async () => {
    const onUpdated = mount();
    fireEvent.click(screen.getByRole("button", { name: "Offene abbrechen und abschliessen" }));
    await waitFor(() => expect(api).toHaveBeenCalledWith("/api/protocol-todos/parent-1/collective/close", expect.objectContaining({ method: "POST" })));
    await waitFor(() => expect(onUpdated).toHaveBeenCalled());
  });

  it("removes a person by deleting her own todo", async () => {
    const onUpdated = mount();
    fireEvent.click(screen.getByRole("button", { name: "Mia Frei entfernen" }));
    await waitFor(() => expect(api).toHaveBeenCalledWith("/api/protocol-todos/c3", expect.objectContaining({ method: "DELETE" })));
    await waitFor(() => expect(onUpdated).toHaveBeenCalledWith(expect.objectContaining({ collective_total: 2 }), "c3"));
  });

  it("saves fields for all on the parent only", async () => {
    const onSaved = vi.fn();
    render(<TodoCollectiveModal todo={parent} canEdit participants={people} tagSuggestions={[]} onClose={vi.fn()} onSaved={onSaved} onUpdated={vi.fn()} onDeleted={vi.fn()} />);
    fireEvent.change(screen.getByLabelText("Aufgabe"), { target: { value: "Kurs besuchen" } });
    fireEvent.click(screen.getByRole("button", { name: "Speichern" }));
    await waitFor(() => expect(onSaved).toHaveBeenCalledOnce());
    const patch = api.mock.calls.find(([url, init]) => url === "/api/protocol-todos/parent-1" && init?.method === "PATCH");
    expect(JSON.parse(patch![1].body)).toEqual({ task: "Kurs besuchen" });
  });
});

describe("Sammelpendenz und Abgabe (1.14)", () => {
  it("collects the group task as a submission with one field per person, internal by default", async () => {
    const collected = { assignment_id: "sa-1", title: "Erste-Hilfe-Kurs besuchen", created_at: "2026-12-01T08:00:00Z", element_status: "open", submitted_at: null, element_url: null, files: [], can_stop: false, access_mode: "internal", collective: { total: 3, open: 2, submitted: 0, closed: 1 } };
    let created = false;
    api.mockImplementation((url: string, init?: { method?: string }) => {
      if (url.endsWith("/submission")) return created ? Promise.resolve(collected) : Promise.reject(new Error("404"));
      if (url.endsWith("/create-submission")) { created = true; return Promise.resolve({ assignment_id: "sa-1", title: parent.task, public_slug: "kurs", element_url: null, todo: parent }); }
      return Promise.resolve(url.endsWith("/details") && !init?.method ? { notes: "", files: [] } : parent);
    });
    render(<TodoCollectiveModal todo={parent} canEdit canCollectSubmission participants={people} tagSuggestions={[]} onClose={vi.fn()} onSaved={vi.fn()} onUpdated={vi.fn()} onDeleted={vi.fn()} />);
    fireEvent.click(await screen.findByRole("button", { name: "Abgabe erstellen" }));
    await waitFor(() => expect(api).toHaveBeenCalledWith("/api/protocol-todos/parent-1/create-submission", { method: "POST", body: JSON.stringify({ access_mode: "internal" }) }));
    expect(await screen.findByText("Abgabe läuft")).toBeInTheDocument();
    expect(screen.getByText("3 Abgabefelder, 2 offen")).toBeInTheDocument();
    // Personen einer laufenden Abgabe entfernt man über ihr Abgabefeld
    expect(screen.queryByRole("button", { name: "Mia Frei entfernen" })).toBeNull();
  });

  it("locks task, due date and people of the group task of a submission", async () => {
    render(<TodoCollectiveModal todo={{ ...parent, submission_assignment_id: "sa-2" }} canEdit participants={people} tagSuggestions={[]} onClose={vi.fn()} onSaved={vi.fn()} onUpdated={vi.fn()} onDeleted={vi.fn()} />);
    expect(screen.getByLabelText("Aufgabe")).toBeDisabled();
    expect(screen.queryByRole("button", { name: "Offene abbrechen und abschliessen" })).toBeNull();
    expect(screen.queryByRole("button", { name: "Löschen" })).toBeNull();
    expect(screen.getByText(/Sammelpendenz aus einer Abgabe/)).toBeInTheDocument();
  });
});
