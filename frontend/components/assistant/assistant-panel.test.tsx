import { act, fireEvent, render, screen, waitFor } from "@testing-library/react";
import { beforeEach, describe, expect, it, vi } from "vitest";

const { askMock, statusMock, historyMock } = vi.hoisted(() => ({
  askMock: vi.fn(),
  statusMock: vi.fn(),
  historyMock: vi.fn(),
}));

vi.mock("@/lib/api/client", () => ({
  ApiError: class ApiError extends Error {},
  browserApiFetch: vi.fn(),
  LONG_RUNNING_TIMEOUT_MS: 1,
}));
vi.mock("@/contexts/confirm-context", () => ({ useConfirm: () => vi.fn(async () => true) }));
vi.mock("next/link", () => ({
  default: ({ children, href, className }: { children: React.ReactNode; href: string; className?: string }) => <a href={href} className={className}>{children}</a>,
}));
vi.mock("@/lib/assistant/status", () => ({ loadAssistantStatus: statusMock }));
vi.mock("@/lib/assistant/stream", () => ({ askAssistantStream: askMock }));
vi.mock("@/lib/assistant/api", () => ({
  deleteAssistantConversation: vi.fn(),
  deleteAssistantHistory: vi.fn(),
  docsUrlForPath: (page: string) => `https://docs.example/${page}`,
  loadAssistantConversation: vi.fn(),
  loadAssistantHistory: historyMock,
  safeAppPath: (path: string) => path,
  sendAssistantFeedback: vi.fn(async () => undefined),
}));

import { AssistantPanel } from "./assistant-panel";

function renderPanel(props: Partial<Parameters<typeof AssistantPanel>[0]> = {}) {
  const onClose = vi.fn();
  render(<AssistantPanel onClose={onClose} pageLabel="Protokolle" area="protocols" maxChars={500} onNavigate={vi.fn()} {...props} />);
  return { onClose };
}

const answer = {
  kind: "data_answer", question_id: "q1", language: "de", text: "", target: null, access: null, suggestions: [],
  segments: [{ text: "Offen bei ", inserted: false }, { text: "Anna Bucher", inserted: true }],
  data_sources: [{ area: "protocols", id: "p1", title: "Vorstandssitzung", date: "2026-11-01", path: "/protocols/p1" }],
  sources: [{ page: "benutzer/pendenzen", anchor: null, title: "Pendenzen", heading: "Pendenzen" }],
};

describe("AssistantPanel (Dock-Design 1.19)", () => {
  beforeEach(() => {
    // jsdom kennt scrollIntoView nicht (das Dock scrollt zur neusten Nachricht)
    Element.prototype.scrollIntoView = vi.fn();
    askMock.mockReset();
    statusMock.mockReset().mockResolvedValue({ available: true, quota: null });
    historyMock.mockReset().mockResolvedValue({ days: 30, conversations: [] });
  });

  it("zeigt Kopf mit dezenten Symbolknöpfen, Verlauf nur mit Verlauf der Organisation", () => {
    renderPanel();
    expect(screen.getByRole("heading", { name: "Assistent" })).toBeTruthy();
    expect(screen.getByRole("button", { name: "Schliessen" })).toBeTruthy();
    expect(screen.queryByRole("button", { name: "Verlauf" })).toBeNull();
  });

  it("zeigt Verlauf und «Neue Unterhaltung» im Kopf, wenn der Verlauf eingeschaltet ist", async () => {
    renderPanel({ historyDays: 30 });
    fireEvent.click(screen.getByRole("button", { name: "Verlauf" }));
    await waitFor(() => expect(screen.getByText("Noch keine gespeicherten Unterhaltungen.")).toBeTruthy());
    expect(screen.getByRole("button", { name: "Neue Unterhaltung" })).toBeTruthy();
  });

  it("Startzustand: Beispielfragen als Listenzeilen, kontextabhängiger Platzhalter, Datenschutz sichtbar", () => {
    renderPanel({ dataAvailable: true });
    expect(screen.getByRole("button", { name: "Welche Pendenzen sind überfällig?" }).className).toBe("assistant-example");
    expect(screen.getByRole("button", { name: "Wie lege ich eine Pendenz an?" })).toBeTruthy();
    const input = screen.getByRole("textbox", { name: "Deine Frage" });
    expect(input.getAttribute("placeholder")).toBe("Frag etwas zu euren Protokollen …");
    expect(screen.getByText(/Namen, Kontaktangaben und Beträge ersetzt hocX vor dem Senden durch Platzhalter\./)).toBeTruthy();
    expect(screen.queryByText("Deine Frage")).toBeNull();
  });

  it("ohne Fragen zu Daten: allgemeiner Platzhalter und Hinweis, nichts einzutippen", () => {
    renderPanel();
    expect(screen.getByRole("textbox", { name: "Deine Frage" }).getAttribute("placeholder")).toBe("Frage zur Bedienung von hocX …");
    expect(screen.getByText(/Bitte keine Namen oder Inhalte eurer Organisation eintippen\./)).toBeTruthy();
  });

  it("Enter sendet, Umschalt+Enter nicht; Senden-Knopf erst mit Text aktiv", async () => {
    askMock.mockResolvedValue(answer);
    renderPanel({ dataAvailable: true });
    const input = screen.getByRole("textbox", { name: "Deine Frage" });
    const send = screen.getByRole("button", { name: "Fragen" }) as HTMLButtonElement;
    expect(send.disabled).toBe(true);
    fireEvent.change(input, { target: { value: "Was ist offen?" } });
    expect(send.disabled).toBe(false);
    fireEvent.keyDown(input, { key: "Enter", shiftKey: true });
    expect(askMock).not.toHaveBeenCalled();
    await act(async () => { fireEvent.keyDown(input, { key: "Enter" }); });
    expect(askMock).toHaveBeenCalledTimes(1);
    expect(askMock.mock.calls[0][0]).toMatchObject({ question: "Was ist offen?", area: "protocols", follow_up: false });
    await waitFor(() => expect(screen.getByText("Anna Bucher").tagName).toBe("MARK"));
    // Quellen als Chips (Objekt und Hilfe-Seite), Erklärung der Markierung als Fusszeile
    expect(screen.getByRole("link", { name: /Vorstandssitzung/ }).className).toContain("assistant-chip");
    expect(screen.getByRole("link", { name: /Pendenzen/ }).getAttribute("target")).toBe("_blank");
    expect(screen.getByText(/Markierte Stellen hat hocX nach der Antwort eingesetzt/)).toBeTruthy();
    expect(screen.getByRole("button", { name: "Hilfreich" })).toBeTruthy();
  });

  it("während der Antwort wird Senden zu Abbrechen", async () => {
    let resolve: (value: unknown) => void = () => undefined;
    askMock.mockImplementation(() => new Promise((done) => { resolve = done; }));
    renderPanel();
    const input = screen.getByRole("textbox", { name: "Deine Frage" });
    fireEvent.change(input, { target: { value: "Wie geht das?" } });
    fireEvent.keyDown(input, { key: "Enter" });
    await waitFor(() => expect(screen.getAllByRole("button", { name: "Abbrechen" }).length).toBe(2));
    expect(screen.getByText("Sucht in der Hilfe …")).toBeTruthy();
    await act(async () => { resolve({ ...answer, kind: "answer", segments: [], text: "So geht es.", data_sources: [], sources: [] }); });
    await waitFor(() => expect(screen.getByText("So geht es.")).toBeTruthy());
  });

  it("Schliessen-Knopf ruft onClose", () => {
    const { onClose } = renderPanel();
    fireEvent.click(screen.getByRole("button", { name: "Schliessen" }));
    expect(onClose).toHaveBeenCalled();
  });
});
