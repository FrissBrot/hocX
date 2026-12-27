import { act, fireEvent, render, screen, waitFor } from "@testing-library/react";
import { beforeEach, describe, expect, it, vi } from "vitest";

const { apiFetch, askMock, statusMock } = vi.hoisted(() => ({ apiFetch: vi.fn(), askMock: vi.fn(), statusMock: vi.fn() }));

vi.mock("@/lib/api/client", () => ({
  ApiError: class ApiError extends Error {},
  browserApiFetch: (...args: unknown[]) => apiFetch(...args),
  LONG_RUNNING_TIMEOUT_MS: 1,
}));
vi.mock("@/contexts/confirm-context", () => ({ useConfirm: () => vi.fn(async () => true) }));
vi.mock("next/link", () => ({
  default: ({ children, href, className }: { children: React.ReactNode; href: string; className?: string }) => <a href={href} className={className}>{children}</a>,
}));
vi.mock("@/lib/assistant/status", () => ({ loadAssistantStatus: statusMock }));
vi.mock("@/lib/assistant/stream", () => ({ askAssistantStream: askMock }));
vi.mock("@/lib/assistant/api", () => ({
  deleteAssistantConversation: vi.fn(), deleteAssistantHistory: vi.fn(), docsUrlForPath: (page: string) => page, loadAssistantConversation: vi.fn(),
  loadAssistantHistory: vi.fn(), safeAppPath: (path: string) => path, sendAssistantFeedback: vi.fn(),
}));

import { AssistantPanel } from "./assistant-panel";

const analysis = {
  headers: ["event_date", "title"],
  rows: [["2027-03-14", "Waldtag"], ["2027-03-21", "Höck"]],
  column_map: { event_date: "event_date", title: "title" },
  preview: {
    detected_columns: ["event_date", "title"], resolved_map: {}, valid_count: 2, error_count: 0, duplicate_count: 1,
    rows: [
      { row_number: 2, event_date: "2027-03-14", event_end_date: null, tag: null, title: "Waldtag", description: null, participant_count: 0, error: null, status: "ready", notes: [] },
      { row_number: 3, event_date: "2027-03-21", event_end_date: null, tag: null, title: "Höck", description: null, participant_count: 0, error: null, status: "duplicate",
        duplicate: { kind: "existing", event_id: "e1", title: "Höck", event_date: "2027-03-21" }, notes: [] },
    ],
  },
  year: 2027, year_source: "heading", assumptions: [], questions: [], series: [], columns: [], ignored_rows: 1,
};

describe("Importe über den Assistenten (1.19 I4)", () => {
  beforeEach(() => {
    Element.prototype.scrollIntoView = vi.fn();
    apiFetch.mockReset();
    askMock.mockReset();
    statusMock.mockReset().mockResolvedValue({ available: true, quota: null });
  });

  it("ohne Schalter der Organisation gibt es keine Büroklammer", () => {
    render(<AssistantPanel onClose={vi.fn()} pageLabel="Termine" area="events" maxChars={500} onNavigate={vi.fn()} />);
    expect(screen.queryByRole("button", { name: "Datei oder Text anhängen" })).toBeNull();
  });

  it("Text → lokaler Vorschlag → Vorschau als Karten → Übernehmen über den Termin-Import, nie über das Modell", async () => {
    apiFetch.mockImplementation(async (url: string) => {
      if (url === "/api/assistant/import/analyze-text") return analysis;
      if (url === "/api/events/import-rows") {
        return { batch_id: "b1", created_count: 1, skipped_count: 1, skipped_duplicate_rows: [], events: [{ id: "x", title: "Waldtag", event_date: "2027-03-14" }] };
      }
      throw new Error(url);
    });
    render(<AssistantPanel onClose={vi.fn()} pageLabel="Termine" area="events" maxChars={500} importAvailable onNavigate={vi.fn()} />);
    fireEvent.click(screen.getByRole("button", { name: "Datei oder Text anhängen" }));
    fireEvent.click(await screen.findByRole("menuitem", { name: "Text als Terminliste deuten" }));
    expect(screen.getByText("Terminliste als Text")).toBeTruthy();
    fireEvent.change(screen.getByRole("textbox", { name: "Deine Frage" }), { target: { value: "Jahresprogramm 2027\n14.3. Waldtag\n21.3. Höck" } });
    await act(async () => {
      fireEvent.click(screen.getByRole("button", { name: "Vorschlag erstellen" }));
    });
    expect(apiFetch.mock.calls[0][0]).toBe("/api/assistant/import/analyze-text");
    expect(JSON.parse(apiFetch.mock.calls[0][1].body)).toEqual({ text: "Jahresprogramm 2027\n14.3. Waldtag\n21.3. Höck", answers: { year: null, series: {} } });
    expect(await screen.findByText("Importvorschlag: Termine")).toBeTruthy();
    expect(screen.getByText("Ohne KI gedeutet")).toBeTruthy();
    expect(screen.getByText("Noch nichts angelegt.")).toBeTruthy();
    fireEvent.click(screen.getByRole("button", { name: "Vorschau öffnen" }));
    expect(await screen.findByRole("heading", { name: "Vorschau: Termine" })).toBeTruthy();
    const cards = screen.getByRole("list", { name: "Erkannte Termine" });
    expect(cards.querySelectorAll("li").length).toBe(2);
    await act(async () => {
      fireEvent.click(screen.getByRole("button", { name: "1 Termine importieren" }));
    });
    await waitFor(() => expect(apiFetch.mock.calls.some(([url]) => url === "/api/events/import-rows")).toBe(true));
    const [, init] = apiFetch.mock.calls.find(([url]) => url === "/api/events/import-rows")!;
    const body = JSON.parse(init.body);
    expect(body.source).toBe("assistant");
    expect(body.options.selected_rows).toEqual([2]);
    expect(await screen.findByText("1 Termin angelegt")).toBeTruthy();
    // Der Assistent (Modell) wurde nie gefragt
    expect(askMock).not.toHaveBeenCalled();
  });

  it("eine angehängte Datei geht an die Datei-Route", async () => {
    apiFetch.mockResolvedValue(analysis);
    render(<AssistantPanel onClose={vi.fn()} pageLabel="Termine" area="events" maxChars={500} importAvailable onNavigate={vi.fn()} />);
    const input = document.querySelector<HTMLInputElement>('[data-testid="assistant-import-file"]')!;
    await act(async () => {
      fireEvent.change(input, { target: { files: [new File(["x"], "programm.jpg", { type: "image/jpeg" })] } });
    });
    expect(screen.getByText("programm.jpg")).toBeTruthy();
    await act(async () => {
      fireEvent.click(screen.getByRole("button", { name: "Vorschlag erstellen" }));
    });
    expect(apiFetch.mock.calls[0][0]).toBe("/api/assistant/import/analyze-file");
    expect(apiFetch.mock.calls[0][1].body).toBeInstanceOf(FormData);
  });

  it("Enter im Text-Importmodus geht nie an den Anbieter; Strg+Enter erstellt den Vorschlag", async () => {
    apiFetch.mockResolvedValue(analysis);
    render(<AssistantPanel onClose={vi.fn()} pageLabel="Termine" area="events" maxChars={500} importAvailable onNavigate={vi.fn()} />);
    fireEvent.click(screen.getByRole("button", { name: "Datei oder Text anhängen" }));
    fireEvent.click(await screen.findByRole("menuitem", { name: "Text als Terminliste deuten" }));
    const box = screen.getByRole("textbox", { name: "Deine Frage" });
    fireEvent.change(box, { target: { value: "14.3.2027 Waldtag" } });
    fireEvent.keyDown(box, { key: "Enter" });
    expect(askMock).not.toHaveBeenCalled();
    expect(apiFetch).not.toHaveBeenCalled();
    await act(async () => {
      fireEvent.keyDown(box, { key: "Enter", ctrlKey: true });
    });
    expect(askMock).not.toHaveBeenCalled();
    expect(apiFetch.mock.calls[0][0]).toBe("/api/assistant/import/analyze-text");
  });

  it("KI-Deutung (1.19 I5): erst nach Klick mit Bestätigungssatz, Rückfragen ohne neuen Aufruf", async () => {
    const offered = { ...analysis, ai: { form: "text", offered: true, blocked: null, used: false, error: null, dropped: 0, provider: "Infomaniak", tariff: 5, replay: null } };
    const replay = { form: "text", header_row: null, roles: {}, rows: [["1", "1", "14.3.2027", "", "", "", "Waldtag", "", "", ""]] };
    const used = { ...analysis, ai: { ...offered.ai, offered: false, used: true, dropped: 1, replay } };
    apiFetch.mockImplementation(async (url: string, init: { body: string }) => {
      if (url !== "/api/assistant/import/analyze-text") throw new Error(url);
      const body = JSON.parse(init.body);
      return body.ai || body.ai_replay ? used : offered;
    });
    render(<AssistantPanel onClose={vi.fn()} pageLabel="Termine" area="events" maxChars={500} importAvailable onNavigate={vi.fn()} />);
    fireEvent.click(screen.getByRole("button", { name: "Datei oder Text anhängen" }));
    fireEvent.click(await screen.findByRole("menuitem", { name: "Text als Terminliste deuten" }));
    fireEvent.change(screen.getByRole("textbox", { name: "Deine Frage" }), { target: { value: "Waldtag 14.3.2027" } });
    await act(async () => {
      fireEvent.click(screen.getByRole("button", { name: "Vorschlag erstellen" }));
    });
    expect(await screen.findByText(/geht der erkannte Text pseudonymisiert an Infomaniak \(Schweiz\)/)).toBeTruthy();
    expect(JSON.parse(apiFetch.mock.calls[0][1].body).ai).toBeUndefined();
    await act(async () => {
      fireEvent.click(screen.getByRole("button", { name: "Mit KI deuten" }));
    });
    expect(JSON.parse(apiFetch.mock.calls[1][1].body)).toMatchObject({ ai: true, ai_ack: true });
    expect(await screen.findByText("Mit KI gedeutet")).toBeTruthy();
    expect(screen.getByText("1 Angabe ohne Beleg in der Datei verworfen.")).toBeTruthy();
  });
});
