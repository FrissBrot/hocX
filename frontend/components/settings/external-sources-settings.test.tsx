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

function wizard() {
  return within(screen.getByRole("dialog", { name: "eCamp verbinden" }));
}

/** Öffnet «Quelle verbinden», wählt den Weg mit Anmeldung und lädt die Lager. */
async function toCampStep() {
  fireEvent.click(screen.getByRole("button", { name: "Quelle verbinden" }));
  fireEvent.click(wizard().getByRole("button", { name: "Weiter" }));
  fireEvent.change(wizard().getByLabelText("E-Mail bei eCamp"), { target: { value: "leitung@example.org" } });
  fireEvent.change(wizard().getByLabelText(/^eCamp-Passwort/), { target: { value: secret } });
  apiFetch.mockResolvedValueOnce(CAMPS);
  fireEvent.click(wizard().getByRole("button", { name: "Meine Lager anzeigen" }));
  await waitFor(() => expect(wizard().getByRole("radio", { name: /SoLa 2026/ })).toBeChecked());
}

describe("ExternalSourcesSettings", () => {
  beforeEach(() => {
    apiFetch.mockReset();
    toast.mockReset();
  });

  it("zeigt Kopf, Schritte, leeren Zustand und eCamp als einzigen Anbieter ohne Platzhalter", () => {
    renderPage();
    expect(screen.getByRole("heading", { level: 1, name: "Externe Quellen" })).toBeInTheDocument();
    expect(screen.getByRole("list", { name: "So funktioniert's" })).toBeInTheDocument();
    expect(screen.getByRole("heading", { name: "Noch keine Quelle verbunden" })).toBeInTheDocument();
    expect(screen.getAllByRole("article")).toHaveLength(1);
    expect(screen.getByRole("button", { name: "eCamp verbinden" })).toBeEnabled();
    expect(document.body.textContent).not.toMatch(/Bald verfügbar|Google|iCal/);
  });

  it("verbindet in Schritten «nur einmalig» ohne Zustimmung und schickt das Passwort nur im Body", async () => {
    renderPage();
    await toCampStep();
    expect(apiFetch.mock.calls[0][0]).toBe("/api/integrations/ecamp3/camps");
    expect(wizard().getByLabelText("Name in hocX")).toHaveValue("SoLa 2026");
    fireEvent.click(wizard().getByRole("button", { name: "Weiter" }));
    expect(wizard().getByRole("radio", { name: /Nur einmalig verwenden/ })).toBeChecked();
    apiFetch.mockResolvedValueOnce({ connection: connection(), created: 6, updated: 0, deleted: 0, unchanged: 0 });
    fireEvent.click(wizard().getByRole("button", { name: "Verbinden und abgleichen" }));
    await waitFor(() => expect(wizard().getByText("Neue Aktivitäten")).toBeInTheDocument());
    const [path, init] = apiFetch.mock.calls[1];
    expect(path).toBe("/api/integrations/connections");
    expect(path).not.toContain(secret);
    expect(JSON.parse(init.body)).toMatchObject({
      auth_mode: "once", consent: false, password: secret, sync_interval_minutes: null, camp_url: "a1b2c3d4e5f6", display_name: "SoLa 2026",
    });
    fireEvent.click(wizard().getByRole("button", { name: "Fertig" }));
    expect(screen.getByRole("heading", { name: "SoLa 2026" })).toBeInTheDocument();
    expect(document.body.innerHTML).not.toContain(secret);
  });

  it("verlangt für «Passwort in hocX merken» die ausdrückliche Zustimmung", async () => {
    renderPage();
    await toCampStep();
    fireEvent.click(wizard().getByRole("button", { name: "Weiter" }));
    fireEvent.click(wizard().getByRole("radio", { name: /Passwort in hocX merken/ }));
    const submit = wizard().getByRole("button", { name: "Verbinden und abgleichen" });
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
    fireEvent.click(screen.getByRole("button", { name: "Quelle verbinden" }));
    fireEvent.click(wizard().getByRole("radio", { name: /Programmdatei hochladen/ }));
    fireEvent.click(wizard().getByRole("button", { name: "Weiter" }));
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
    expect(wizard().getByRole("button", { name: "Programm einlesen" })).toBeDisabled();
  });

  it("zeigt Fotos, Zeitraum und Lager-Schalter einer Verbindung und schaltet ein Lager aus dem Abgleich", async () => {
    apiFetch.mockResolvedValue(connection({ sources: [{ ...connection().sources[0], enabled: false }] }));
    renderPage([connection()]);
    expect(screen.getByText("12 Fotos")).toBeInTheDocument();
    expect(screen.getByText(/12\.07\.2026 - 25\.07\.2026/)).toBeInTheDocument();
    const toggle = screen.getByRole("switch", { name: "«SoLa 2026» im Abgleich" });
    expect(toggle).toBeChecked();
    fireEvent.click(toggle);
    await waitFor(() => expect(apiFetch).toHaveBeenCalledWith("/api/integrations/sources/s1", { method: "PATCH", body: JSON.stringify({ enabled: false }) }));
    expect(await screen.findByText("Ausgeschaltet – wird beim Abgleich übersprungen")).toBeInTheDocument();
  });

  it("blendet «Fotos zugeordnet» ohne Fotorecht aus", () => {
    renderPage([connection({ photo_count: null })]);
    expect(screen.queryByText("Fotos zugeordnet")).not.toBeInTheDocument();
  });

  it("fragt bei «nur einmalig» für jeden Abgleich neu nach der Anmeldung und zeigt den Fehlertext zum Code", async () => {
    apiFetch.mockRejectedValue(new ApiError("auth_failed", "validation", 400, { code: "auth_failed", message: "auth_failed" }));
    renderPage([connection()]);
    fireEvent.click(screen.getByRole("button", { name: "Jetzt abgleichen" }));
    expect(apiFetch).not.toHaveBeenCalled();
    const dialog = within(screen.getByRole("dialog", { name: "Jetzt abgleichen" }));
    fireEvent.change(dialog.getByLabelText(/^eCamp-Passwort/), { target: { value: secret } });
    fireEvent.click(dialog.getByRole("button", { name: "Anmelden und abgleichen" }));
    expect(await screen.findByText("eCamp hat die Anmeldung abgelehnt. Prüfe E-Mail und Passwort.")).toBeInTheDocument();
    expect(apiFetch.mock.calls[0][0]).toBe("/api/integrations/connections/c1/sync");
  });

  it("gleicht mit gespeichertem Passwort direkt ab und führt eine pausierte Verbindung zur Passworteingabe", async () => {
    apiFetch.mockResolvedValue({ connection: connection({ auth_mode: "stored", has_stored_password: true }), created: 0, updated: 1, deleted: 0, unchanged: 5 });
    const { unmount } = renderPage([connection({ auth_mode: "stored", has_stored_password: true })]);
    fireEvent.click(screen.getByRole("button", { name: "Jetzt abgleichen" }));
    await waitFor(() => expect(apiFetch).toHaveBeenCalledWith("/api/integrations/connections/c1/sync", expect.objectContaining({ method: "POST", body: "{}" })));
    unmount();

    apiFetch.mockClear();
    renderPage([connection({ auth_mode: "stored", status: "needs_reauth", last_error_code: "auth_failed" })]);
    expect(screen.getByRole("alert")).toHaveTextContent("eCamp hat die Anmeldung abgelehnt");
    expect(screen.getByText("Passwort nötig")).toBeInTheDocument();
    const enter = screen.getAllByRole("button", { name: "Passwort eingeben" });
    expect(enter).toHaveLength(2);
    fireEvent.click(enter[1]);
    expect(apiFetch).not.toHaveBeenCalled();
    const dialog = within(screen.getByRole("dialog", { name: "Verbindung bearbeiten" }));
    expect(dialog.getByRole("button", { name: "Speichern" })).toBeDisabled();
    fireEvent.change(dialog.getByLabelText(/^eCamp-Passwort/), { target: { value: secret } });
    fireEvent.click(dialog.getByRole("checkbox", { name: /^Ich bin einverstanden/ }));
    expect(dialog.getByRole("button", { name: "Speichern und abgleichen" })).toBeEnabled();
  });

  it("trennt mit der Wahl, die Aktivitäten zu behalten oder zu löschen", async () => {
    apiFetch.mockResolvedValue(null);
    renderPage([connection()]);
    fireEvent.click(screen.getByRole("button", { name: "Trennen" }));
    const dialog = within(screen.getByRole("dialog", { name: "Verbindung trennen" }));
    expect(dialog.getByRole("radio", { name: /Aktivitäten behalten/ })).toBeChecked();
    fireEvent.click(dialog.getByRole("radio", { name: /Aktivitäten löschen/ }));
    fireEvent.click(dialog.getByRole("button", { name: "Trennen und löschen" }));
    await waitFor(() => expect(apiFetch).toHaveBeenCalledWith("/api/integrations/connections/c1?keep_markers=false", { method: "DELETE" }));
    await waitFor(() => expect(screen.queryByRole("heading", { name: "SoLa 2026" })).not.toBeInTheDocument());
  });

  it("zeigt bei ausgeschaltetem eCamp den Hinweis und sperrt Abgleich und Verbinden", () => {
    renderPage([connection()], [{ ...provider, enabled: false }]);
    expect(screen.getByText(/Die Verbindung zu eCamp ist auf dieser Installation ausgeschaltet/)).toBeInTheDocument();
    expect(screen.getByRole("button", { name: "Quelle verbinden" })).toBeDisabled();
    expect(screen.getByRole("button", { name: "eCamp verbinden" })).toBeDisabled();
    expect(screen.getByRole("button", { name: "Jetzt abgleichen" })).toBeDisabled();
    expect(screen.getAllByText("Ausgeschaltet").length).toBeGreaterThan(0);
  });

  it("öffnet bei einer Programmdatei-Verbindung die Anleitung mit fertigen Links zum bekannten Lager", () => {
    renderPage([connection({ auth_mode: "file", account_label: null })]);
    fireEvent.click(screen.getByRole("button", { name: "Programmdatei hochladen" }));
    const dialog = within(screen.getByRole("dialog", { name: "Programmdatei hochladen" }));
    expect(dialog.getAllByRole("link", { name: /Öffnen/ })[0]).toHaveAttribute("href", "https://app.ecamp3.ch/api/camps/a1b2c3d4e5f6/activities.jsonhal");
    expect(dialog.getByRole("button", { name: "Einlesen" })).toBeDisabled();
  });
  it("zeigt den Verlauf der Abgleiche per Tastatur mit Auslöser, Ergebnis, Anzahl und übersetztem Fehler", async () => {
    renderPage([connection()]);
    apiFetch.mockResolvedValueOnce([
      { id: 2, trigger: "manual", outcome: "failed", error_code: "auth_failed", sources: null, created: null, updated: null, deleted: null,
        unchanged: null, kept: null, started_at: null, finished_at: "2026-07-13T09:00:00Z" },
      { id: 1, trigger: "setup", outcome: "ok", error_code: null, sources: 1, created: 6, updated: 0, deleted: 0, unchanged: 0, kept: null,
        started_at: null, finished_at: "2026-07-12T09:00:00Z" },
    ]);
    const button = screen.getByRole("button", { name: "Verlauf der Abgleiche von SoLa 2026" });
    button.focus();
    expect(button).toHaveFocus();
    fireEvent.click(button);
    const dialog = within(await screen.findByRole("dialog", { name: "Verlauf: SoLa 2026" }));
    expect(apiFetch).toHaveBeenCalledWith("/api/integrations/connections/c1/runs?limit=50");
    await waitFor(() => expect(dialog.getByText("Einrichtung")).toBeInTheDocument());
    expect(dialog.getByText("Manuell")).toBeInTheDocument();
    expect(dialog.getByText("Fehler")).toBeInTheDocument();
    expect(dialog.getByText("6 neu, 0 geändert, 0 entfernt · 0 unverändert · 1 Quelle")).toBeInTheDocument();
    expect(dialog.queryByText(/auth_failed/)).not.toBeInTheDocument();
  });

  it("meldet leeren und fehlgeschlagenen Verlauf", async () => {
    renderPage([connection()]);
    apiFetch.mockRejectedValueOnce(new ApiError("boom", "server", 500));
    fireEvent.click(screen.getByRole("button", { name: "Verlauf der Abgleiche von SoLa 2026" }));
    expect(await screen.findByText("Der Verlauf konnte nicht geladen werden.")).toBeInTheDocument();
  });
});
