import { act, fireEvent, render, screen, within } from "@testing-library/react";
import { beforeEach, describe, expect, it, vi } from "vitest";

const { apiFetch, askMock, statusMock, confirmMock } = vi.hoisted(() => ({
  apiFetch: vi.fn(), askMock: vi.fn(), statusMock: vi.fn(), confirmMock: vi.fn(async () => true),
}));

vi.mock("@/lib/api/client", () => ({
  ApiError: class ApiError extends Error {},
  browserApiFetch: (...args: unknown[]) => apiFetch(...args),
  LONG_RUNNING_TIMEOUT_MS: 1,
}));
vi.mock("@/contexts/confirm-context", () => ({ useConfirm: () => confirmMock }));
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
  format: "csv", header_row: 1,
  columns: [
    { index: 0, header: "Vorname", field: "first_name", source: "rule", ignored: false },
    { index: 1, header: "Nachname", field: "last_name", source: "rule", ignored: false },
    { index: 2, header: "Natel", field: "phone_mobile", source: "rule", ignored: true },
  ],
  column_map: { first_name: "Vorname", last_name: "Nachname", phone_mobile: "Natel" },
  fields: ["display_name", "first_name", "last_name", "phone_mobile"], contact_fields: ["phone_mobile"], may_contact: false,
  rows: [
    { row_number: 2, status: "new", display_name: "Dora Keller", email: null, person_id: null, person_name: null,
      changes: [{ field: "first_name", old: null, new: "Dora" }], skipped_managed: [], managed_source: null, candidates: [], can_create: true,
      error_code: null, duplicate_of: null, default_action: "create", actions: ["create", "skip"] },
    { row_number: 3, status: "unclear", display_name: "Anna Muster", email: "familie@example.org", person_id: null, person_name: null,
      changes: [], skipped_managed: [], managed_source: null, can_create: true, error_code: null, duplicate_of: null, default_action: "skip",
      candidates: [{ id: "p1", display_name: "Anna Muster", email: "familie@example.org", joined_at: null, managed_source: "MiData",
        changes: [{ field: "nickname", old: null, new: "Anni" }], skipped_managed: ["joined_at"], error_code: null }],
      actions: ["skip", "create", "match:p1"] },
  ],
  counts: { new: 1, update: 0, unchanged: 0, unclear: 1, similar: 0, file_duplicate: 0, error: 0 }, total: 2, ai: null,
};

function attach(name: string) {
  const input = document.querySelector<HTMLInputElement>('[data-testid="assistant-import-file"]')!;
  fireEvent.change(input, { target: { files: [new File(["x"], name, { type: "text/csv" })] } });
}

describe("Mitglieder über den Assistenten (1.20 I8)", () => {
  beforeEach(() => {
    Element.prototype.scrollIntoView = vi.fn();
    apiFetch.mockReset();
    askMock.mockReset();
    confirmMock.mockClear();
    statusMock.mockReset().mockResolvedValue({ available: true, quota: null });
  });

  it("Ziel «Mitglieder» nur mit Recht und nur für Tabellen", async () => {
    render(<AssistantPanel onClose={vi.fn()} pageLabel="Mitglieder" area="participants" maxChars={500} importAvailable importTargets={["events"]} onNavigate={vi.fn()} />);
    await act(async () => attach("mitglieder.csv"));
    expect(screen.queryByRole("button", { name: "Mitglieder" })).toBeNull();
  });

  it("Tabelle → lokaler Vorschlag → Vorschau mit Wahl bei «unklar» → Übernehmen über den normalen Aufruf", async () => {
    apiFetch.mockImplementation(async (url: string, init?: { body?: FormData }) => {
      if (url === "/api/assistant/import/members/analyze") return analysis;
      if (url === "/api/member-imports") {
        expect(JSON.parse(String(init?.body?.get("decisions")))).toEqual({ "3": "match:p1" });
        return { batch_id: "b1", created_count: 1, created: [{ id: "n1", display_name: "Dora Keller" }], updated_count: 1, unchanged_count: 0,
          skipped_count: 0, errors: [], managed_fields_skipped: [] };
      }
      throw new Error(url);
    });
    render(<AssistantPanel onClose={vi.fn()} pageLabel="Mitglieder" area="participants" maxChars={500} importAvailable importTargets={["events", "members"]} onNavigate={vi.fn()} />);
    await act(async () => attach("mitglieder.csv"));
    fireEvent.click(screen.getByRole("button", { name: "Mitglieder" }));
    expect(screen.getByText(/ohne KI und ohne dein Kontingent. Angelegt oder geändert/)).toBeTruthy();
    await act(async () => {
      fireEvent.click(screen.getByRole("button", { name: "Vorschlag erstellen" }));
    });
    expect(apiFetch.mock.calls[0][0]).toBe("/api/assistant/import/members/analyze");
    expect(askMock).not.toHaveBeenCalled();
    const card = await screen.findByRole("region", { name: "Importvorschlag: Mitglieder" });
    expect(within(card).getByText(/1 Kontaktspalte ohne Recht/)).toBeTruthy();
    fireEvent.click(within(card).getByRole("button", { name: "Vorschau öffnen" }));
    expect(screen.getByText(/hocX rät nicht/)).toBeTruthy();
    fireEvent.change(screen.getByLabelText("Was soll geschehen?"), { target: { value: "match:p1" } });
    expect(screen.getByText(/Verwaltet über MiData/)).toBeTruthy();
    await act(async () => {
      fireEvent.click(screen.getByRole("button", { name: "2 Personen übernehmen" }));
    });
    expect(confirmMock).toHaveBeenCalled();
    expect(apiFetch.mock.calls.at(-1)?.[0]).toBe("/api/member-imports");
    expect(await screen.findByText("1 angelegt, 1 aktualisiert")).toBeTruthy();
    expect(screen.getByRole("button", { name: "Rückgängig" })).toBeTruthy();
  });

  it("Foto mit Ziel Mitglieder ist nicht wählbar", async () => {
    render(<AssistantPanel onClose={vi.fn()} pageLabel="Mitglieder" area="participants" maxChars={500} importAvailable importTargets={["events", "members"]} onNavigate={vi.fn()} />);
    await act(async () => attach("liste.jpg"));
    expect(screen.queryByRole("button", { name: "Mitglieder" })).toBeNull();
    expect(screen.getByText("Mitglieder")).toBeTruthy();
  });
});
