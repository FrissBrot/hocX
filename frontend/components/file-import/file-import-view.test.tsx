import { fireEvent, render, screen, waitFor, within } from "@testing-library/react";
import { beforeEach, describe, expect, it, vi } from "vitest";

const browserApiFetchMock = vi.fn();
const confirmMock = vi.fn();

vi.mock("@/lib/api/client", () => ({
  LONG_RUNNING_TIMEOUT_MS: 1000,
  browserApiBaseUrl: "",
  browserApiFetch: (...args: unknown[]) => browserApiFetchMock(...args),
  browserApiUpload: vi.fn(),
}));
// Stabile Referenz wie im echten ToastProvider: eine neue Funktion je Rendern liesse den
// Mount-Effekt (Neuladen der Aufträge) nach jedem Rendern erneut laufen
const showToastMock = vi.fn();
vi.mock("@/contexts/toast-context", () => ({ useToast: () => showToastMock }));
vi.mock("@/contexts/confirm-context", () => ({ useConfirm: () => confirmMock }));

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
  // Wie der Server: nach dem Anlegen steht der neue Auftrag auch in der Liste, nach «Andere Quelle»
  // als abgebrochen. Sonst entfernt ihn ein Neuladen, das erst nach dem Anlegen antwortet, wieder
  // (je nach Zeitpunkt zufällig rot, zuerst in der CI).
  let list = jobs;
  browserApiFetchMock.mockImplementation((url: string, init?: { method?: string }) => {
    if (url === "/api/cloud-import/jobs" && init?.method === "POST") {
      if (created) list = [created, ...list];
      return Promise.resolve(created);
    }
    if (url === "/api/cloud-import/jobs") return Promise.resolve(list);
    if (url.endsWith("/cancel")) {
      list = list.map((job) => (url.includes(`/${job.id}/`) ? { ...job, status: "cancelled" } : job));
      return Promise.resolve(null);
    }
    return Promise.resolve({ items: [], total: 0 });
  });
}

describe("FileImportView", () => {
  beforeEach(() => {
    browserApiFetchMock.mockReset();
    confirmMock.mockReset();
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
    // ohne Auswahl: keine Rückfrage
    expect(confirmMock).not.toHaveBeenCalled();
    // Der verworfene Entwurf erscheint weder als Bericht noch im Verlauf
    expect(screen.queryByRole("heading", { name: "Import abgebrochen" })).toBeNull();
    expect(screen.getByText("Noch keine Importe.")).toBeTruthy();
  });

  it("fragt bei «Andere Quelle» nach, wenn schon Ordner oder Dateien gewählt sind", async () => {
    // Auflisten gescheitert: zurück im Entwurf, die gespeicherte Auswahl steht noch am Auftrag
    const chosen: ImportJob = { ...base, selection_count: 2, error: "selection_unavailable" };
    mockApi([chosen]);
    render(<FileImportView initialJobs={[chosen]} providers={providers} />);
    const other = await screen.findByRole("button", { name: "Andere Quelle" });

    confirmMock.mockResolvedValueOnce(false);
    fireEvent.click(other);
    await waitFor(() => expect(confirmMock).toHaveBeenCalledTimes(1));
    expect(confirmMock.mock.calls[0][0]).toMatchObject({ message: "Andere Quelle wählen? Die 2 gewählten Einträge werden verworfen.", confirmLabel: "Andere Quelle" });
    // abgelehnt: nichts verworfen, der Schritt bleibt
    expect(browserApiFetchMock.mock.calls.some(([url]) => String(url).endsWith("/cancel"))).toBe(false);
    expect(screen.getByRole("heading", { name: "Mit Microsoft OneDrive / SharePoint verbinden" })).toBeTruthy();

    confirmMock.mockResolvedValueOnce(true);
    fireEvent.click(other);
    expect(await screen.findByRole("heading", { name: "Woher kommen die Dateien?" })).toBeTruthy();
    expect(browserApiFetchMock).toHaveBeenCalledWith("/api/cloud-import/jobs/j1/cancel", { method: "POST" });
  });

  it("nennt beim Auflisten den Ordner, der gerade gelesen wird", async () => {
    const connection = { provider: "microsoft", status: "active", account_label: "anna@verein.test", account_kind: null, tier: "basic", tiers: ["basic"] } as const;
    const listing: ImportJob = { ...base, status: "listing", connection, selection_count: 1, total_items: 12, total_bytes: 4096, listing: { folders: 3, queued_folders: 2, errors: 0, current_path: "Fotos/Sommerlager 2025" } };
    mockApi([listing]);
    const view = render(<FileImportView initialJobs={[listing]} providers={providers} />);
    expect(await screen.findByRole("heading", { name: "Dateien werden aufgelistet" })).toBeTruthy();
    const path = screen.getByText("Fotos/Sommerlager 2025");
    expect(path.closest("p")).toHaveTextContent("Liest gerade");
    // wechselt alle paar Sekunden: nicht als Live-Meldung vorlesen
    expect(path.closest("p")).toHaveAttribute("aria-live", "off");
    view.unmount();

    // ohne Angabe (älteres Backend, Google-Auswahl): Zeile fehlt
    const silent: ImportJob = { ...listing, listing: { folders: 0, queued_folders: 0, errors: 0, current_path: null } };
    mockApi([silent]);
    render(<FileImportView initialJobs={[silent]} providers={providers} />);
    expect(await screen.findByRole("heading", { name: "Dateien werden aufgelistet" })).toBeTruthy();
    expect(screen.queryByText("Liest gerade")).toBeNull();
  });

  it("öffnet einen früheren Import aus dem Verlauf als Bericht", async () => {
    const done: ImportJob = {
      ...base, id: "alt", source: "zip", status: "done", total_items: 4, started_at: "2026-11-20T09:00:00Z", finished_at: "2026-11-20T09:05:00Z", counts: { imported: 3, skipped: 1 },
      albums: [{ name: "Lager", reused: false, candidates: 0, images: 3 }, { name: "Hock", reused: true, candidates: 1, images: 1 }, { name: "Früher", reused: true, candidates: 1 }],
    };
    mockApi([done]);
    render(<FileImportView initialJobs={[done]} providers={providers} />);
    fireEvent.click(screen.getByRole("button", { name: /ZIP-Archiv · 4 Dateien/ }));
    expect(await screen.findByRole("heading", { name: "Import abgeschlossen" })).toBeTruthy();
    const steps = within(screen.getByRole("navigation", { name: "Schritte des Imports" }));
    expect(steps.getByText("Bericht").closest("li")).toHaveAttribute("aria-current", "step");
    expect(screen.getByRole("button", { name: /ZIP-Archiv · 4 Dateien/ })).toHaveAttribute("aria-current", "true");
    // Bilderzahl je Album; Importe vor 1.7 (ohne Zählung) ohne Zahl
    const albums = screen.getByRole("heading", { name: "Alben" }).parentElement!;
    const rows = within(albums).getAllByRole("listitem").map((row) => row.textContent);
    expect(rows).toEqual(["Album «Lager»: neu angelegt. · 3 Bilder", "Album «Hock»: bestehendes Album ergänzt. · 1 Bild", "Album «Früher»: bestehendes Album ergänzt."]);
    // Kein Import aktiv: ein neuer lässt sich beginnen
    fireEvent.click(screen.getByRole("button", { name: "Neuer Import" }));
    expect(await screen.findByRole("heading", { name: "Woher kommen die Dateien?" })).toBeTruthy();
  });
});
