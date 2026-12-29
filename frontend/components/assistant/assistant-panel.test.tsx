import { act, fireEvent, render, screen, waitFor } from "@testing-library/react";
import { beforeEach, describe, expect, it, vi } from "vitest";

const { askMock, statusMock, historyMock, feedbackMock, weekMock } = vi.hoisted(() => ({
  weekMock: vi.fn(async () => ({ available: false, week: null })),
  askMock: vi.fn(),
  statusMock: vi.fn(),
  historyMock: vi.fn(),
  feedbackMock: vi.fn(async () => undefined),
}));

vi.mock("@/lib/api/client", () => ({
  ApiError: class ApiError extends Error {},
  browserApiBaseUrl: "https://api.test",
  browserApiFetch: vi.fn(),
  LONG_RUNNING_TIMEOUT_MS: 1,
}));
vi.mock("@/contexts/confirm-context", () => ({ useConfirm: () => vi.fn(async () => true) }));
vi.mock("next/link", () => ({
  default: ({ children, href, className, onClick }: { children: React.ReactNode; href: string; className?: string; onClick?: () => void }) => (
    <a href={href} className={className} onClick={(event) => { event.preventDefault(); onClick?.(); }}>{children}</a>
  ),
}));
vi.mock("@/lib/assistant/status", () => ({ loadAssistantStatus: statusMock }));
vi.mock("@/lib/assistant/stream", () => ({ askAssistantStream: askMock }));
vi.mock("@/lib/assistant/api", () => ({
  deleteAssistantConversation: vi.fn(),
  deleteAssistantHistory: vi.fn(),
  docsUrlForPath: (page: string) => `https://docs.example/${page}`,
  loadAssistantConversation: vi.fn(),
  loadAssistantHistory: historyMock,
  loadAssistantMyWeek: weekMock,
  safeAppPath: (path: string) => path,
  sendAssistantFeedback: feedbackMock,
  ASSISTANT_FEEDBACK_REASONS: ["wrong", "incomplete", "nothing_found", "slow"],
  ASSISTANT_TOPICS: ["todos", "protocols", "events", "files", "lists", "stats", "people", "finance", "access", "photos", "submissions", "projects", "finance_items", "settings"],
  ASSISTANT_TOPIC_REASONS: ["not_yet", "org_off", "no_permission", "admin_only", "data_off"],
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

  it("1.20: «Meine Woche» beim Öffnen ohne Frage", async () => {
    weekMock.mockResolvedValueOnce({ available: true, week: {
      from: "2026-12-28", to: "2027-01-04", empty: false, counts: {},
      todos: [{ title: "Jahresbericht", due: "2026-12-30", overdue: false, path: "/todos?todo=t9" }],
      submissions: [], invites: [], events: [],
    } });
    renderPanel({ dataAvailable: true });
    await waitFor(() => expect(screen.getByText("Meine Woche")).toBeTruthy());
    expect(screen.getByRole("link", { name: "Jahresbericht" }).getAttribute("href")).toBe("/todos?todo=t9");
    expect(askMock).not.toHaveBeenCalled();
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
    // 1.19 (QW9): Beispielfragen der Seite (hier Protokolle) vor den allgemeinen, dazu «Was kannst du?»
    expect(screen.getByRole("button", { name: "Fasse die letzte Sitzung zusammen." }).className).toBe("assistant-example");
    expect(screen.getByRole("button", { name: "Was kannst du?" })).toBeTruthy();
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

  it("1.20: Listenkarte von hocX, Folgefragen und Rückfrage als Knöpfe", async () => {
    askMock.mockResolvedValueOnce({
      ...answer, follow_ups: ["overdue"],
      list_card: { tool: "todos_list", rows: [{ title: "Hütte reservieren", date: "2026-12-01", path: "/todos?todo=t1" },
        { title: "Car buchen", date: null, path: "/todos?todo=t2" }], total: 40, path: "/todos" },
    });
    renderPanel({ dataAvailable: true });
    const input = screen.getAllByRole("textbox", { name: "Deine Frage" }).at(-1)!;
    fireEvent.change(input, { target: { value: "Welche Pendenzen sind offen?" } });
    await act(async () => { fireEvent.keyDown(input, { key: "Enter" }); });
    await waitFor(() => expect(screen.getByRole("link", { name: "Hütte reservieren" }).getAttribute("href")).toBe("/todos?todo=t1"));
    expect(screen.getByRole("link", { name: "Alle in hocX anzeigen" }).getAttribute("href")).toBe("/todos");
    expect(screen.getByText("2 von 40 angezeigt")).toBeTruthy();
    askMock.mockResolvedValueOnce({ ...answer, kind: "clarify", segments: [], data_sources: [], sources: [], clarify: ["todos", "help"] });
    await act(async () => { fireEvent.click(screen.getByRole("button", { name: "Welche sind überfällig?" })); });
    expect(askMock.mock.calls[1][0]).toMatchObject({ question: "Welche sind überfällig?", group: null });
    await waitFor(() => expect(screen.getByRole("button", { name: "Pendenzen" })).toBeTruthy());
    askMock.mockResolvedValueOnce(answer);
    await act(async () => { fireEvent.click(screen.getByRole("button", { name: "Pendenzen" })); });
    expect(askMock.mock.calls[2][0]).toMatchObject({ question: "Welche sind überfällig?", group: "todos" });
  });

  it("«nichts gefunden» erklärt, wo gesucht wurde, und nennt Nicht-Durchsuchtes mit Grund", async () => {
    askMock.mockResolvedValue({
      ...answer, kind: "data_no_source", segments: [], data_sources: [], sources: [], text: "",
      explain: { searched: ["events"], unavailable: [{ topic: "photos", reason: "not_yet" }] },
    });
    renderPanel({ dataAvailable: true });
    const input = screen.getAllByRole("textbox", { name: "Deine Frage" }).at(-1)!;
    fireEvent.change(input, { target: { value: "Wann ist das Skilager?" } });
    await act(async () => { fireEvent.keyDown(input, { key: "Enter" }); });
    await waitFor(() => expect(screen.getAllByText("Gesucht in").length).toBeGreaterThan(0));
    expect(screen.getAllByRole("link", { name: "Termine" }).at(-1)!.getAttribute("href")).toBe("/events");
    expect(screen.getAllByText("Fotos: kann ich noch nicht").length).toBeGreaterThan(0);
  });

  it("Daumen runter bietet feste Gründe an (kein Freitext), ein Klick sendet den Code", async () => {
    askMock.mockResolvedValue(answer);
    feedbackMock.mockClear();
    renderPanel({ dataAvailable: true });
    // Frühere Tests lassen ihr Dock stehen (kein automatisches cleanup): immer das zuletzt gerenderte nehmen
    const input = screen.getAllByRole("textbox", { name: "Deine Frage" }).at(-1)!;
    fireEvent.change(input, { target: { value: "Was ist offen?" } });
    await act(async () => { fireEvent.keyDown(input, { key: "Enter" }); });
    await waitFor(() => expect(screen.getAllByRole("button", { name: "Nicht hilfreich" }).length).toBeGreaterThan(0));
    await act(async () => { fireEvent.click(screen.getAllByRole("button", { name: "Nicht hilfreich" }).at(-1)!); });
    expect(feedbackMock).toHaveBeenLastCalledWith("q1", -1, undefined);
    expect(screen.getAllByText("Was hat nicht gepasst?").length).toBeGreaterThan(0);
    expect(screen.queryByRole("textbox", { name: /Grund/ })).toBeNull();
    await act(async () => { fireEvent.click(screen.getAllByRole("button", { name: "Unvollständig" }).at(-1)!); });
    expect(feedbackMock).toHaveBeenLastCalledWith("q1", -1, "incomplete");
    expect(screen.getAllByText("Danke für die Rückmeldung.").length).toBeGreaterThan(0);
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

  it("1.19: Quelle öffnet die Fundstelle - Protokoll mit Markierung, Datei als PDF im neuen Tab", async () => {
    const PROTOCOL = "11111111-2222-3333-4444-555555555555";
    const DOC = "66666666-7777-8888-9999-000000000000";
    const pdf = `/api/documents/${DOC}/versions/${DOC}/files/pdf`;
    askMock.mockResolvedValue({
      ...answer,
      data_sources: [
        { area: "protocols", id: "q1", title: "Vorstandssitzung", date: "2026-11-01", path: `/protocols/${PROTOCOL}`,
          anchor: { block: PROTOCOL, element: PROTOCOL, quote: "Das Sommerlager findet in Hasliberg statt" } },
        { area: "files", id: "q2", title: "Packliste.docx", date: null, path: `/files?open=${DOC}`, pdf,
          anchor: { page: 2, quote: "Schlafsack mitnehmen" } },
      ],
    });
    const { onClose } = renderPanel({ dataAvailable: true });
    const input = screen.getByRole("textbox", { name: "Deine Frage" });
    fireEvent.change(input, { target: { value: "Wo ist das Lager?" } });
    await act(async () => { fireEvent.keyDown(input, { key: "Enter" }); });
    const file = (await screen.findAllByRole("link", { name: /Packliste/ })).at(-1)!;
    expect(file.getAttribute("href")).toBe(`https://api.test${pdf}#page=2&search=Schlafsack%20mitnehmen&phrase=true&:~:text=Schlafsack%20mitnehmen`);
    expect(file.getAttribute("target")).toBe("_blank");
    expect(file.getAttribute("rel")).toContain("noreferrer");
    // Der Ausschnitt steht nie in der Adresse, nur im sessionStorage
    const protocol = screen.getAllByRole("link", { name: /Vorstandssitzung/ }).find((link) => link.getAttribute("href") === `/protocols/${PROTOCOL}`)!;
    expect(protocol).toBeTruthy();
    fireEvent.click(protocol);
    expect(JSON.parse(window.sessionStorage.getItem("hocx-source-mark") ?? "{}")).toMatchObject({
      path: `/protocols/${PROTOCOL}`, block: PROTOCOL, quote: "Das Sommerlager findet in Hasliberg statt",
    });
    expect(onClose).toHaveBeenCalled();
  });

  it("Schliessen-Knopf ruft onClose", () => {
    const { onClose } = renderPanel();
    fireEvent.click(screen.getByRole("button", { name: "Schliessen" }));
    expect(onClose).toHaveBeenCalled();
  });
});
