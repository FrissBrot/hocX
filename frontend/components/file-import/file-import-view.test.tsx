import { fireEvent, render, screen, waitFor, within } from "@testing-library/react";
import { beforeEach, describe, expect, it, vi } from "vitest";

const browserApiFetchMock = vi.fn();

vi.mock("@/lib/api/client", () => ({
  LONG_RUNNING_TIMEOUT_MS: 1000,
  browserApiBaseUrl: "",
  browserApiFetch: (...args: unknown[]) => browserApiFetchMock(...args),
  browserApiUpload: vi.fn(),
}));
vi.mock("@/contexts/toast-context", () => ({ useToast: () => vi.fn() }));
vi.mock("@/contexts/confirm-context", () => ({ useConfirm: () => vi.fn() }));

import type { CloudProvider, ImportJob } from "@/lib/files/file-import";

import { FileImportView } from "./file-import-view";

const providers = [
  { key: "microsoft", tiers: ["basic", "extended"], default_tier: "basic", info: {} },
  { key: "webdav", tiers: [], default_tier: "", info: {} },
] as unknown as CloudProvider[];

const base: ImportJob = {
  id: "j1", source: "microsoft", status: "draft", type_filter: "all", include_gps: true, folder_tags: false, albums_enabled: false, takeout: false,
  rules: [], total_items: 0, total_bytes: 0, archives: 0, error: null, is_owner: true, requested_by_name: "Anna",
  created_at: "2026-11-22T10:00:00Z", started_at: null, finished_at: null, last_progress_at: null, counts: {}, codes: {}, processed_bytes: 0, albums: [],
};

function mockApi(jobs: ImportJob[], created?: ImportJob) {
  browserApiFetchMock.mockImplementation((url: string, init?: { method?: string }) => {
    if (url === "/api/cloud-import/jobs" && init?.method === "POST") return Promise.resolve(created);
    if (url === "/api/cloud-import/jobs") return Promise.resolve(jobs);
    if (url.endsWith("/cancel")) return Promise.resolve(null);
    return Promise.resolve({ items: [], total: 0 });
  });
}

describe("FileImportView", () => {
  beforeEach(() => {
    browserApiFetchMock.mockReset();
    window.history.replaceState(null, "", "/files/import");
  });

  it("führt bei der Quellenwahl durch Schritt-Leiste, Kacheln und Seitenleiste", async () => {
    mockApi([]);
    render(<FileImportView initialJobs={[]} providers={providers} />);
    const steps = within(screen.getByRole("navigation", { name: "Schritte des Imports" }));
    expect(steps.getByText("Quelle").closest("li")).toHaveAttribute("aria-current", "step");
    // Cloud-Quelle vorgewählt: Unterschritte sichtbar, der Knopf nennt den nächsten Schritt
    expect(screen.getByRole("radio", { name: /Microsoft OneDrive/ })).toHaveAttribute("aria-checked", "true");
    expect(steps.getByText("Dienst wählen").closest("li")).toHaveAttribute("aria-current", "step");
    expect(screen.getByRole("button", { name: "Weiter mit OneDrive / SharePoint" })).toBeEnabled();
    const aside = within(screen.getByRole("complementary", { name: "Dein Import" }));
    expect(aside.getByText("noch nicht verbunden")).toBeTruthy();
    expect(aside.getByRole("heading", { name: "Bisherige Importe" })).toBeTruthy();

    // Gerät statt Cloud: keine Unterschritte, keine Konto-Zusage, anderer nächster Schritt
    fireEvent.click(screen.getByRole("radio", { name: /ZIP-Archiv/ }));
    expect(screen.getByRole("radio", { name: /Microsoft OneDrive/ })).toHaveAttribute("aria-checked", "false");
    expect(steps.queryByText("Dienst wählen")).toBeNull();
    expect(screen.getByRole("button", { name: "ZIP-Archive hochladen" })).toBeEnabled();
    expect(aside.getByText("von diesem Gerät")).toBeTruthy();
    expect(aside.queryByRole("heading", { name: "Was hocX mit deinem Konto macht" })).toBeNull();
    await waitFor(() => expect(browserApiFetchMock).toHaveBeenCalledWith("/api/cloud-import/jobs"));
  });

  it("zeigt nach dem Anlegen einer Cloud-Quelle das Verbinden und kehrt mit «Andere Quelle» ohne Rückfrage zurück", async () => {
    mockApi([], base);
    render(<FileImportView initialJobs={[]} providers={providers} />);
    fireEvent.click(screen.getByRole("button", { name: "Weiter mit OneDrive / SharePoint" }));
    expect(await screen.findByRole("heading", { name: "Mit Microsoft OneDrive / SharePoint verbinden" })).toBeTruthy();
    const steps = within(screen.getByRole("navigation", { name: "Schritte des Imports" }));
    expect(steps.getByText("Verbinden").closest("li")).toHaveAttribute("aria-current", "step");
    // Verlauf nur bei Quellenwahl und Bericht
    expect(screen.queryByRole("heading", { name: "Bisherige Importe" })).toBeNull();

    fireEvent.click(screen.getByRole("button", { name: "Andere Quelle" }));
    expect(await screen.findByRole("heading", { name: "Woher kommen die Dateien?" })).toBeTruthy();
    expect(browserApiFetchMock).toHaveBeenCalledWith("/api/cloud-import/jobs/j1/cancel", { method: "POST" });
    // Der verworfene Entwurf erscheint weder als Bericht noch im Verlauf
    expect(screen.queryByRole("heading", { name: "Import abgebrochen" })).toBeNull();
    expect(screen.getByText("Noch keine Importe.")).toBeTruthy();
  });

  it("öffnet einen früheren Import aus dem Verlauf als Bericht", async () => {
    const done: ImportJob = { ...base, id: "alt", source: "zip", status: "done", total_items: 4, started_at: "2026-11-20T09:00:00Z", finished_at: "2026-11-20T09:05:00Z", counts: { imported: 3, skipped: 1 } };
    mockApi([done]);
    render(<FileImportView initialJobs={[done]} providers={providers} />);
    fireEvent.click(screen.getByRole("button", { name: /ZIP-Archiv · 4 Dateien/ }));
    expect(await screen.findByRole("heading", { name: "Import abgeschlossen" })).toBeTruthy();
    const steps = within(screen.getByRole("navigation", { name: "Schritte des Imports" }));
    expect(steps.getByText("Bericht").closest("li")).toHaveAttribute("aria-current", "step");
    expect(screen.getByRole("button", { name: /ZIP-Archiv · 4 Dateien/ })).toHaveAttribute("aria-current", "true");
    // Kein Import aktiv: ein neuer lässt sich beginnen
    fireEvent.click(screen.getByRole("button", { name: "Neuer Import" }));
    expect(await screen.findByRole("heading", { name: "Woher kommen die Dateien?" })).toBeTruthy();
  });
});
