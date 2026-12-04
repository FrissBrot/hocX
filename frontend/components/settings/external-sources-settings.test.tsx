import { fireEvent, render, screen, waitFor, within } from "@testing-library/react";
import { beforeEach, describe, expect, it, vi } from "vitest";

const { apiFetch, toast } = vi.hoisted(() => ({ apiFetch: vi.fn(), toast: vi.fn() }));
vi.mock("@/lib/api/client", () => {
  class ApiError extends Error {
    constructor(message: string, public readonly kind: string, public readonly status?: number, public readonly detail?: unknown) {
      super(message);
    }
  }
  return { browserApiFetch: apiFetch, ApiError };
});
vi.mock("@/contexts/toast-context", () => ({ useToast: () => toast }));
vi.mock("next/navigation", () => ({ useRouter: () => ({ refresh: () => undefined }), useSearchParams: () => new URLSearchParams() }));

import { ApiError } from "@/lib/api/client";

import { ExternalSourcesSettings, type ExternalConnection, type ExternalProvider } from "./external-sources-settings";

const provider: ExternalProvider = {
  key: "ecamp3", enabled: true, host: "app.ecamp3.ch", stored_available: true,
  default_interval_minutes: 180, min_interval_minutes: 60, max_interval_minutes: 1440,
};

function connection(overrides: Partial<ExternalConnection> = {}): ExternalConnection {
  return {
    id: "c1", provider: "ecamp3", display_name: "SoLa 2026", status: "active", auth_mode: "once", instance_host: "app.ecamp3.ch",
    account_label: "leitung@example.org", has_stored_password: false, consent_at: null, sync_interval_minutes: 180, next_sync_at: null,
    last_attempt_at: null, last_success_at: null, last_error_code: null, paused_at: null, created_at: "2026-07-01T10:00:00Z",
    created_by_name: "Anna", is_own: true, photo_count: 12,
    sources: [{
      id: "s1", external_id: "a1b2c3d4e5f6", title: "SoLa 2026", url: "https://app.ecamp3.ch/camps/a1b2c3d4e5f6/SoLa26/dashboard", enabled: true,
      marker_count: 6, last_success_at: null, last_error_code: null, first_starts_at: "2026-07-12T08:00", last_ends_at: "2026-07-25T12:00",
    }],
    ...overrides,
  };
}

// Testpasswort zur Laufzeit (SECURITY-RULES 5.1)
const secret = `pw-${Math.random().toString(36).slice(2)}`;
const CAMPS = [{ external_id: "a1b2c3d4e5f6", title: "SoLa 2026", url: "https://app.ecamp3.ch/camps/a1b2c3d4e5f6/SoLa26/dashboard" }];

function renderPage(connections: ExternalConnection[] = [], providers: ExternalProvider[] = [provider]) {
  return render(<ExternalSourcesSettings initialConnections={connections} providers={providers} />);
}

function wizard(name: string | RegExp = "eCamp verbinden") {
  return within(screen.getByRole("dialog", { name }));
}

function dialog(name: string | RegExp) {
  return within(screen.getByRole("dialog", { name }));
}

/** Öffnet «Quelle verbinden», wählt eCamp und den Weg mit Anmeldung und lädt die Lager. */
async function toCampStep() {
  fireEvent.click(screen.getByRole("button", { name: "Quelle verbinden" }));
  fireEvent.click(wizard("Quelle verbinden").getByRole("button", { name: "Weiter" }));
  fireEvent.change(wizard().getByLabelText("E-Mail bei eCamp"), { target: { value: "leitung@example.org" } });
  fireEvent.change(wizard().getByLabelText(/^eCamp-Passwort/), { target: { value: secret } });
  apiFetch.mockResolvedValueOnce(CAMPS);
  fireEvent.click(wizard().getByRole("button", { name: "Meine Lager anzeigen" }));
  await waitFor(() => expect(wizard().getByRole("radio", { name: /SoLa 2026/ })).toBeChecked());
}

/** Öffnet die Seitenleiste einer Verbindung über den Namen in der Tabelle. */
function openDrawer(name = "SoLa 2026") {
  fireEvent.click(screen.getByRole("button", { name: `Details von ${name}` }));
  return dialog(name);
}

describe("ExternalSourcesSettings", () => {
  beforeEach(() => {
    apiFetch.mockReset();
    toast.mockReset();
  });

  it("zeigt Kopf, leeren Zustand mit eCamp als einzigem Anbieter ohne Platzhalter", () => {
    renderPage();
    expect(screen.getByRole("heading", { level: 1, name: "Externe Quellen" })).toBeInTheDocument();
    expect(screen.getByText("Dienste, aus denen hocX regelmässig Aktivitäten und Termine holt.")).toBeInTheDocument();
    expect(screen.getByRole("heading", { name: "Noch keine Quelle verbunden" })).toBeInTheDocument();
    expect(screen.getByRole("button", { name: "eCamp verbinden" })).toBeEnabled();
    expect(screen.getByText("eCamp-Anmeldung oder Programmdatei")).toBeInTheDocument();
    expect(document.body.textContent).not.toMatch(/Bald verfügbar|MiData|hitobito|iCal|Google/);
  });

  it("verbindet in fünf Schritten «nur einmalig» ohne Zustimmung und schickt das Passwort nur im Body", async () => {
    renderPage();
    fireEvent.click(screen.getByRole("button", { name: "Quelle verbinden" }));
    const first = wizard("Quelle verbinden");
    expect(first.getByRole("radio", { name: /eCamp/ })).toBeChecked();
    expect(first.getByText("Zusammenfassung")).toBeInTheDocument();
    fireEvent.click(first.getByRole("button", { name: "Weiter" }));
    fireEvent.change(wizard().getByLabelText("E-Mail bei eCamp"), { target: { value: "leitung@example.org" } });
    fireEvent.change(wizard().getByLabelText(/^eCamp-Passwort/), { target: { value: secret } });
    apiFetch.mockResolvedValueOnce(CAMPS);
    fireEvent.click(wizard().getByRole("button", { name: "Meine Lager anzeigen" }));
    await waitFor(() => expect(wizard().getByRole("radio", { name: /SoLa 2026/ })).toBeChecked());
    expect(apiFetch.mock.calls[0][0]).toBe("/api/integrations/ecamp3/camps");
    expect(wizard().getByText("eCamp-Anmeldung")).toBeInTheDocument();
    fireEvent.click(wizard().getByRole("button", { name: "Weiter" }));
    expect(wizard().getByLabelText("Name in hocX")).toHaveValue("SoLa 2026");
    expect(wizard().getByRole("radio", { name: /Nur einmalig verwenden/ })).toBeChecked();
    apiFetch.mockResolvedValueOnce({ connection: connection(), created: 6, updated: 0, deleted: 0, unchanged: 0 });
    apiFetch.mockResolvedValueOnce({ items: [{ id: "m1", title: "Lagereröffnung", starts_at: "2026-07-12T10:00" }], total: 1 });
    fireEvent.click(wizard().getByRole("button", { name: "Verbinden und holen" }));
    await waitFor(() => expect(wizard().getByText("Neue Aktivitäten")).toBeInTheDocument());
    expect(wizard().getByText("Lagertage")).toBeInTheDocument();
    expect(await wizard().findByText("Lagereröffnung")).toBeInTheDocument();
    const [path, init] = apiFetch.mock.calls[1];
    expect(path).toBe("/api/integrations/connections");
    expect(path).not.toContain(secret);
    expect(JSON.parse(init.body)).toMatchObject({
      auth_mode: "once", consent: false, password: secret, sync_interval_minutes: null, camp_url: "a1b2c3d4e5f6", display_name: "SoLa 2026",
    });
    expect(apiFetch.mock.calls[2][0]).toBe("/api/time-markers?source_id=s1&limit=4");
    fireEvent.click(wizard().getByRole("button", { name: "Fertig" }));
    const table = within(screen.getByRole("region", { name: /^Aktivitäten für Fotos/ }));
    expect(table.getByRole("button", { name: "SoLa 2026" })).toBeInTheDocument();
    expect(document.body.innerHTML).not.toContain(secret);
  });

  it("verlangt für «Passwort in hocX merken» die ausdrückliche Zustimmung", async () => {
    renderPage();
    await toCampStep();
    fireEvent.click(wizard().getByRole("button", { name: "Weiter" }));
    fireEvent.click(wizard().getByRole("radio", { name: /Passwort in hocX merken/ }));
    const submit = wizard().getByRole("button", { name: "Verbinden und holen" });
    expect(submit).toBeDisabled();
    expect(wizard().getByRole("radiogroup", { name: "Abgleich" })).toBeInTheDocument();
    fireEvent.click(wizard().getByRole("checkbox", { name: /^Ich bin einverstanden/ }));
    expect(submit).toBeEnabled();
  });

  it("bietet das Speichern nicht an, wenn die Installation keinen Schlüssel hat", async () => {
    renderPage([], [{ ...provider, stored_available: false }]);
    await toCampStep();
    fireEvent.click(wizard().getByRole("button", { name: "Weiter" }));
    expect(wizard().getByRole("radio", { name: /Passwort in hocX merken/ })).toBeDisabled();
  });

  it("baut beim Weg «Programmdatei» die Export-Links nur für den eCamp-Host der Installation", async () => {
    renderPage();
    fireEvent.click(screen.getByRole("button", { name: "eCamp verbinden" }));
    fireEvent.click(wizard().getByRole("radio", { name: "Programmdatei hochladen" }));
    expect(wizard().getByRole("heading", { name: "So speicherst du die Programmdatei" })).toBeInTheDocument();
    const url = wizard().getByLabelText(/^Adresse des Lagers \(optional\)/);
    fireEvent.change(url, { target: { value: "https://evil.example/camps/a1b2c3d4e5f6/x" } });
    expect(wizard().getByText("Das ist keine Adresse eines Lagers auf app.ecamp3.ch.")).toBeInTheDocument();
    expect(wizard().queryByRole("link", { name: /Öffnen/ })).not.toBeInTheDocument();
    fireEvent.change(url, { target: { value: "https://app.ecamp3.ch/camps/a1b2c3d4e5f6/SoLa26" } });
    const links = wizard().getAllByRole("link", { name: /Öffnen/ });
    expect(links.map((link) => link.getAttribute("href"))).toEqual([
      "https://app.ecamp3.ch/api/camps/a1b2c3d4e5f6/activities.jsonhal",
      "https://app.ecamp3.ch/api/camps/a1b2c3d4e5f6.jsonhal",
    ]);
    for (const link of links) {
      expect(link).toHaveAttribute("target", "_blank");
      expect(link).toHaveAttribute("rel", "noopener noreferrer");
    }
    expect(wizard().getByRole("button", { name: "Weiter" })).toBeDisabled();
  });

  it("zeigt die Tabelle und in der Seitenleiste Fotos, Zeitraum, Lager-Schalter und Verlauf", async () => {
    apiFetch.mockImplementation((url: string) => {
      if (url.includes("/runs")) {
        return Promise.resolve([
          { id: 2, trigger: "manual", outcome: "failed", error_code: "auth_failed", sources: null, created: null, updated: null, deleted: null, unchanged: null, kept: null, started_at: null, finished_at: "2026-07-13T09:00:00Z" },
          { id: 1, trigger: "setup", outcome: "ok", error_code: null, sources: 1, created: 6, updated: 0, deleted: 0, unchanged: 0, kept: null, started_at: null, finished_at: "2026-07-12T09:00:00Z" },
        ]);
      }
      return Promise.resolve(connection({ sources: [{ ...connection().sources[0], enabled: false }] }));
    });
    renderPage([connection()]);
    const table = within(screen.getByRole("region", { name: /^Aktivitäten für Fotos/ }));
    expect(table.getByText("eCamp · 6 Aktivitäten")).toBeInTheDocument();
    const drawer = openDrawer();
    expect(drawer.getByText("12 Fotos")).toBeInTheDocument();
    expect(drawer.getByText(/12\.07\.2026 - 25\.07\.2026/)).toBeInTheDocument();
    expect(await drawer.findByText("Anmeldung abgelehnt")).toBeInTheDocument();
    expect(drawer.getByText("Einrichtung")).toBeInTheDocument();
    expect(apiFetch).toHaveBeenCalledWith("/api/integrations/connections/c1/runs?limit=5");
    const toggle = drawer.getByRole("switch", { name: "«SoLa 2026» im Abgleich" });
    expect(toggle).toBeChecked();
    fireEvent.click(toggle);
    await waitFor(() => expect(apiFetch).toHaveBeenCalledWith("/api/integrations/sources/s1", { method: "PATCH", body: JSON.stringify({ enabled: false }) }));
    expect(await drawer.findByText("Ausgeschaltet – wird beim Abgleich übersprungen")).toBeInTheDocument();
  });

  it("öffnet die Seitenleiste per Tastatur und schliesst sie mit Escape", async () => {
    apiFetch.mockResolvedValue([]);
    renderPage([connection()]);
    const name = screen.getByRole("button", { name: "SoLa 2026" });
    name.focus();
    expect(name).toHaveFocus();
    fireEvent.click(name);
    expect(screen.getByRole("dialog", { name: "SoLa 2026" })).toBeInTheDocument();
    fireEvent.keyDown(document.activeElement ?? document.body, { key: "Escape" });
    await waitFor(() => expect(screen.queryByRole("dialog", { name: "SoLa 2026" })).not.toBeInTheDocument());
  });

  it("blendet «Fotos zugeordnet» ohne Fotorecht aus", () => {
    apiFetch.mockResolvedValue([]);
    renderPage([connection({ photo_count: null })]);
    const drawer = openDrawer();
    expect(drawer.queryByText("Fotos zugeordnet")).not.toBeInTheDocument();
  });

  it("fragt bei «nur einmalig» für jeden Abgleich neu nach der Anmeldung und zeigt den Fehlertext zum Code", async () => {
    apiFetch.mockRejectedValue(new ApiError("auth_failed", "validation", 400, { code: "auth_failed", message: "auth_failed" }));
    renderPage([connection()]);
    fireEvent.click(screen.getByRole("button", { name: "SoLa 2026 jetzt abgleichen" }));
    expect(apiFetch).not.toHaveBeenCalled();
    const sync = dialog("Jetzt abgleichen");
    fireEvent.change(sync.getByLabelText(/^eCamp-Passwort/), { target: { value: secret } });
    fireEvent.click(sync.getByRole("button", { name: "Anmelden und abgleichen" }));
    expect(await screen.findByText("eCamp hat die Anmeldung abgelehnt. Prüfe E-Mail und Passwort.")).toBeInTheDocument();
    expect(apiFetch.mock.calls[0][0]).toBe("/api/integrations/connections/c1/sync");
  });

  it("gleicht mit gespeichertem Passwort direkt ab und führt eine pausierte Verbindung zur Passworteingabe", async () => {
    apiFetch.mockResolvedValue({ connection: connection({ auth_mode: "stored", has_stored_password: true }), created: 0, updated: 1, deleted: 0, unchanged: 5 });
    const { unmount } = renderPage([connection({ auth_mode: "stored", has_stored_password: true })]);
    fireEvent.click(screen.getByRole("button", { name: "SoLa 2026 jetzt abgleichen" }));
    await waitFor(() => expect(apiFetch).toHaveBeenCalledWith("/api/integrations/connections/c1/sync", expect.objectContaining({ method: "POST", body: "{}" })));
    unmount();

    apiFetch.mockReset();
    apiFetch.mockResolvedValue([]);
    renderPage([connection({ auth_mode: "stored", status: "needs_reauth", last_error_code: "auth_failed" })]);
    expect(screen.getByText("Passwort nötig")).toBeInTheDocument();
    const drawer = openDrawer();
    expect(drawer.getByText(/eCamp hat die Anmeldung abgelehnt/)).toBeInTheDocument();
    fireEvent.click(drawer.getByRole("button", { name: "Passwort eingeben" }));
    expect(apiFetch.mock.calls.every(([url]) => !String(url).endsWith("/sync"))).toBe(true);
    const edit = dialog("Verbindung bearbeiten");
    for (const heading of ["Zugang", "Auswahl", "Abgleich", "Aktuell"]) expect(edit.getByRole("heading", { name: heading })).toBeInTheDocument();
    expect(edit.getByRole("button", { name: "Speichern" })).toBeDisabled();
    fireEvent.change(edit.getByLabelText(/^eCamp-Passwort/), { target: { value: secret } });
    fireEvent.click(edit.getByRole("checkbox", { name: /^Ich bin einverstanden/ }));
    expect(edit.getByRole("button", { name: "Speichern und abgleichen" })).toBeEnabled();
  });

  it("meldet bei Mitglieder-Verbindungen Austritte als «ausgetreten» (1.12.2)", async () => {
    const hitobito = connection({
      id: "h1", provider: "hitobito", display_name: "Jungwacht Muster", auth_mode: "token", instance_host: "db.jubla.ch",
      has_stored_password: true, account_label: null, photo_count: null, sources: [],
      people: {
        instance: "jubla", layer_group_id: "100", layer_name: "Jungwacht Muster", group_ids: ["100"], role_types: ["Group::Flock::Leader"],
        linked: 22, ignored: 0, pending: 0, conflicts: 0, exited: 1, missing: 0,
      },
    });
    const hitobitoProvider: ExternalProvider = { ...provider, key: "hitobito", host: "db.jubla.ch" };
    apiFetch.mockResolvedValue({ connection: hitobito, created: 0, updated: 2, deleted: 1, unchanged: 19 });
    renderPage([hitobito], [provider, hitobitoProvider]);
    fireEvent.click(screen.getByRole("button", { name: "Jungwacht Muster jetzt abgleichen" }));
    await waitFor(() => expect(toast).toHaveBeenCalledWith("Abgleich fertig: 0 neu, 2 geändert, 1 ausgetreten.", "success"));
  });

  it("übernimmt Lager-Schalter im Bearbeiten-Dialog erst beim Speichern", async () => {
    apiFetch.mockImplementation((url: string) => Promise.resolve(url.includes("/runs") ? [] : connection()));
    renderPage([connection()]);
    fireEvent.click(openDrawer().getByRole("button", { name: "Bearbeiten" }));
    const edit = dialog("Verbindung bearbeiten");
    fireEvent.click(edit.getByRole("switch", { name: /SoLa 2026/ }));
    expect(apiFetch.mock.calls.some(([url]) => url === "/api/integrations/sources/s1")).toBe(false);
    fireEvent.click(edit.getByRole("button", { name: "Speichern" }));
    await waitFor(() => expect(apiFetch).toHaveBeenCalledWith("/api/integrations/sources/s1", { method: "PATCH", body: JSON.stringify({ enabled: false }) }));
    await waitFor(() => expect(toast).toHaveBeenCalledWith("Verbindung gespeichert.", "success"));
  });

  it("trennt mit der Wahl, die Aktivitäten zu behalten oder zu löschen", async () => {
    apiFetch.mockResolvedValue(null);
    renderPage([connection()]);
    fireEvent.click(openDrawer().getByRole("button", { name: "Trennen" }));
    const remove = dialog("«SoLa 2026» trennen?");
    expect(remove.getByRole("radio", { name: /Aktivitäten behalten/ })).toBeChecked();
    fireEvent.click(remove.getByRole("radio", { name: /Aktivitäten löschen/ }));
    fireEvent.click(remove.getByRole("button", { name: "Trennen und löschen" }));
    await waitFor(() => expect(apiFetch).toHaveBeenCalledWith("/api/integrations/connections/c1?keep_markers=false", { method: "DELETE" }));
    await waitFor(() => expect(screen.queryByRole("button", { name: "SoLa 2026" })).not.toBeInTheDocument());
  });

  it("zeigt bei ausgeschaltetem eCamp den Hinweis und sperrt Abgleich und Verbinden", () => {
    apiFetch.mockResolvedValue([]);
    renderPage([connection()], [{ ...provider, enabled: false }]);
    expect(screen.getByText(/Die Verbindung zu eCamp ist auf dieser Installation ausgeschaltet/)).toBeInTheDocument();
    expect(screen.getByRole("button", { name: "Quelle verbinden" })).toBeDisabled();
    expect(screen.queryByRole("button", { name: "SoLa 2026 jetzt abgleichen" })).not.toBeInTheDocument();
    expect(screen.getAllByText("Ausgeschaltet").length).toBeGreaterThan(0);
    const drawer = openDrawer();
    expect(drawer.queryByRole("button", { name: "Jetzt abgleichen" })).not.toBeInTheDocument();
  });

  it("öffnet bei einer Programmdatei-Verbindung die Anleitung mit fertigen Links zum bekannten Lager", () => {
    renderPage([connection({ auth_mode: "file", account_label: null })]);
    fireEvent.click(screen.getByRole("button", { name: "Programmdatei für SoLa 2026 hochladen" }));
    const upload = dialog("Programmdatei hochladen");
    expect(upload.getAllByRole("link", { name: /Öffnen/ })[0]).toHaveAttribute("href", "https://app.ecamp3.ch/api/camps/a1b2c3d4e5f6/activities.jsonhal");
    expect(upload.getByRole("button", { name: "Einlesen" })).toBeDisabled();
  });
});
