import { cleanup, fireEvent, render, screen, waitFor, within } from "@testing-library/react";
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
    fireEvent.click(screen.getByRole("button", { name: "Aktionen für Mia Frei" }));
    fireEvent.click(screen.getByRole("menuitem", { name: "Mia Frei entfernen" }));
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
    expect(await screen.findByText("Abgabe «Erste-Hilfe-Kurs besuchen» läuft")).toBeInTheDocument();
    expect(screen.getByText("3 Abgabefelder, 2 offen")).toBeInTheDocument();
    // Personen einer laufenden Abgabe entfernt man über ihr Abgabefeld
    fireEvent.click(screen.getByRole("button", { name: "Aktionen für Mia Frei" }));
    expect(screen.queryByRole("menuitem", { name: "Mia Frei entfernen" })).toBeNull();
    expect(screen.getByRole("menuitem", { name: "Abgabefeld öffnen" })).toBeInTheDocument();
  });

  it("locks task, due date and people of the group task of a submission", async () => {
    render(<TodoCollectiveModal todo={{ ...parent, submission_assignment_id: "sa-2" }} canEdit participants={people} tagSuggestions={[]} onClose={vi.fn()} onSaved={vi.fn()} onUpdated={vi.fn()} onDeleted={vi.fn()} />);
    expect(screen.getByLabelText("Aufgabe")).toBeDisabled();
    expect(screen.queryByRole("button", { name: "Offene abbrechen und abschliessen" })).toBeNull();
    expect(screen.queryByRole("button", { name: "Löschen" })).toBeNull();
    expect(screen.getByText(/Sammelpendenz aus einer Abgabe/)).toBeInTheDocument();
  });
});

describe("Detail der Sammelpendenz (1.15, Paket C)", () => {
  const today = new Date();
  const iso = (days: number) => { const d = new Date(today); d.setDate(d.getDate() + days); return `${d.getFullYear()}-${String(d.getMonth() + 1).padStart(2, "0")}-${String(d.getDate()).padStart(2, "0")}`; };
  const fromSubmission = [
    { todo_id: "s1", participant_id: "p1", name: "Lea Huber", todo_status_code: "done", completed_at: `${iso(-5)}T10:00:00Z`, due: iso(-3), occasion_title: "Sommerfest", occasion_date: iso(-17), fine_running: false, fine_running_amount: null },
    { todo_id: "s2", participant_id: "p2", name: "Nico Bär", todo_status_code: "open", completed_at: null, due: iso(-48), occasion_title: "Herbstwanderung", occasion_date: iso(-62), fine_running: true, fine_running_amount: null },
    { todo_id: "s3", participant_id: "p3", name: "Mia Frei", todo_status_code: "open", completed_at: null, due: iso(8), occasion_title: "Jahresabschluss", occasion_date: iso(-6), fine_running: false, fine_running_amount: null },
    { todo_id: "s4", participant_id: "p4", name: "Sara Keller", todo_status_code: "open", completed_at: null, due: iso(30), occasion_title: "Skiweekend", occasion_date: iso(16), opens_on: iso(16), fine_running: false, fine_running_amount: null },
  ];
  const submissionParent = { ...parent, submission_assignment_id: "sa-9", collective_members: fromSubmission, collective_total: 4, collective_done: 1 } as unknown as TodoListItem;

  it("shows figures, occasion and the filters overdue and opens later", () => {
    render(<TodoCollectiveModal todo={submissionParent} canEdit participants={people} tagSuggestions={[]} onClose={vi.fn()} onSaved={vi.fn()} onUpdated={vi.fn()} onDeleted={vi.fn()} />);
    expect(screen.getByText("Nächste Frist")).toBeInTheDocument();
    expect(screen.getByText(/^Herbstwanderung, /)).toBeInTheDocument();
    expect(screen.getByText("seit 48 Tagen fällig")).toBeInTheDocument();
    expect(screen.getAllByText("Überfällig").length).toBeGreaterThan(1); // Filter und Badge
    expect(screen.getByRole("columnheader", { name: "Status" })).toBeInTheDocument();
    expect(screen.getByRole("tab", { name: /Abgegeben/ })).toBeInTheDocument();
    // ohne Betrag (kein Kassen-/Berichtsrecht): nur das Badge, keine Spalte «Busse»
    expect(screen.getByText("Busse läuft")).toBeInTheDocument();
    expect(screen.queryByRole("columnheader", { name: "Busse" })).toBeNull();
    fireEvent.click(screen.getByRole("tab", { name: /Überfällig/ }));
    expect(screen.getByText("Nico Bär")).toBeInTheDocument();
    expect(screen.queryByText("Mia Frei")).toBeNull();
    fireEvent.click(screen.getByRole("tab", { name: /Öffnet später/ }));
    expect(screen.getByText("Sara Keller")).toBeInTheDocument();
    expect(screen.queryByText("Nico Bär")).toBeNull();
    // Entscheid 1: bei einer Abgabe kein «Offene abbrechen und abschliessen»
    expect(screen.queryByRole("button", { name: "Offene abbrechen und abschliessen" })).toBeNull();
  });

  it("shows the submission field name below the person", () => {
    const labelled = fromSubmission.map((member) => member.todo_id === "s1" ? { ...member, occasion_title: null, element_label: "Inserattext" } : member);
    render(<TodoCollectiveModal todo={{ ...submissionParent, collective_members: labelled } as TodoListItem} canEdit participants={people} tagSuggestions={[]} onClose={vi.fn()} onSaved={vi.fn()} onUpdated={vi.fn()} onDeleted={vi.fn()} />);
    expect(screen.getByText("Inserattext")).toBeInTheDocument();
    expect(screen.getByText("Abgegeben", { selector: ".badge, .badge *" })).toBeInTheDocument();
  });

  it("groups the fields of one person and hides a field named like the task", () => {
    const fields = [
      { todo_id: "f1", participant_id: "p1", name: "Lea Huber", todo_status_code: "done", completed_at: null, element_label: "Inserattext" },
      { todo_id: "f2", participant_id: "p2", name: "Nico Bär", todo_status_code: "open", completed_at: null, element_label: "Erste-Hilfe-Kurs besuchen" },
      { todo_id: "f3", participant_id: "p1", name: "Lea Huber", todo_status_code: "open", completed_at: null, element_label: "Foto" },
    ];
    render(<TodoCollectiveModal todo={{ ...submissionParent, collective_members: fields } as unknown as TodoListItem} canEdit participants={people} tagSuggestions={[]} onClose={vi.fn()} onSaved={vi.fn()} onUpdated={vi.fn()} onDeleted={vi.fn()} />);
    const rows = screen.getAllByRole("row").slice(1).map((row) => row.textContent ?? "");
    expect(rows[0]).toMatch(/Lea Huber.*Inserattext/);
    expect(rows[1]).toMatch(/Lea Huber.*Foto/);
    expect(rows[2]).toMatch(/Nico Bär/);
    expect(rows[2]).not.toMatch(/Erste-Hilfe-Kurs besuchen/);
  });

  it("explains an empty collective task and focuses the person picker", () => {
    render(<TodoCollectiveModal todo={{ ...parent, collective_members: [], collective_total: 0, collective_done: 0 } as TodoListItem} canEdit participants={people} tagSuggestions={[]} onClose={vi.fn()} onSaved={vi.fn()} onUpdated={vi.fn()} onDeleted={vi.fn()} />);
    expect(screen.getByText("Noch niemand zugewiesen")).toBeInTheDocument();
    fireEvent.click(screen.getByRole("button", { name: "Personen wählen" }));
    expect(document.activeElement).toBe(screen.getByRole("button", { name: "Person hinzufügen" }));
  });

  it("shows amounts in the fine column only when the backend sends them", () => {
    const withAmounts = fromSubmission.map((member) => member.todo_id === "s2" ? { ...member, fine_running_amount: 10 } : member);
    render(<TodoCollectiveModal todo={{ ...submissionParent, collective_members: withAmounts } as TodoListItem} canEdit participants={people} tagSuggestions={[]} onClose={vi.fn()} onSaved={vi.fn()} onUpdated={vi.fn()} onDeleted={vi.fn()} />);
    expect(screen.getByRole("columnheader", { name: "Busse" })).toBeInTheDocument();
    expect(screen.getByText(/läuft · .*10\.00/)).toBeInTheDocument();
  });

  it("leaves no fine trace when fines are switched off", () => {
    const off = fromSubmission.map((member) => ({ ...member, fine_running: null }));
    render(<TodoCollectiveModal todo={{ ...submissionParent, collective_members: off } as TodoListItem} canEdit showFine participants={people} tagSuggestions={[]} onClose={vi.fn()} onSaved={vi.fn()} onUpdated={vi.fn()} onDeleted={vi.fn()} />);
    expect(screen.queryByText("Busse läuft")).toBeNull();
    expect(screen.queryByText(/Busse:/)).toBeNull();
    expect(api).not.toHaveBeenCalledWith("/api/protocol-todos/parent-1/fine", undefined);
  });

  it("summarises the fine in plain text and the switch saves automatic or none", async () => {
    const onSaved = vi.fn();
    api.mockImplementation((url: string, init?: { method?: string }) => {
      if (url.endsWith("/fine") && !init?.method) return Promise.resolve({ fine_mode: "auto", rule_name: "Verspätet", can_manage: true, currency: "CHF", fine_fixed_amount: null, state: "ok", lines: [], total: 0, matching_rules: [] });
      if (url.startsWith("/api/todo-fines/")) return Promise.resolve([]);
      if (url === "/api/todo-fines") return Promise.resolve([{ todo_id: "c1", status: "pending" }, { todo_id: "x", status: "pending" }]);
      if (url.endsWith("/details") && !init?.method) return Promise.resolve({ notes: "", files: [] });
      return Promise.resolve(parent);
    });
    const running = members.map((member) => ({ ...member, fine_running: member.todo_id === "c3" }));
    render(<TodoCollectiveModal todo={{ ...parent, collective_members: running } as TodoListItem} canEdit showFine participants={people} tagSuggestions={[]} onClose={vi.fn()} onSaved={onSaved} onUpdated={vi.fn()} onDeleted={vi.fn()} />);
    expect(await screen.findByText(/Regel «Verspätet» \(automatisch\) · 1 laufen/)).toBeInTheDocument();
    expect(await screen.findByText(/1 eingefroren/)).toBeInTheDocument();
    fireEvent.click(screen.getByRole("switch", { name: "Busse bei verpasster Frist" }));
    expect(screen.getByText("Busse:").closest("p")).toHaveTextContent(/^Busse: keine Busse$/);
    fireEvent.click(screen.getByRole("button", { name: "Speichern" }));
    await waitFor(() => expect(onSaved).toHaveBeenCalledOnce());
    const put = api.mock.calls.find(([url, init]) => url === "/api/protocol-todos/parent-1/fine" && init?.method === "PUT");
    expect(JSON.parse(put![1].body)).toMatchObject({ fine_mode: "none" });
  });

  it("opens the task of a person from the actions menu", () => {
    const onOpenMember = vi.fn();
    render(<TodoCollectiveModal todo={parent} canEdit onOpenMember={onOpenMember} participants={people} tagSuggestions={[]} onClose={vi.fn()} onSaved={vi.fn()} onUpdated={vi.fn()} onDeleted={vi.fn()} />);
    fireEvent.click(screen.getByRole("button", { name: "Aktionen für Nico Bär" }));
    fireEvent.click(screen.getByRole("menuitem", { name: "Pendenz öffnen" }));
    expect(onOpenMember).toHaveBeenCalledWith("c2");
  });
});

describe("Erinnern und Frist je Person (1.16 T1)", () => {
  function mount(todo: TodoListItem = parent, onUpdated = vi.fn()) {
    render(<TodoCollectiveModal todo={todo} canEdit participants={people} tagSuggestions={[]} onClose={vi.fn()} onSaved={vi.fn()} onUpdated={onUpdated} onDeleted={vi.fn()} />);
    return onUpdated;
  }

  it("reminds one open person from the row and shows the result", async () => {
    api.mockImplementation((url: string, init?: { method?: string }) => Promise.resolve(
      url.endsWith("/remind") ? { reminded: 1, too_soon: 0, limited: 0, retry_at: null, todo: parent }
        : url.endsWith("/details") && !init?.method ? { notes: "", files: [] } : parent,
    ));
    mount();
    fireEvent.click(screen.getByRole("button", { name: "Mia Frei erinnern" }));
    await waitFor(() => expect(api).toHaveBeenCalledWith("/api/protocol-todos/c3/remind", expect.objectContaining({ method: "POST" })));
    await waitFor(() => expect(toast).toHaveBeenCalledWith("1 Person erinnert", "success"));
  });

  it("offers no reminder for a person who is done", () => {
    mount();
    fireEvent.click(screen.getByRole("button", { name: "Aktionen für Lea Huber" }));
    expect(screen.queryByRole("menuitem", { name: "Erinnern" })).toBeNull();
    expect(screen.queryByRole("button", { name: "Lea Huber erinnern" })).toBeNull();
    expect(screen.queryByRole("menuitem", { name: "Frist ändern" })).toBeNull();
  });

  it("reminds all open people after confirming and explains a too early second reminder", async () => {
    const { ApiError } = await import("@/lib/api/client");
    api.mockImplementation((url: string, init?: { method?: string }) => url.endsWith("/remind")
      ? Promise.reject(new ApiError("429", "http", 429, { code: "todo_reminder_too_soon", retry_at: "2026-12-13T09:00:00Z" }))
      : Promise.resolve(url.endsWith("/details") && !init?.method ? { notes: "", files: [] } : parent));
    mount();
    fireEvent.click(screen.getByRole("button", { name: "Alle Offenen erinnern" }));
    await waitFor(() => expect(api).toHaveBeenCalledWith("/api/protocol-todos/parent-1/remind", expect.objectContaining({ method: "POST" })));
    await waitFor(() => expect(toast).toHaveBeenCalledWith(expect.stringMatching(/^Schon erinnert\. Wieder möglich ab 13\.12\.2026/), "info"));
  });

  it("sets an own deadline for one person and shows it with the last reminder", async () => {
    const updated = {
      ...parent,
      collective_members: [members[0], members[1], {
        ...members[2], due: "2027-02-28", due_is_own: true, last_reminded_at: "2026-12-12T08:00:00Z", last_reminded_by: "Anna Muster",
      }],
    } as unknown as TodoListItem;
    api.mockImplementation((url: string, init?: { method?: string }) => Promise.resolve(
      url.endsWith("/own-due") ? updated : url.endsWith("/details") && !init?.method ? { notes: "", files: [] } : parent,
    ));
    const onUpdated = mount();
    fireEvent.click(screen.getByRole("button", { name: "Aktionen für Mia Frei" }));
    fireEvent.click(screen.getByRole("menuitem", { name: "Frist ändern" }));
    const input = screen.getByRole("textbox", { name: "Eigene Frist" });
    fireEvent.change(input, { target: { value: "28.02.2027" } });
    fireEvent.blur(input);
    fireEvent.click(within(screen.getByRole("dialog", { name: "Frist für Mia Frei" })).getByRole("button", { name: "Speichern" }));
    await waitFor(() => expect(api).toHaveBeenCalledWith("/api/protocol-todos/c3/own-due", expect.objectContaining({ method: "PUT", body: JSON.stringify({ due_date: "2027-02-28" }) })));
    await waitFor(() => expect(onUpdated).toHaveBeenCalled());
    expect(await screen.findByText("eigene Frist")).toBeInTheDocument();
    expect(screen.getByText("erinnert 12.12.2026 · Anna Muster")).toBeInTheDocument();
  });
});
