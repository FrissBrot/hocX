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
import { defaultGroups } from "./holiday-sources";

// Feiertage & Schulferien (OpenHolidays) in Einstellungen › Externe Quellen: Einrichten mit
// Vorschlag, Standard-Schulgruppe, Arten, Modus, Vorschau, Lizenzhinweis; Karte und Trennen.

const providers: ExternalProvider[] = [
  { key: "ecamp3", enabled: true, host: "app.ecamp3.ch", stored_available: true, default_interval_minutes: 180, min_interval_minutes: 60, max_interval_minutes: 1440 },
  { key: "openholidays", enabled: true, host: "openholidaysapi.org", stored_available: true, default_interval_minutes: 180, min_interval_minutes: 60, max_interval_minutes: 1440 },
];

const OPTIONS = {
  countries: [{ code: "CH", name: "Schweiz" }, { code: "DE", name: "Deutschland" }],
  country: "CH",
  subdivisions: [
    { code: "CH-ZH", short: "ZH", name: "Zürich", category: "Kanton", level: 1, parent: null },
    { code: "CH-LU", short: "LU", name: "Luzern", category: "Kanton", level: 1, parent: null },
    { code: "CH-ZH-ZH-ZH", short: "ZH-ZH-ZH", name: "Zürich", category: "Gemeinde", level: 3, parent: "CH-ZH-ZH" },
  ],
  groups: [
    { code: "CH-ZH-VS", short: "ZH-VS", name: "Volksschule", category: "Schulart", level: 1, parent: null },
    { code: "CH-ZH-MS", short: "ZH-MS", name: "Mittelschulen", category: "Schulart", level: 1, parent: null },
  ],
  suggested_country: "CH",
  suggested_regions: ["CH-ZH"],
  language: "de",
};
const PREVIEW = {
  total: 42,
  years: [{ year: 2026, events: 14, days: 70 }, { year: 2027, events: 14, days: 68 }, { year: 2028, events: 14, days: 66 }],
  items: [{ title: "Herbstferien", kind: "school", starts_on: "2026-10-05", ends_on: "2026-10-17", half_day: false }],
};

function holidayConnection(overrides: Partial<ExternalConnection> = {}): ExternalConnection {
  return {
    id: "h1", provider: "openholidays", display_name: "Feiertage Zürich", status: "active", auth_mode: "none", instance_host: "openholidaysapi.org",
    account_label: null, has_stored_password: false, consent_at: null, sync_interval_minutes: 10080, next_sync_at: "2026-12-06T10:00:00Z",
    last_attempt_at: null, last_success_at: "2026-11-29T10:00:00Z", last_error_code: null, paused_at: null, created_at: "2026-11-29T10:00:00Z",
    created_by_name: "Anna", is_own: true, photo_count: 0, sources: [{ id: "s1", external_id: "holidays", title: "Feiertage Zürich", url: null, enabled: true, marker_count: 42, last_success_at: null, last_error_code: null }],
    holiday_config: { country: "CH", regions: ["CH-ZH"], groups: ["CH-ZH-VS"], public: true, school: true, optional: false, bank: false, mode: "info", language: null },
    event_count: 42, modified_event_count: 2,
    ...overrides,
  };
}

function route(url: string) {
  if (url.startsWith("/api/integrations/openholidays/options")) return Promise.resolve(OPTIONS);
  if (url === "/api/integrations/openholidays/preview") return Promise.resolve(PREVIEW);
  if (url === "/api/integrations/openholidays/connections") return Promise.resolve({ connection: holidayConnection(), created: 42, updated: 0, deleted: 0, unchanged: 0 });
  return Promise.resolve(null);
}

function dialog(name: string) {
  return within(screen.getByRole("dialog", { name }));
}

describe("Feiertage & Schulferien", () => {
  beforeEach(() => {
    apiFetch.mockReset();
    toast.mockReset();
    apiFetch.mockImplementation((url: string) => route(url));
  });

  it("wählt die Volksschule als Standard-Schulgruppe", () => {
    expect(defaultGroups(["CH-ZH", "CH-LU"], OPTIONS.groups)).toEqual(["CH-ZH-VS"]);
  });

  it("zeigt den Anbieter ohne Anmeldung mit Lizenzhinweis", () => {
    render(<ExternalSourcesSettings initialConnections={[]} providers={providers} />);
    const card = screen.getByRole("article", { name: "Feiertage & Schulferien" });
    expect(within(card).getByText("Öffentliche Daten, keine Anmeldung")).toBeInTheDocument();
    expect(within(card).getByText("Daten: OpenHolidays API (ODbL)")).toBeInTheDocument();
  });

  it("richtet mit Vorschlag, Vorschau und Info-Modus ein und schickt die Einstellung im Body", async () => {
    render(<ExternalSourcesSettings initialConnections={[]} providers={providers} />);
    fireEvent.click(screen.getByRole("button", { name: "Feiertage & Schulferien verbinden" }));
    const form = () => dialog("Feiertage & Schulferien einrichten");
    // Vorschlag aus den Fotostandorten, Name folgt der Auswahl
    await waitFor(() => expect(form().getByDisplayValue("Feiertage Zürich")).toBeInTheDocument());
    expect(form().getByText("Vorgeschlagen nach den Fotostandorten des Vereins.")).toBeInTheDocument();
    expect(form().getByRole("radio", { name: /Ferien & Feiertage \(nur zur Info\)/ })).toBeChecked();
    expect(form().getByText("Daten: OpenHolidays API (ODbL)")).toBeInTheDocument();
    // Vorschau verzögert: Tage je Jahr und erste Einträge
    await waitFor(() => expect(form().getByText("70 Tage")).toBeInTheDocument(), { timeout: 2000 });
    expect(form().getByText("Herbstferien")).toBeInTheDocument();
    // Optionale Feiertage zuschalten (Schalter per Klick wie per Leertaste)
    fireEvent.click(form().getByRole("switch", { name: "Optionale Feiertage" }));
    fireEvent.click(form().getByRole("radio", { name: /Als normale Termine/ }));
    fireEvent.click(form().getByRole("button", { name: "Verbinden und importieren" }));
    await waitFor(() => expect(toast).toHaveBeenCalledWith("Verbunden: 42 Termine importiert.", "success"));
    const create = apiFetch.mock.calls.find(([url]) => url === "/api/integrations/openholidays/connections");
    expect(create?.[1].method).toBe("POST");
    expect(JSON.parse(create?.[1].body)).toEqual({
      display_name: "Feiertage Zürich",
      config: { country: "CH", regions: ["CH-ZH"], groups: ["CH-ZH-VS"], mode: "events", language: null, public: true, school: true, optional: true, bank: false },
    });
    expect(screen.getByRole("heading", { name: "Feiertage Zürich" })).toBeInTheDocument();
  });

  it("verlangt für Schulferien einen Kanton und mindestens eine Art", async () => {
    apiFetch.mockImplementation((url: string) => (url.startsWith("/api/integrations/openholidays/options") ? Promise.resolve({ ...OPTIONS, suggested_regions: [] }) : route(url)));
    render(<ExternalSourcesSettings initialConnections={[]} providers={providers} />);
    fireEvent.click(screen.getByRole("button", { name: "Feiertage & Schulferien verbinden" }));
    const form = () => dialog("Feiertage & Schulferien einrichten");
    await waitFor(() => expect(form().getByText("Für Schulferien braucht es mindestens einen Kanton.")).toBeInTheDocument());
    expect(form().getByRole("button", { name: "Verbinden und importieren" })).toBeDisabled();
    fireEvent.click(form().getByRole("switch", { name: "Schulferien" }));
    fireEvent.click(form().getByRole("switch", { name: "Feiertage" }));
    expect(form().getByText("Wähle mindestens eine Art aus.")).toBeInTheDocument();
    expect(form().getByRole("button", { name: "Verbinden und importieren" })).toBeDisabled();
  });

  it("zeigt die Karte mit Terminen, gleicht ohne Passwort ab und übersetzt Fehler ohne eCamp-Text", async () => {
    render(<ExternalSourcesSettings initialConnections={[holidayConnection()]} providers={providers} />);
    const card = screen.getByRole("region", { name: "Feiertage Zürich" });
    expect(within(card).getAllByText("42 Termine").length).toBeGreaterThan(0);
    expect(within(card).getByText("Von Hand geändert")).toBeInTheDocument();
    expect(within(card).getByText("CH · ZH")).toBeInTheDocument();
    expect(within(card).getByText("Wöchentlicher Abgleich")).toBeInTheDocument();
    apiFetch.mockRejectedValueOnce(new ApiError("x", "upstream", 502, { code: "network" }));
    fireEvent.click(within(card).getByRole("button", { name: "Jetzt abgleichen" }));
    await waitFor(() => expect(toast).toHaveBeenCalledWith("Die OpenHolidays API ist gerade nicht erreichbar. hocX versucht es später wieder.", "error"));
    expect(apiFetch.mock.calls.some(([url, init]) => url === "/api/integrations/connections/h1/sync" && init.method === "POST")).toBe(true);
  });

  it("trennt wahlweise mit oder ohne Termine", async () => {
    render(<ExternalSourcesSettings initialConnections={[holidayConnection()]} providers={providers} />);
    fireEvent.click(screen.getByRole("button", { name: "Trennen" }));
    const form = dialog("Verbindung trennen");
    expect(form.getByRole("radio", { name: /Termine behalten/ })).toBeChecked();
    fireEvent.click(form.getByRole("radio", { name: /Termine löschen/ }));
    fireEvent.click(form.getByRole("button", { name: "Trennen und Termine löschen" }));
    await waitFor(() => expect(apiFetch).toHaveBeenCalledWith("/api/integrations/connections/h1?keep_events=false", { method: "DELETE" }));
  });
});
