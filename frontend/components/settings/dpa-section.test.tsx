import { fireEvent, render, screen, waitFor, within } from "@testing-library/react";
import { beforeEach, describe, expect, it, vi } from "vitest";

const browserApiFetchMock = vi.fn();
const toastMock = vi.fn();
const confirmMock = vi.fn();

vi.mock("@/lib/api/client", () => ({ browserApiFetch: (...args: unknown[]) => browserApiFetchMock(...args) }));
vi.mock("@/contexts/toast-context", () => ({ useToast: () => toastMock }));
vi.mock("@/contexts/confirm-context", () => ({ useConfirm: () => confirmMock }));

import { DpaSection, type DpaState } from "./dpa-section";

const current = {
  id: "v2", version: "2.0", valid_from: "2027-01-01", title: "Auftragsbearbeitungsvertrag", body_markdown: "# AVV\n\n1. Gegenstand",
  content_sha256: "a".repeat(64), published_at: "2026-12-01T10:00:00Z",
};
const accepted = {
  version_id: "v1", version: "1.0", title: "Auftragsbearbeitungsvertrag", accepted_at: "2026-06-01T08:00:00Z", accepted_by_name: "Anna Admin",
  accepted_role: "admin", content_sha256: "b".repeat(64),
};
const state = (overrides: Partial<DpaState> = {}): DpaState => ({ available: true, current, accepted_current: false, pending: true, history: [], ...overrides });

describe("DpaSection (Auftragsbearbeitungsvertrag im Vereinsprofil)", () => {
  beforeEach(() => {
    browserApiFetchMock.mockReset();
    toastMock.mockReset();
    confirmMock.mockReset();
  });

  it("bietet nichts an, solange der Betreiber keine Version veröffentlicht hat", () => {
    render(<DpaSection initialState={{ available: false, current: null, accepted_current: false, pending: false, history: [] }} />);

    expect(screen.getByText(/noch keinen Vertrag veröffentlicht/)).toBeTruthy();
    expect(screen.queryByRole("button", { name: "Vertrag annehmen" })).toBeNull();
    expect(screen.queryByRole("button", { name: "Vertrag ansehen" })).toBeNull();
  });

  it("zeigt eine neue Version als Hinweis ohne Sperre und behält den Verlauf", () => {
    render(<DpaSection initialState={state({ history: [accepted] })} />);

    expect(screen.getByText(/neue Version \(2\.0\).*Alle Funktionen bleiben nutzbar/)).toBeTruthy();
    expect(screen.getByText("Noch nicht angenommen")).toBeTruthy();
    const row = screen.getByText("Anna Admin").closest("tr")!;
    expect(within(row).getByText("1.0")).toBeTruthy();
    expect(within(row).getByRole("link", { name: "Version 1.0 herunterladen" })).toHaveAttribute("href", "/api/dpa/v1/document");
  });

  it("öffnet den Vertragstext per Tastatur erreichbar und lädt ihn als Datei", () => {
    render(<DpaSection initialState={state()} />);

    const view = screen.getByRole("button", { name: "Vertrag ansehen" });
    view.focus();
    expect(document.activeElement).toBe(view);
    fireEvent.click(view);

    const dialog = screen.getByRole("dialog", { name: "Auftragsbearbeitungsvertrag, Version 2.0" });
    const text = within(dialog).getByRole("document");
    expect(text.textContent).toContain("1. Gegenstand");
    expect(text).toHaveAttribute("tabindex", "0");
    expect(within(dialog).getByRole("link", { name: "Herunterladen" })).toHaveAttribute("href", "/api/dpa/v2/document");
  });

  it("nimmt erst nach der Rückfrage an und schickt die gesehene Version", async () => {
    confirmMock.mockResolvedValueOnce(false).mockResolvedValueOnce(true);
    browserApiFetchMock.mockResolvedValue(state({ accepted_current: true, pending: false, history: [{ ...accepted, version_id: "v2", version: "2.0" }] }));
    render(<DpaSection initialState={state()} />);

    fireEvent.click(screen.getByRole("button", { name: "Vertrag annehmen" }));
    await waitFor(() => expect(confirmMock).toHaveBeenCalledTimes(1));
    expect(browserApiFetchMock).not.toHaveBeenCalled();

    fireEvent.click(screen.getByRole("button", { name: "Vertrag annehmen" }));
    await waitFor(() => expect(browserApiFetchMock).toHaveBeenCalledWith("/api/dpa/accept", { method: "POST", body: JSON.stringify({ version_id: "v2" }) }));
    expect(await screen.findByText("Angenommen")).toBeTruthy();
    expect(screen.queryByRole("button", { name: "Vertrag annehmen" })).toBeNull();
  });

  it("meldet einen Fehler des Servers und bleibt beim offenen Stand", async () => {
    confirmMock.mockResolvedValue(true);
    browserApiFetchMock.mockRejectedValue(new Error("Diese Version ist nicht (mehr) die aktuelle."));
    render(<DpaSection initialState={state()} />);

    fireEvent.click(screen.getByRole("button", { name: "Vertrag annehmen" }));

    await waitFor(() => expect(toastMock).toHaveBeenCalledWith("Diese Version ist nicht (mehr) die aktuelle.", "error"));
    expect(screen.getByRole("button", { name: "Vertrag annehmen" })).not.toBeDisabled();
  });

  it("zeigt ein gelöschtes Konto im Verlauf ohne Namen", () => {
    render(<DpaSection initialState={state({ accepted_current: true, pending: false, history: [{ ...accepted, version_id: "v2", version: "2.0", accepted_by_name: null }] })} />);

    expect(screen.getByText("Konto gelöscht")).toBeTruthy();
  });

  it("zeigt Stand, Version und wer angenommen hat (Standardrolle übersetzt)", () => {
    render(<DpaSection initialState={state({ accepted_current: true, pending: false, history: [{ ...accepted, version_id: "v2", version: "2.0" }] })} />);

    expect(screen.getByText("Anna Admin (Admin)")).toBeTruthy();
    expect(screen.getByText("2.0 · gültig ab 01.01.2027")).toBeTruthy();
    expect(screen.queryByRole("button", { name: "Was ist neu?" })).toBeNull();
  });

  it("öffnet bei einer neuen Version über «Was ist neu?» den Vertrag mit Hinweis auf die bisherige Fassung", () => {
    render(<DpaSection initialState={state({ history: [accepted] })} />);

    fireEvent.click(screen.getByRole("button", { name: "Was ist neu?" }));
    const dialog = screen.getByRole("dialog", { name: "Auftragsbearbeitungsvertrag, Version 2.0" });
    expect(within(dialog).getByText("Neu in Version 2.0")).toBeTruthy();
    expect(within(dialog).getByText(/bisher Version 1\.0 angenommen/)).toBeTruthy();
  });
});
