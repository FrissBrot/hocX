import { cleanup, fireEvent, render, screen, waitFor } from "@testing-library/react";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import type { ParticipantSummary, TodoListItem } from "@/types/api";

const api = vi.hoisted(() => vi.fn());
const toast = vi.hoisted(() => vi.fn());
vi.mock("@/lib/api/client", () => ({
  ApiError: class ApiError extends Error { constructor(message: string, public kind?: string, public status?: number, public detail?: unknown) { super(message); } },
  browserApiFetch: (url: string, init?: { method?: string; body?: string }) => api(url, init),
}));
vi.mock("@/contexts/toast-context", () => ({ useToast: () => toast }));
vi.mock("next/navigation", () => ({ useRouter: () => ({ push: vi.fn() }) }));
vi.mock("@/contexts/confirm-context", () => ({ useConfirm: () => vi.fn().mockResolvedValue(true), useChoice: () => vi.fn().mockResolvedValue("cancel") }));
vi.mock("@/components/ui/rich-text-editor", () => ({
  RichTextEditor: ({ value, onChange }: { value: string; onChange: (value: string) => void }) =>
    <textarea aria-label="Notizen-Editor" value={value} onChange={(event) => onChange(event.target.value)} />,
}));
import { TodoCreateModal } from "./todo-create-modal";
import { addGroupMembers } from "./todo-create-people";

const person = (id: string, name: string) => ({ id, display_name: name, is_active: true }) as ParticipantSummary;
const people = [person("p-1", "Lea Huber"), person("p-2", "Nico Bär"), person("p-3", "Mia Frei")];
const leitung = { kind: "circle", id: "c-1", name: "Leitung", system_key: null, participant_ids: ["p-1", "p-2", "p-fremd"] };
const created = { id: "todo-1", task: "Kurs besuchen", completion_mode: "individual" } as TodoListItem;

function routes(url: string, init?: { method?: string }) {
  if (url === "/api/todo-assign-groups") return Promise.resolve([leitung]);
  if (url === "/api/participants/assignment-visibility") return Promise.resolve({});
  if (url === "/api/todos" && init?.method === "POST") return Promise.resolve(created);
  if (url.endsWith("/create-submission")) return Promise.resolve({ assignment_id: "a-1", title: "Kurs", public_slug: "kurs", element_url: null, todo: { ...created, submission_assignment_id: "a-1" } });
  return Promise.resolve({});
}

function mount(props: Partial<Parameters<typeof TodoCreateModal>[0]> = {}) {
  const onCreated = vi.fn();
  render(<TodoCreateModal participants={people} todoBlocks={[]} tagSuggestions={[]} onClose={vi.fn()} onCreated={onCreated} {...props} />);
  return onCreated;
}

async function pickGroup() {
  fireEvent.click(screen.getByRole("button", { name: "Zugewiesen an" }));
  fireEvent.click(await screen.findByRole("option", { name: /Gruppe «Leitung»/ }));
  fireEvent.keyDown(document.activeElement ?? document.body, { key: "Escape" });
}

beforeEach(() => { vi.clearAllMocks(); api.mockImplementation(routes); });
afterEach(cleanup);

describe("addGroupMembers", () => {
  it("fügt nur auswählbare, noch fehlende Personen hinten an", () => {
    expect(addGroupMembers(["p-2"], leitung as never, (id) => id !== "p-fremd")).toEqual(["p-2", "p-1"]);
  });
});

describe("Neue Pendenz", () => {
  it("Gruppe fügt die Personen einmalig als Chips ein und nennt die Herkunft", async () => {
    mount();
    await pickGroup();
    expect(screen.getByRole("button", { name: "Lea Huber entfernen" })).toBeTruthy();
    expect(screen.getByRole("button", { name: "Nico Bär entfernen" })).toBeTruthy();
    expect(screen.getByTestId("todo-create-people-summary").textContent).toBe("2 Personen · aus Gruppe «Leitung»");
    fireEvent.click(screen.getByRole("button", { name: "Nico Bär entfernen" }));
    expect(screen.queryByRole("button", { name: "Nico Bär entfernen" })).toBeNull();
  });

  it("Kreis aus einer Liste ist in der Gruppenwahl als «aus Liste» beschriftet (1.16)", async () => {
    api.mockImplementation((url: string, init?: { method?: string }) =>
      url === "/api/todo-assign-groups" ? Promise.resolve([{ ...leitung, from_list: true }]) : routes(url, init));
    mount();
    fireEvent.click(screen.getByRole("button", { name: "Zugewiesen an" }));
    expect(await screen.findByRole("option", { name: "Gruppe «Leitung» aus Liste · 2 Personen" })).toBeTruthy();
  });

  it("Busse und Einsammeln nur mit Recht", () => {
    mount();
    expect(screen.queryByTestId("todo-create-fine")).toBeNull();
    expect(screen.queryByTestId("todo-create-collect")).toBeNull();
  });

  it("Strg+Enter erstellt und verkettet «keine Busse» und «Als Abgabe einsammeln»", async () => {
    const onCreated = mount({ canCollectSubmission: true, canSetFine: true });
    fireEvent.change(screen.getByLabelText("Aufgabe"), { target: { value: "Kurs besuchen" } });
    await pickGroup();
    fireEvent.click(screen.getByRole("checkbox", { name: /Als Abgabe einsammeln/ }));
    expect(screen.getByRole("button", { name: "Sammelpendenz mit Abgabe erstellen" })).toBeTruthy();
    fireEvent.click(screen.getByRole("switch", { name: "Busse bei verpasster Frist" }));
    fireEvent.keyDown(screen.getByLabelText("Aufgabe"), { key: "Enter", code: "Enter", ctrlKey: true });
    await waitFor(() => expect(onCreated).toHaveBeenCalledOnce());
    const calls = api.mock.calls.filter(([url, init]) => init?.method && !url.includes("assignment-visibility")).map(([url, init]) => `${init.method} ${url}`);
    expect(calls).toEqual(["POST /api/todos", "PUT /api/protocol-todos/todo-1/fine", "POST /api/protocol-todos/todo-1/create-submission"]);
    const body = JSON.parse(api.mock.calls.find(([url]) => url === "/api/todos")![1].body);
    expect(body).toMatchObject({ task: "Kurs besuchen", assigned_participant_ids: ["p-1", "p-2"], completion_mode: "individual" });
    expect(JSON.parse(api.mock.calls.find(([url]) => url.endsWith("/fine"))![1].body)).toEqual({ fine_mode: "none" });
    expect(onCreated.mock.calls[0][0].submission_assignment_id).toBe("a-1");
  });

  it("Schnellwahl «Nächste Sitzung» setzt den Marker statt eines Datums", async () => {
    mount();
    fireEvent.change(screen.getByLabelText("Aufgabe"), { target: { value: "Bericht" } });
    fireEvent.click(screen.getByRole("button", { name: "Nächste Sitzung" }));
    expect(screen.getByRole("button", { name: "Nächste Sitzung" }).getAttribute("aria-pressed")).toBe("true");
    fireEvent.click(screen.getByRole("button", { name: "Pendenz erstellen" }));
    await waitFor(() => expect(api.mock.calls.some(([url]) => url === "/api/todos")).toBe(true));
    const body = JSON.parse(api.mock.calls.find(([url]) => url === "/api/todos")![1].body);
    expect(body).toMatchObject({ due_marker: "next_session", due_date: null });
  });

  it("«Weitere Angaben» ist eingeklappt und lässt sich öffnen", () => {
    mount();
    const toggle = screen.getByRole("button", { name: /Weitere Angaben/ });
    expect(toggle.getAttribute("aria-expanded")).toBe("false");
    fireEvent.click(toggle);
    expect(toggle.getAttribute("aria-expanded")).toBe("true");
    expect(screen.getByRole("button", { name: "In Arbeit" })).toBeTruthy();
  });
});
