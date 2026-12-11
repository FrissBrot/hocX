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
    holiday_config: { country: "CH", regions: ["CH-ZH"], groups: ["CH-ZH-VS"], public: true, school: true, optional: false, bank: false, mode: "info", language: null, months_ahead: null },
    event_count: 42, modified_event_count: 2,
    ...overrides,
  };
}

const UPCOMING = [
  { title: "Weihnachtsferien", starts_on: "2026-12-24", ends_on: "2027-01-03", modified: false },
  { title: "Berchtoldstag Brunch", starts_on: "2027-01-02", ends_on: "2027-01-02", modified: true },
];
const RUNS = [
  { id: 2, trigger: "auto", outcome: "ok", error_code: null, sources: 1, created: 0, updated: 1, deleted: 0, unchanged: 40, kept: 1, started_at: null, finished_at: "2026-11-30T03:00:00Z" },
  { id: 1, trigger: "setup", outcome: "ok", error_code: null, sources: 1, created: 42, updated: 0, deleted: 0, unchanged: 0, kept: 0, started_at: null, finished_at: "2026-11-23T10:00:00Z" },
];

function route(url: string) {
  if (url.startsWith("/api/integrations/openholidays/options")) return Promise.resolve(OPTIONS);
  if (url === "/api/integrations/openholidays/preview") return Promise.resolve(PREVIEW);
  if (url === "/api/integrations/openholidays/connections") return Promise.resolve({ connection: holidayConnection(), created: 42, updated: 0, deleted: 0, unchanged: 0 });
  if (url.startsWith("/api/integrations/connections/h1/upcoming")) return Promise.resolve(UPCOMING);
  if (url.startsWith("/api/integrations/connections/h1/runs")) return Promise.resolve(RUNS);
  return Promise.resolve(null);
}

function dialog(name: string | RegExp) {
  return within(screen.getByRole("dialog", { name }));
}

/** «Quelle verbinden» › Feiertage bis zur Auswahl (Schritt 3). */
async function toSelection() {
  const form = () => dialog("Feiertage & Schulferien verbinden");
  await waitFor(() => expect(form().getByRole("button", { name: "Weiter" })).toBeEnabled());
  fireEvent.click(form().getByRole("button", { name: "Weiter" }));
  expect(form().getByRole("heading", { name: "Was soll hocX holen?" })).toBeInTheDocument();
  return form;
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

  it("zeigt den Anbieter im leeren Zustand ohne Anmeldung", () => {
    render(<ExternalSourcesSettings initialConnections={[]} providers={providers} />);
    expect(screen.getByText("Öffentliche Daten, keine Anmeldung")).toBeInTheDocument();
    expect(screen.getByRole("button", { name: "Feiertage & Schulferien verbinden" })).toBeEnabled();
  });

  it("richtet in Schritten mit Vorschlag, Zusammenfassung und Vorschau ein und schickt die Einstellung im Body", async () => {
    render(<ExternalSourcesSettings initialConnections={[]} providers={providers} />);
    fireEvent.click(screen.getByRole("button", { name: "Feiertage & Schulferien verbinden" }));
    const form = () => dialog("Feiertage & Schulferien verbinden");
    // Schritt 2 Zugang: Land vorgeschlagen, keine Anmeldung
    expect(form().getByRole("list", { name: "Schritte" })).toBeInTheDocument();
    await waitFor(() => expect(form().getByText("Vorgeschlagen nach den Fotostandorten der Organisation.")).toBeInTheDocument());
    expect(form().getByText("Keine – öffentliche Daten der OpenHolidays API (ODbL).")).toBeInTheDocument();
    fireEvent.click(form().getByRole("button", { name: "Weiter" }));
    // Schritt 3 Auswahl: Zusammenfassung zeigt den Zugang
    expect(form().getByText("Schweiz · öffentlich")).toBeInTheDocument();
    // Standard 1.13: Feiertage an, Schulferien aus
    expect(form().getByRole("switch", { name: "Feiertage" })).toBeChecked();
    expect(form().getByRole("switch", { name: "Schulferien" })).not.toBeChecked();
    expect(form().getByText("Gilt nur für diese Feiertagsquelle.", { exact: false })).toBeInTheDocument();
    fireEvent.click(form().getByRole("switch", { name: "Schulferien" }));
    fireEvent.click(form().getByRole("switch", { name: "Optionale Feiertage" }));
    fireEvent.click(form().getByRole("button", { name: "Weiter" }));
    // Schritt 4 Abgleich: Darstellung, Name folgt der Auswahl
    expect(form().getByText("ZH · Feiertage, Schulferien, Optionale Feiertage")).toBeInTheDocument();
    expect(form().getByRole("radio", { name: /Ferien & Feiertage \(nur zur Info\)/ })).toBeChecked();
    await waitFor(() => expect(form().getByDisplayValue("Feiertage Zürich")).toBeInTheDocument());
    fireEvent.click(form().getByRole("radio", { name: /Als normale Termine/ }));
    await waitFor(() => expect(form().getByRole("button", { name: "Vorschau" })).toBeEnabled());
    fireEvent.click(form().getByRole("button", { name: "Vorschau" }));
    // Schritt 5 Vorschau: Termine je Jahr, erste Einträge, Lizenz
    expect(await form().findAllByText("14 Termine", {}, { timeout: 2000 })).toHaveLength(3);
    expect(form().getByText("Herbstferien")).toBeInTheDocument();
    expect(form().getByText("Daten: OpenHolidays API (ODbL)")).toBeInTheDocument();
    expect(form().getByText("42")).toBeInTheDocument();
    fireEvent.click(form().getByRole("button", { name: "Verbinden und importieren" }));
    await waitFor(() => expect(toast).toHaveBeenCalledWith("Verbunden: 42 Termine importiert.", "success"));
    const create = apiFetch.mock.calls.find(([url]) => url === "/api/integrations/openholidays/connections");
    expect(create?.[1].method).toBe("POST");
    expect(JSON.parse(create?.[1].body)).toEqual({
      display_name: "Feiertage Zürich",
      config: { country: "CH", regions: ["CH-ZH"], groups: ["CH-ZH-VS"], mode: "events", language: null, months_ahead: null, public: true, school: true, optional: true, bank: false },
    });
    const table = within(screen.getByRole("region", { name: /^Termine/ }));
    expect(table.getByRole("button", { name: "Feiertage Zürich" })).toBeInTheDocument();
  });

  it("zeigt bei nicht erreichbarer API eine freundliche Meldung mit «Erneut laden»", async () => {
    let calls = 0;
    apiFetch.mockImplementation((url: string) => {
      if (url.startsWith("/api/integrations/openholidays/options")) {
        calls += 1;
        return calls === 1 ? Promise.reject(new Error("network")) : Promise.resolve(OPTIONS);
      }
      return route(url);
    });
    render(<ExternalSourcesSettings initialConnections={[]} providers={providers} />);
    fireEvent.click(screen.getByRole("button", { name: "Feiertage & Schulferien verbinden" }));
    const form = () => dialog("Feiertage & Schulferien verbinden");
    expect(await form().findByText("Die Feiertags-Datenbank antwortet gerade nicht. Bitte in einem Moment erneut laden.")).toBeInTheDocument();
    form().getByRole("button", { name: "Erneut laden" }).focus();
    fireEvent.click(form().getByRole("button", { name: "Erneut laden" }));
    await waitFor(() => expect(form().getByText("Vorgeschlagen nach den Fotostandorten der Organisation.")).toBeInTheDocument());
    expect(form().queryByText("Die Feiertags-Datenbank antwortet gerade nicht. Bitte in einem Moment erneut laden.")).not.toBeInTheDocument();
    expect(calls).toBe(2);
  });

  it("verlangt für Schulferien einen Kanton und mindestens eine Art", async () => {
    apiFetch.mockImplementation((url: string) => (url.startsWith("/api/integrations/openholidays/options") ? Promise.resolve({ ...OPTIONS, suggested_regions: [] }) : route(url)));
    render(<ExternalSourcesSettings initialConnections={[]} providers={providers} />);
    fireEvent.click(screen.getByRole("button", { name: "Feiertage & Schulferien verbinden" }));
    const form = await toSelection();
    // Ohne Kanton und mit Schulferien aus (Standard): kein Hinweis, landesweite Feiertage genügen
    expect(form().getByText("Nur landesweite Feiertage")).toBeInTheDocument();
    expect(form().queryByText("Für Schulferien braucht es mindestens einen Kanton.")).not.toBeInTheDocument();
    expect(form().getByRole("button", { name: "Weiter" })).toBeEnabled();
    // Schulferien ein: Hinweis genau einmal, direkt nach dem Schulferien-Schalter
    fireEvent.click(form().getByRole("switch", { name: "Schulferien" }));
    expect(form().getAllByText("Für Schulferien braucht es mindestens einen Kanton.")).toHaveLength(1);
    const schoolRow = form().getByRole("switch", { name: "Schulferien" }).closest(".switch-row")!;
    expect(schoolRow.nextElementSibling?.textContent).toContain("Für Schulferien braucht es mindestens einen Kanton.");
    expect(form().getByRole("button", { name: "Weiter" })).toBeDisabled();
    fireEvent.click(form().getByRole("switch", { name: "Schulferien" }));
    expect(form().queryByText("Für Schulferien braucht es mindestens einen Kanton.")).not.toBeInTheDocument();
    expect(form().getByRole("button", { name: "Weiter" })).toBeEnabled();
    fireEvent.click(form().getByRole("switch", { name: "Feiertage" }));
    expect(form().getAllByText("Wähle mindestens eine Art aus.").length).toBeGreaterThan(0);
    expect(form().getByRole("button", { name: "Weiter" })).toBeDisabled();
  });

  it("zeigt die Termine-Tabelle, Seitenleiste mit nächsten Einträgen und Verlauf, gleicht ohne Passwort ab", async () => {
    render(<ExternalSourcesSettings initialConnections={[holidayConnection()]} providers={providers} />);
    const table = within(screen.getByRole("region", { name: /^Termine/ }));
    expect(table.getByText("Feiertage & Schulferien · 42 Termine")).toBeInTheDocument();
    expect(table.getByText("Aktiv")).toBeInTheDocument();
    fireEvent.click(table.getByRole("button", { name: "Details von Feiertage Zürich" }));
    const drawer = dialog("Feiertage Zürich");
    expect(drawer.getByText("ZH · Feiertage, Schulferien")).toBeInTheDocument();
    expect(drawer.getByText("Ferien & Feiertage (nur zur Info)")).toBeInTheDocument();
    await waitFor(() => expect(drawer.getByText("Weihnachtsferien")).toBeInTheDocument());
    expect(drawer.getByText("von Hand geändert")).toBeInTheDocument();
    expect(drawer.getByText("Einrichtung")).toBeInTheDocument();
    expect(drawer.getByText("0 neu, 1 geändert, 0 entfernt")).toBeInTheDocument();
    expect(apiFetch).toHaveBeenCalledWith("/api/integrations/connections/h1/upcoming?limit=5");
    apiFetch.mockRejectedValueOnce(new ApiError("x", "backend", 502, { code: "network" }));
    fireEvent.click(drawer.getByRole("button", { name: "Jetzt abgleichen" }));
    await waitFor(() => expect(toast).toHaveBeenCalledWith("Die OpenHolidays API ist gerade nicht erreichbar. hocX versucht es später wieder.", "error"));
    expect(apiFetch.mock.calls.some(([url, init]) => url === "/api/integrations/connections/h1/sync" && init?.method === "POST")).toBe(true);
  });

  it("blendet Verlauf und nächste Einträge aus, wenn der Endpunkt fehlt", async () => {
    apiFetch.mockImplementation((url: string) => (url.includes("/runs") || url.includes("/upcoming") ? Promise.reject(new ApiError("nf", "backend", 404)) : route(url)));
    render(<ExternalSourcesSettings initialConnections={[holidayConnection()]} providers={providers} />);
    fireEvent.click(screen.getByRole("button", { name: "Details von Feiertage Zürich" }));
    const drawer = dialog("Feiertage Zürich");
    await waitFor(() => expect(drawer.queryByRole("heading", { name: "Verlauf" })).not.toBeInTheDocument());
    expect(drawer.queryByRole("heading", { name: "Nächste Einträge" })).not.toBeInTheDocument();
  });

  it("bearbeitet in Zugang · Auswahl · Abgleich und zeigt «Aktuell»", async () => {
    apiFetch.mockImplementation((url: string, init?: { method?: string }) => (
      url === "/api/integrations/openholidays/connections/h1" && init?.method === "PATCH"
        ? Promise.resolve({ connection: holidayConnection({ display_name: "Ferien ZH" }), created: 0, updated: 0, deleted: 0, unchanged: 42, kept: 2 })
        : route(url)
    ));
    render(<ExternalSourcesSettings initialConnections={[holidayConnection()]} providers={providers} />);
    fireEvent.click(screen.getByRole("button", { name: "Details von Feiertage Zürich" }));
    fireEvent.click(dialog("Feiertage Zürich").getByRole("button", { name: "Bearbeiten" }));
    const edit = () => dialog("Verbindung bearbeiten");
    for (const name of ["Zugang", "Auswahl", "Abgleich", "Aktuell"]) expect(edit().getByRole("heading", { name })).toBeInTheDocument();
    await waitFor(() => expect(edit().getByRole("button", { name: "Speichern und abgleichen" })).toBeEnabled());
    fireEvent.change(edit().getByLabelText("Name in hocX"), { target: { value: "Ferien ZH" } });
    fireEvent.click(edit().getByRole("button", { name: "Speichern und abgleichen" }));
    await waitFor(() => expect(toast).toHaveBeenCalledWith("2 von Hand geänderte Termine blieben unverändert.", "info"));
  });

  it("trennt wahlweise mit oder ohne Termine", async () => {
    render(<ExternalSourcesSettings initialConnections={[holidayConnection()]} providers={providers} />);
    fireEvent.click(screen.getByRole("button", { name: "Details von Feiertage Zürich" }));
    fireEvent.click(dialog("Feiertage Zürich").getByRole("button", { name: "Trennen" }));
    const form = dialog("«Feiertage Zürich» trennen?");
    expect(form.getByRole("radio", { name: /Termine behalten/ })).toBeChecked();
    fireEvent.click(form.getByRole("radio", { name: /Termine löschen/ }));
    fireEvent.click(form.getByRole("button", { name: "Trennen und Termine löschen" }));
    await waitFor(() => expect(apiFetch).toHaveBeenCalledWith("/api/integrations/connections/h1?keep_events=false", { method: "DELETE" }));
    await waitFor(() => expect(screen.getByRole("heading", { name: "Noch keine Quelle verbunden" })).toBeInTheDocument());
  });
});
