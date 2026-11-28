import { act, fireEvent, render, screen, waitFor } from "@testing-library/react";
import { expect, it, vi } from "vitest";
import type { ProtocolElement, ProtocolSummary, ProtocolTodo } from "@/types/api";

const api = vi.hoisted(() => vi.fn());
vi.mock("next/navigation", () => ({ useRouter: () => ({ push: vi.fn(), back: vi.fn(), refresh: vi.fn() }) }));
vi.mock("@/lib/api/client", () => ({
  ApiError: class ApiError extends Error {},
  browserApiFetch: (url: string, init?: unknown) => api(url, init),
}));
vi.mock("@/contexts/toast-context", () => ({ useToast: () => vi.fn() }));
const confirm = vi.hoisted(() => vi.fn());
vi.mock("@/contexts/confirm-context", () => ({ useConfirm: () => confirm }));
vi.mock("@/components/mobile/mobile-shell", () => ({ useMobileSession: () => ({ user: { id: "u-1", display: "Aktuar" } }) }));
vi.mock("@/lib/hooks/use-pdf-export", () => ({ usePdfExport: () => ({ busyByProtocol: {}, openOrGeneratePdf: vi.fn() }) }));
// Live-Ereignisse im Test auslösen: der Editor meldet seine Listener hier an.
const live = vi.hoisted(() => ({
  notes: [] as Array<(event: { session_notes: string }) => void>,
  resync: [] as Array<() => void>,
  markSynced: vi.fn(),
}));
vi.mock("@/lib/hooks/use-protocol-collaboration", () => {
  const subscribe = <T,>(list: T[]) => (listener: T) => {
    list.push(listener);
    return () => {
      list.splice(list.indexOf(listener), 1);
    };
  };
  const collab = {
    status: "live",
    hasOtherActiveEditors: () => false,
    otherPresence: [],
    isLockedByOther: () => false,
    lockField: vi.fn(),
    unlockField: vi.fn(),
    onFieldUpdate: () => () => {},
    onStatusChanged: () => () => {},
    onAgendaChanged: () => () => {},
    onListChanged: () => () => {},
    onStructureChanged: () => () => {},
    onNotesChanged: subscribe(live.notes),
    onResync: subscribe(live.resync),
    beginResync: vi.fn(),
    markSynced: live.markSynced,
    sendFieldUpdate: vi.fn(),
  };
  return { useProtocolCollaboration: () => collab, useFieldLocks: () => ({}) };
});

import * as apiClient from "@/lib/api/client";
import { MobileProtocolEditor } from "./mobile-protocol-editor";

function renderEditor(status: string) {
  api.mockResolvedValue([]);
  confirm.mockReset().mockResolvedValue(true);
  const protocol = {
    id: "p-1",
    protocol_number: "P-7",
    title: "Hock",
    status,
    session_notes: "Kassier fehlt",
    template_id: "t-1",
    protocol_date: "2026-11-18",
  } as unknown as ProtocolSummary;
  const view = render(
    <MobileProtocolEditor
      protocol={protocol}
      initialElements={[]}
      initialTodos={{}}
      initialImages={{}}
      availableParticipants={[]}
      availableAccounts={[]}
      initialFinanceTransactions={{}}
      initialPendingTodos={[]}
      forceReadOnly={false}
    />,
  );
  fireEvent.click(screen.getByRole("button", { name: "Notizen" }));
  return Object.assign(screen.getByRole("textbox", { name: "Sitzungsnotizen" }) as HTMLTextAreaElement, { unmountEditor: view.unmount });
}

// Abgeschlossene Protokolle sind eingefroren (Backend: 409 auf session_notes). Mobil liess das
// Notiz-Blatt trotzdem bearbeiten: getippter Text scheiterte erst beim Speichern.
it("shows the session notes of a finalized protocol read-only", () => {
  expect(renderEditor("abgeschlossen").readOnly).toBe(true);
});

it("keeps the session notes editable while the protocol is open", () => {
  expect(renderEditor("durchgeführt").readOnly).toBe(false);
});

// Collaboration-Audit F-09: die Unmount-Bereinigung löschte nur den Timer, die letzten ~800 ms
// Eingabe gingen bei Navigation oder Wechsel Desktop/Mobil ohne Hinweis verloren.
it("saves pending session notes immediately when the editor unmounts", () => {
  const notes = renderEditor("durchgeführt");
  api.mockClear();
  fireEvent.change(notes, { target: { value: "Kassier fehlt, Revisor auch" } });
  expect(api).not.toHaveBeenCalled();
  notes.unmountEditor();
  const patches = api.mock.calls.filter(([url, init]) => url === "/api/protocols/p-1" && (init as RequestInit | undefined)?.method === "PATCH");
  expect(patches).toHaveLength(1);
  expect(JSON.parse(String((patches[0][1] as RequestInit).body))).toEqual({
    session_notes: "Kassier fehlt, Revisor auch",
    expected_session_notes: "Kassier fehlt",
  });
});

it("closing the notes sheet saves only once", () => {
  const notes = renderEditor("durchgeführt");
  api.mockClear();
  fireEvent.change(notes, { target: { value: "Neu" } });
  fireEvent.click(screen.getByRole("button", { name: "Schliessen" }));
  notes.unmountEditor();
  const patches = api.mock.calls.filter(([url, init]) => url === "/api/protocols/p-1" && (init as RequestInit | undefined)?.method === "PATCH");
  expect(patches).toHaveLength(1);
});

// Collaboration 1.7: Sitzungsnotizen kommen live vom Server (vorher erst nach dem Neuladen).
it("takes over notes another person saved while nothing is typed here", () => {
  const notes = renderEditor("durchgeführt");
  act(() => live.notes.forEach((listener) => listener({ session_notes: "Kassier fehlt. Revisor entschuldigt." })));
  expect(notes.value).toBe("Kassier fehlt. Revisor entschuldigt.");
  notes.unmountEditor();
});

it("keeps unsaved own notes when another person saves theirs", () => {
  const notes = renderEditor("durchgeführt");
  fireEvent.change(notes, { target: { value: "Mein Entwurf" } });
  act(() => live.notes.forEach((listener) => listener({ session_notes: "Fremde Fassung" })));
  expect(notes.value).toBe("Mein Entwurf");
  api.mockClear();
  notes.unmountEditor();
  // Gespeichert wird gegen den Stand, auf dem der Entwurf beruht: der Server meldet den Konflikt
  const patch = api.mock.calls.find(([url, init]) => url === "/api/protocols/p-1" && (init as RequestInit | undefined)?.method === "PATCH");
  expect(JSON.parse(String((patch![1] as RequestInit).body))).toEqual({ session_notes: "Mein Entwurf", expected_session_notes: "Kassier fehlt" });
});

// Collaboration-Audit F-03: nach einer Lücke in den Revisionen lädt der Editor den Stand nach.
it("reloads status and notes after a missed live event and reports the revision", async () => {
  const notes = renderEditor("durchgeführt");
  api.mockImplementation(async (url: string) =>
    url === "/api/protocols/p-1" ? { id: "p-1", status: "abgeschlossen", session_notes: "Vom Server", revision: 42 } : []
  );
  await act(async () => {
    live.resync.forEach((listener) => listener());
    await Promise.resolve();
  });
  await waitFor(() => expect(live.markSynced).toHaveBeenCalledWith(42));
  expect(notes.value).toBe("Vom Server");
  expect(notes.readOnly).toBe(true);
  api.mockResolvedValue([]);
  notes.unmountEditor();
});

// Collaboration 1.7 (User-Entscheid): auch mobil geht beim Abhaken der Ausgangsstatus mit, und
// derselbe Konfliktdialog fragt nach, wenn jemand anderes den Status inzwischen geändert hat.
function renderWithTodo() {
  confirm.mockReset();
  // jsdom kennt scrollIntoView nicht (Chipleiste der Abschnitte)
  Element.prototype.scrollIntoView = vi.fn();
  const todo = { id: "t-1", task: "Grill holen", todo_status_id: "s-open", todo_status_code: "open", tags: [] } as unknown as ProtocolTodo;
  const elements = [{
    id: "e-1", sort_index: 1, section_name_snapshot: "Pendenzen", is_visible_snapshot: true,
    blocks: [{ id: "b-1", element_type_code: "todo", is_editable_snapshot: true, is_visible_snapshot: true, configuration_snapshot_json: {} }],
  }] as unknown as ProtocolElement[];
  const protocol = { id: "p-1", protocol_number: "P-7", title: "Hock", status: "durchgeführt", template_id: "t-1", protocol_date: "2026-11-18" } as unknown as ProtocolSummary;
  const view = render(
    <MobileProtocolEditor
      protocol={protocol}
      initialElements={elements}
      initialTodos={{ "b-1": [todo] }}
      initialImages={{}}
      availableParticipants={[]}
      availableAccounts={[]}
      initialFinanceTransactions={{}}
      initialPendingTodos={[]}
      forceReadOnly={false}
    />,
  );
  const toggle = view.container.querySelector(".mobile-todo-row button, .mobile-todo-row input") as HTMLElement;
  return { toggle, view };
}

function todoPatches() {
  return api.mock.calls
    .filter(([url, init]) => url === "/api/protocol-todos/t-1" && (init as RequestInit | undefined)?.method === "PATCH")
    .map(([, init]) => JSON.parse(String((init as RequestInit).body)));
}

function statusConflict() {
  const { ApiError: MockedApiError } = apiClient as unknown as { ApiError: new (message: string) => Error };
  return Object.assign(new MockedApiError("Inzwischen von jemand anderem geändert"), {
    status: 409,
    detail: { code: "version_conflict", fields: ["todo_status_id"], current: { todo_status_id: "s-progress", todo_status_code: "in_progress" }, changed_by: "Andrea" },
  });
}

it("sends the status it started from when ticking off a todo", async () => {
  api.mockResolvedValue([]);
  const { toggle, view } = renderWithTodo();
  api.mockClear();
  api.mockResolvedValue({ id: "t-1", task: "Grill holen", todo_status_id: "done", todo_status_code: "done" });
  await act(async () => {
    fireEvent.click(toggle);
  });
  const [patch] = todoPatches();
  expect(patch.expected).toEqual({ todo_status_id: "s-open" });
  expect(confirm).not.toHaveBeenCalled();
  api.mockResolvedValue([]);
  view.unmount();
});

it("asks with the conflict dialog and keeps the other version by default", async () => {
  api.mockResolvedValue([]);
  const { toggle, view } = renderWithTodo();
  api.mockClear();
  api.mockRejectedValueOnce(statusConflict());
  confirm.mockResolvedValue(false); // Enter/Escape: «Fassung von Andrea behalten»
  await act(async () => {
    fireEvent.click(toggle);
  });
  await waitFor(() => expect(confirm).toHaveBeenCalledOnce());
  const question = confirm.mock.calls[0][0] as { tone: string; confirmLabel: string; cancelLabel: string };
  expect(question).toMatchObject({ tone: "danger", confirmLabel: "Meine übernehmen", cancelLabel: "Fassung von Andrea behalten" });
  expect(todoPatches()).toHaveLength(1);
  api.mockResolvedValue([]);
  view.unmount();
});

it("«Meine übernehmen» saves on top of the other version", async () => {
  api.mockResolvedValue([]);
  const { toggle, view } = renderWithTodo();
  api.mockClear();
  api.mockRejectedValueOnce(statusConflict()).mockResolvedValue({ id: "t-1", task: "Grill holen", todo_status_code: "done" });
  confirm.mockResolvedValue(true);
  await act(async () => {
    fireEvent.click(toggle);
  });
  await waitFor(() => expect(todoPatches()).toHaveLength(2));
  expect(todoPatches()[1].expected).toEqual({ todo_status_id: "s-progress" });
  api.mockResolvedValue([]);
  view.unmount();
});
