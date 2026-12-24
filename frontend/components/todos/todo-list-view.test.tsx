import { cleanup, fireEvent, render, screen, waitFor, within } from "@testing-library/react";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import type { TodoListItem } from "@/types/api";

// Pendenzen-Liste nach Design «Pendenzen neu» (1.15, Paket A): Einzelzeilen ohne Abhak-Feld,
// Personen mit Status-Badge und laufender Busse, Fehler-Toast mit «Erneut versuchen», «Datei
// hochladen» in «Meine Aufgaben», Kalender als dritte Ansicht (erst bei Wahl geladen).

const api = vi.hoisted(() => vi.fn());
const toast = vi.hoisted(() => vi.fn());
const running = vi.hoisted(() => ({ ids: new Set<string>() }));
vi.mock("@/lib/api/client", () => ({
  browserApiFetch: (url: string, init?: unknown) => api(url, init),
  ApiError: class ApiError extends Error { detail: unknown; constructor(detail: unknown) { super("api"); this.detail = detail; } },
}));
vi.mock("@/contexts/toast-context", () => ({ useToast: () => toast }));
vi.mock("@/lib/inbox/inbox-store", () => ({ markInboxSubjectSeen: vi.fn() }));
vi.mock("next/navigation", () => ({ useRouter: () => ({ push: vi.fn() }) }));
vi.mock("@/lib/hooks/use-tag-config", () => ({ useTagConfig: () => ({ tagConfig: {} }) }));
vi.mock("@/lib/hooks/use-infinite-scroll", () => ({ useInfiniteScroll: () => () => undefined }));
vi.mock("@/lib/fines", () => ({ useTodoFinesEnabled: () => true }));
vi.mock("@/components/todos/use-running-todo-fines", () => ({ useRunningTodoFines: () => running.ids }));
vi.mock("@/components/documents/export-dialog", () => ({ DocumentExportButton: () => null }));
vi.mock("@/lib/permissions", () => ({
  can: (session: { permissions?: string[] } | null, key: string) => !!session?.permissions?.includes(key),
}));
vi.mock("@/components/todos/todo-calendar-view", () => ({
  TodoCalendarView: ({ todos }: { todos: TodoListItem[] }) => <div data-testid="calendar-view">{todos.length}</div>,
}));
import { TodoListView } from "./todo-list-view";

function iso(offset: number): string {
  const date = new Date();
  date.setDate(date.getDate() + offset);
  return `${date.getFullYear()}-${String(date.getMonth() + 1).padStart(2, "0")}-${String(date.getDate()).padStart(2, "0")}`;
}

function todo(overrides: Partial<TodoListItem>): TodoListItem {
  return {
    id: "t1", task: "Aufgabe", todo_status_id: 1, todo_status_code: "open", tags: [], due_date: null, resolved_due_date: null,
    assigned_user_id: null, assigned_participant_id: null, assigned_participant_name: null, protocol_id: null,
    submission_assignment_id: null, parent_id: null, completed_at: null,
    ...overrides,
  } as TodoListItem;
}

const session = { permissions: ["meetings.edit", "meetings.read"], user: { id: "me" } } as never;

const parent = todo({
  id: "p", task: "Anlassberichte", completion_mode: "individual", submission_assignment_id: "s1", collective_with_submission: true,
  collective_total: 2, collective_done: 1, collective_next_due: iso(-5), collective_overdue: 1,
  collective_members: [
    { todo_id: "c1", participant_id: "n", name: "Nico Bär", todo_status_code: "open", completed_at: null, due: iso(-5) },
    { todo_id: "c2", participant_id: "l", name: "Lea Huber", todo_status_code: "done", completed_at: "2026-09-20T10:00:00Z", due: iso(-40), element_label: "Inserattext" },
  ],
});
const digest = todo({ id: "c1", task: "Anlassbericht · Herbstwanderung", parent_id: "p", submission_assignment_id: "s1", resolved_due_date: iso(-5), assigned_participant_id: "n", assigned_participant_name: "Nico Bär" });
const plain = todo({ id: "t2", task: "Hallenbelegung bestätigen", resolved_due_date: iso(-2) });

beforeEach(() => {
  vi.clearAllMocks();
  running.ids = new Set(["c1"]);
});
afterEach(cleanup);

describe("TodoListView (Liste nach Design s1/s2)", () => {
  it("Einzelzeile einer Sammelpendenz: Zeichen statt Abhak-Feld, Herkunft «erledigt sich mit der Datei»", () => {
    render(<TodoListView allTodos={[parent, digest, plain]} myTodos={[]} session={session} />);
    const row = screen.getByRole("button", { name: "Anlassbericht · Herbstwanderung" }).closest("tr") as HTMLElement;
    expect(within(row).getByRole("img", { name: /Person einer Sammelpendenz/ })).toBeInTheDocument();
    expect(within(row).queryByRole("button", { name: /erledigt markieren|Als erledigt/ })).toBeNull();
    expect(row).toHaveTextContent("Aus Sammelpendenz «Anlassberichte» · erledigt sich mit der Datei");
    expect(within(row).getByText("Busse läuft")).toBeInTheDocument();
  });

  it("aufgeklappte Personen zeigen Status-Badge, «eingereicht» und laufende Busse", () => {
    render(<TodoListView allTodos={[parent, digest, plain]} myTodos={[]} session={session} />);
    const expand = screen.getByRole("button", { name: "Personen von «Anlassberichte» zeigen" });
    fireEvent.click(expand);
    expect(screen.getByRole("button", { name: "Personen von «Anlassberichte» ausblenden" })).toHaveAttribute("aria-expanded", "true");
    const nico = screen.getAllByText("Nico Bär").map((node) => node.closest("tr") as HTMLElement).find((tr) => tr.classList.contains("todo-collective-member-row"));
    expect(nico).toBeDefined();
    expect(within(nico as HTMLElement).getByText("Offen")).toHaveClass("badge");
    expect(within(nico as HTMLElement).getByText("Busse läuft")).toBeInTheDocument();
    expect(within(nico as HTMLElement).getByText(/seit 5 Tagen überfällig/)).toBeInTheDocument();
    const lea = screen.getByText("Lea Huber").closest("tr") as HTMLElement;
    expect(within(lea).getByText("Erledigt")).toHaveClass("badge");
    expect(lea).toHaveTextContent("eingereicht 20.09.");
  });

  it("aufgeklappte Personen nennen das Abgabefeld bzw. den Anlass, sonst keine Zeile", () => {
    render(<TodoListView allTodos={[parent, digest, plain]} myTodos={[]} session={session} />);
    fireEvent.click(screen.getByRole("button", { name: "Personen von «Anlassberichte» zeigen" }));
    const lea = screen.getByText("Lea Huber").closest("tr") as HTMLElement;
    expect(within(lea).getByText("Inserattext")).toHaveClass("todo-collective-member-label");
    const nico = screen.getAllByText("Nico Bär").map((node) => node.closest("tr") as HTMLElement).find((tr) => tr.classList.contains("todo-collective-member-row")) as HTMLElement;
    expect(nico.querySelector(".todo-collective-member-label")).toBeNull();
  });

  it("Status nicht gespeichert: springt zurück, Toast mit «Erneut versuchen» wiederholt", async () => {
    api.mockRejectedValueOnce(new Error("Keine Verbindung."));
    render(<TodoListView allTodos={[plain]} myTodos={[]} session={session} />);
    fireEvent.click(screen.getByRole("button", { name: "Als erledigt markieren" }));
    await waitFor(() => expect(toast).toHaveBeenCalled());
    const [message, type, options] = toast.mock.calls[0];
    expect(message).toBe("Status nicht gespeichert – «Hallenbelegung bestätigen» ist wieder offen. Keine Verbindung.");
    expect(type).toBe("error");
    expect(options.action.label).toBe("Erneut versuchen");
    expect(screen.getByRole("button", { name: "Als erledigt markieren" })).toHaveAttribute("aria-pressed", "false");
    api.mockResolvedValueOnce({});
    options.action.onClick();
    await waitFor(() => expect(api).toHaveBeenCalledTimes(2));
    expect(api.mock.calls[1][0]).toBe("/api/protocol-todos/t2");
  });

  it("Umschalter Liste | Board | Kalender: Kalender lädt erst bei Wahl", async () => {
    render(<TodoListView allTodos={[plain]} myTodos={[]} session={session} />);
    const tabs = screen.getByRole("tablist", { name: "Ansicht" });
    expect(within(tabs).getAllByRole("tab").map((tab) => tab.textContent)).toEqual(["Liste", "Board", "Kalender"]);
    expect(screen.queryByTestId("calendar-view")).toBeNull();
    fireEvent.click(within(tabs).getByRole("tab", { name: "Kalender" }));
    expect(await screen.findByTestId("calendar-view")).toHaveTextContent("1");
  });
});

describe("TodoListView personal (Meine Aufgaben, s6 / Upload 1.17)", () => {
  const own = todo({ id: "o1", task: "Kursbestätigung", submission_assignment_id: "s2", resolved_due_date: iso(30), assigned_participant_id: "me" });

  it("ohne Spalten «Zugewiesen» und «Aktion»; Upload-Knopf in der ersten Spalte nur bei eigener offener Abgabe-Pendenz", () => {
    render(<TodoListView personal allTodos={null} myTodos={[own, plain]} session={session} />);
    expect(screen.queryByRole("columnheader", { name: "Zugewiesen" })).toBeNull();
    expect(screen.getAllByRole("columnheader")).toHaveLength(3);
    const row = screen.getByRole("button", { name: "Kursbestätigung" }).closest("tr") as HTMLElement;
    const [button, link] = within(row).getAllByRole("button", { name: "Datei hochladen: Kursbestätigung" });
    expect(button.closest("td")).toHaveClass("todo-v2-check-cell");
    // Link in der Quellzeile mit leisem Zusatz
    expect(link).toHaveTextContent("Datei hochladen");
    expect(link.closest(".todo-v2-source")).toHaveTextContent("oder hierher ziehen");
    expect(screen.queryByRole("button", { name: "Datei hochladen: Hallenbelegung bestätigen" })).toBeNull();
    expect(within(screen.getByRole("tablist", { name: "Ansicht" })).getAllByRole("tab").map((tab) => tab.textContent)).toEqual(["Liste", "Kalender"]);
  });

  it("Knopf öffnet den Dialog (Tastatur-Weg statt Ziehen), ohne die Zeile doppelt auszulösen", async () => {
    render(<TodoListView personal allTodos={null} myTodos={[own]} session={session} />);
    const [button] = screen.getAllByRole("button", { name: "Datei hochladen: Kursbestätigung" });
    button.focus();
    fireEvent.click(button);
    // Der Dialog wird erst beim Öffnen geladen; der Knopf sendet nichts selbst
    expect(api).not.toHaveBeenCalled();
  });

  it("Datei auf die Zeile ziehen: «Loslassen zum Hochladen», Upload über den Abgabe-Weg, danach erledigt und «… hochgeladen»", async () => {
    api.mockResolvedValueOnce({ status: { files: [{ id: "f1", scan_status: "clean" }] }, errors: [] });
    render(<TodoListView personal allTodos={null} myTodos={[own]} session={session} />);
    const row = screen.getByRole("button", { name: "Kursbestätigung" }).closest("tr") as HTMLElement;
    const file = new File(["%PDF"], "Kurs.pdf", { type: "application/pdf" });
    const dataTransfer = { types: ["Files"], files: [file], dropEffect: "none" };
    fireEvent.dragEnter(row, { dataTransfer });
    fireEvent.dragOver(row, { dataTransfer });
    expect(row).toHaveClass("todo-v2-row-drop");
    expect(row).toHaveTextContent("Loslassen zum Hochladen");
    fireEvent.drop(row, { dataTransfer });
    await waitFor(() => expect(toast).toHaveBeenCalledWith("Kurs.pdf hochgeladen", "success"));
    expect(api.mock.calls[0][0]).toBe("/api/protocol-todos/o1/submission-upload");
    expect((api.mock.calls[0][1] as { method: string }).method).toBe("POST");
    const doneRow = screen.getByRole("button", { name: "Kursbestätigung" }).closest("tr") as HTMLElement;
    await waitFor(() => expect(doneRow).toHaveClass("table-row-done"));
    expect(doneRow).toHaveTextContent("Kurs.pdf hochgeladen");
    expect(screen.queryByRole("button", { name: "Datei hochladen: Kursbestätigung" })).toBeNull();
  });

  it("Ziehen von Text statt Dateien bleibt ohne Wirkung; Fehler des Servers als Toast", async () => {
    render(<TodoListView personal allTodos={null} myTodos={[own]} session={session} />);
    const row = screen.getByRole("button", { name: "Kursbestätigung" }).closest("tr") as HTMLElement;
    fireEvent.dragEnter(row, { dataTransfer: { types: ["text/plain"], files: [] } });
    expect(row).not.toHaveClass("todo-v2-row-drop");
    api.mockRejectedValueOnce(new Error("offline"));
    const dataTransfer = { types: ["Files"], files: [new File(["x"], "a.exe")] };
    fireEvent.drop(row, { dataTransfer });
    await waitFor(() => expect(toast).toHaveBeenCalledWith("«a.exe» konnte nicht hochgeladen werden.", "error"));
    expect(row).not.toHaveClass("table-row-done");
  });
});

describe("TodoListView Pendenzenliste: Upload bei eigener Abgabe-Pendenz (1.17)", () => {
  it("eigene offene Abgabe-Pendenz mit «eigene Pendenzen erledigen» zeigt Knopf und Link, fremde nicht", () => {
    const member = { permissions: ["todos.complete_own"], user: { id: "me" } } as never;
    const mine = todo({ id: "m1", task: "Bericht Lager", submission_assignment_id: "s3", resolved_due_date: iso(10), assigned_participant_id: "me" });
    const other = todo({ id: "m2", task: "Bericht Weekend", submission_assignment_id: "s3", resolved_due_date: iso(10), assigned_participant_id: "x" });
    render(<TodoListView allTodos={[mine, other]} myTodos={[]} session={member} canEdit={false} />);
    expect(screen.getAllByRole("button", { name: "Datei hochladen: Bericht Lager" })).toHaveLength(2);
    expect(screen.queryByRole("button", { name: "Datei hochladen: Bericht Weekend" })).toBeNull();
  });
});

describe("TodoListView: Pendenzen desselben Termins (1.18)", () => {
  const camp = { id: "e1", visible: true, title: "Sommerlager", event_date: iso(10), via: "due_event" };
  const tents = todo({ id: "a", task: "Zelte bestellen", due_event_id: "e1", linked_event: camp, resolved_due_date: iso(10), assigned_participant_ids: ["n"], assigned_participant_names: ["Nico Bär"] });
  const menu = todo({ id: "b", task: "Menüplan", due_event_id: "e1", linked_event: camp, resolved_due_date: iso(10), assigned_participant_ids: ["l"], assigned_participant_names: ["Lea Huber"] });

  it("fasst sie unter einem Termin-Kopf zusammen, jede mit eigener Person", () => {
    render(<TodoListView allTodos={[tents, menu, plain]} myTodos={[]} session={session} />);
    const head = screen.getByTestId("todo-event-head");
    expect(head).toHaveTextContent("Sommerlager");
    expect(head).toHaveTextContent("2 Pendenzen");
    const tentsRow = screen.getByRole("button", { name: "Zelte bestellen" }).closest("tr") as HTMLElement;
    expect(tentsRow).toHaveClass("todo-event-child-row");
    expect(within(tentsRow).getByText("Nico Bär")).toBeInTheDocument();
    // Zuklappen blendet die Pendenzen aus, der Kopf bleibt
    fireEvent.click(within(head).getByRole("button", { name: "Pendenzen zu «Sommerlager» ausblenden" }));
    expect(screen.queryByRole("button", { name: "Zelte bestellen" })).toBeNull();
    expect(screen.getByRole("button", { name: "Pendenzen zu «Sommerlager» zeigen" })).toHaveAttribute("aria-expanded", "false");
  });

  it("zeigt ohne Sicht auf den Termin einen neutralen Kopf ohne Titel und Datum", () => {
    const hidden = { id: "e2", visible: false, title: null, event_date: null, via: "due_event" };
    render(<TodoListView allTodos={[{ ...tents, due_event_id: "e2", linked_event: hidden }, { ...menu, due_event_id: "e2", linked_event: hidden }]} myTodos={[]} session={session} />);
    const head = screen.getByTestId("todo-event-head");
    expect(head).toHaveTextContent("Gemeinsamer Termin");
    expect(head).not.toHaveTextContent("Sommerlager");
  });

  it("eine einzelne Pendenz eines Termins bleibt eine normale Zeile", () => {
    render(<TodoListView allTodos={[tents, plain]} myTodos={[]} session={session} />);
    expect(screen.queryByTestId("todo-event-head")).toBeNull();
    expect(screen.getByRole("button", { name: "Zelte bestellen" }).closest("tr")).not.toHaveClass("todo-event-child-row");
  });
});
