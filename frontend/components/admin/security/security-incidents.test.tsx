import { fireEvent, render as rtlRender, screen, waitFor, within } from "@testing-library/react";
import type { ReactElement } from "react";
import { beforeEach, describe, expect, it, vi } from "vitest";

const browserApiFetchMock = vi.fn();
const stepUpFetchMock = vi.fn();
const replaceMock = vi.fn();
let search = "";
vi.mock("@/lib/api/client", () => {
  class ApiError extends Error {
    constructor(message: string, public readonly kind: string, public readonly status?: number) {
      super(message);
    }
  }
  return { ApiError, browserApiFetch: (...args: unknown[]) => browserApiFetchMock(...args) };
});
vi.mock("@/lib/admin-step-up", () => ({ stepUpFetch: (...args: unknown[]) => stepUpFetchMock(...args) }));
vi.mock("next/navigation", () => ({
  usePathname: () => "/admin/security/incidents",
  useRouter: () => ({ replace: replaceMock, push: vi.fn() }),
  useSearchParams: () => new URLSearchParams(search),
}));

import { ApiError } from "@/lib/api/client";
import { ConfirmProvider } from "@/contexts/confirm-context";
import { ToastProvider } from "@/contexts/toast-context";
import type { SecurityIncident, SecurityIncidentDetail, SecuritySituation } from "@/types/admin-security";

import { SecurityIncidents } from "./security-incidents";
import { SecuritySituationView } from "./security-situation";

function render(ui: ReactElement) {
  return rtlRender(
    <ToastProvider>
      <ConfirmProvider>{ui}</ConfirmProvider>
    </ToastProvider>,
  );
}

// Gekürztes Netz-Pseudonym der Testdaten (als Konstante: «key: <hex>» hält gitleaks sonst für einen Schlüssel)
const NET_SHORT = "3f9a1c07be42";

const incident: SecurityIncident = {
  id: 42, key: "auth:spraying:3f9a1c07be42", rule: "spraying", rules: ["spraying"], subject: "3f9a1c07be42", subject_label: null, severity: "critical",
  status: "new", active: true, trigger_count: 1, first_seen_at: "2026-11-26T09:12:00Z", last_triggered_at: "2026-11-26T09:50:00Z",
  cleared_at: null, acknowledged_at: null, closed_at: null, updated_at: "2026-11-26T09:12:00Z", assignee: null, tenant: null,
  window_minutes: 15, spark: [0, 1, 2, 4, 8, 12, 9, 3, 1, 0, 0, 0], privacy_breach: false, privacy_breach_marked_at: null,
};

const detail: SecurityIncidentDetail = {
  ...incident,
  window: { start: "2026-11-26T08:57:00Z", end: "2026-11-26T10:00:00Z" },
  facts: { events: 420, failures: 412, blocked: 6, challenged: 2, successes: 0, accounts: 14, networks: 1, tenants: 3, countries: 1 },
  max_risk: 62, stage: 4,
  participants: { networks: [{ key: NET_SHORT, events: 420, failures: 412, country: "NL" }], accounts: [], tenants: [], countries: [{ code: "NL", events: 420, failures: 412 }] },
  reasons: [{ code: "new_device", count: 12, weight: 10 }],
  timeline: [
    { kind: "activity", id: 1, at: "2026-11-26T09:12:00Z", type: "triggered", admin: null, from: null, to: "critical", note: null },
    { kind: "event", at: "2026-11-26T09:13:00Z", event_id: "e1", event_type: "login.password", outcome: "failure", risk_score: 35, subject: "7c2e91a0f3b1", net: "3f9a1c07be42", country: "NL", marker: "first", stage: null, block_scope: null },
  ],
  notes: [], assignees: [{ id: "me-id", name: "Remo" }], can_block: true, event_filter: { net: "3f9a1c07be42" }, me: "me-id",
  actions: { notify_tenants: [], revoke_device: null, end_admin_sessions: false, self_confirm: false },
};

function respond(map: Record<string, unknown>) {
  browserApiFetchMock.mockImplementation((path: unknown) => {
    if (typeof path !== "string") return Promise.resolve(undefined);
    const key = Object.keys(map).sort((a, b) => b.length - a.length).find((prefix) => path.startsWith(prefix));
    const value = key ? map[key] : undefined;
    return value instanceof Error ? Promise.reject(value) : Promise.resolve(value);
  });
}

const STATS = { open: 1, critical: 1, unassigned: 1, new: 1, mtta_seconds: 1740, mttr_seconds: null, false_positives: 2, closed: 9, false_positive_rate: 2 / 9, days: 30 };

describe("Vorfälle (1.6)", () => {
  beforeEach(() => {
    browserApiFetchMock.mockReset();
    stepUpFetchMock.mockReset();
    replaceMock.mockReset();
    search = "";
  });

  const LIST = { items: [incident], total: 1, offset: 0, limit: 50, counts: { open: 1, new: 1, in_progress: 0, closed: 0, all: 1 } };
  const routes = (detailValue: unknown = detail) => ({
    "/api/admin/auth-security/incidents/stats": STATS,
    "/api/admin/auth-security/incidents/42": detailValue,
    "/api/admin/auth-security/incidents?": LIST,
  });
  const TITLE = "Password Spraying aus einem Netz";

  it("1.12: Zeilenklick öffnet den Vorfall als Popup, Nummer in der URL, Escape schliesst, Fokus zurück auf die Zeile", async () => {
    respond(routes());
    render(<SecurityIncidents />);
    expect(await screen.findByText("29 min")).toBeInTheDocument();
    expect(screen.getByText("22 %")).toBeInTheDocument();
    const rowButton = await screen.findByRole("button", { name: "INC-0042 öffnen" });
    rowButton.focus();
    // Klick auf die Zelle mit dem Betroffenen (nicht die Nummer) öffnet ebenfalls
    fireEvent.click(screen.getByText("Netz 3f9a1c07be42"));
    const dialog = await screen.findByRole("dialog", { name: TITLE });
    expect(dialog).toHaveAttribute("aria-modal", "true");
    expect(dialog.classList.contains("admin-incident-popup")).toBe(true);
    // Fokus liegt im Popup
    await waitFor(() => expect(dialog.contains(document.activeElement)).toBe(true));
    expect(within(dialog).getAllByText("412").length).toBeGreaterThan(0);
    // Steuerleiste, Fuss und Kopf nach Design
    expect(within(dialog).getByRole("radiogroup", { name: "Status" })).toBeInTheDocument();
    expect(within(dialog).getByRole("radio", { name: "Neu" })).toHaveAttribute("aria-checked", "true");
    expect(within(dialog).getByRole("button", { name: "Übernehmen" })).toBeInTheDocument();
    expect(within(dialog).getByRole("button", { name: "Abschliessen" })).toBeInTheDocument();
    expect(within(dialog).getByRole("button", { name: "Fehlalarm" })).toBeInTheDocument();
    expect(within(dialog).getByRole("link", { name: "Im Lagebild öffnen" })).toHaveAttribute("href", "/admin/security?incident=42");
    await waitFor(() => expect(replaceMock).toHaveBeenLastCalledWith("/admin/security/incidents?incident=42", { scroll: false }));
    // Reiter wechseln: Verlauf zeigt Zeitleiste, Beteiligte die Netze
    fireEvent.click(within(dialog).getByRole("tab", { name: /Verlauf/ }));
    expect(within(dialog).getByText("Erstes Ereignis: login.password · Fehlschlag")).toBeInTheDocument();
    fireEvent.click(within(dialog).getByRole("tab", { name: "Beteiligte" }));
    expect(within(dialog).getByRole("link", { name: "Alle Ereignisse" })).toBeInTheDocument();
    // Escape schliesst, Fokus kehrt auf den Knopf der Zeile zurück
    fireEvent.keyDown(document.activeElement ?? dialog, { key: "Escape" });
    await waitFor(() => expect(screen.queryByRole("dialog")).toBeNull());
    await waitFor(() => expect(document.activeElement).toBe(screen.getByRole("button", { name: "INC-0042 öffnen" })));
  });

  it("1.12: Tastatur – Enter auf der Nummer öffnet, ✕ schliesst, Fokus zurück; Reiter per Pfeiltaste", async () => {
    respond(routes());
    render(<SecurityIncidents />);
    const rowButton = await screen.findByRole("button", { name: "INC-0042 öffnen" });
    expect(rowButton.tagName).toBe("BUTTON");
    expect(rowButton.closest("tr")).toHaveClass("table-row-clickable");
    rowButton.focus();
    // Enter/Leertaste auf einem <button> = click-Ereignis
    fireEvent.click(rowButton);
    const dialog = await screen.findByRole("dialog", { name: TITLE });
    const overview = within(dialog).getByRole("tab", { name: "Überblick" });
    overview.focus();
    fireEvent.keyDown(overview, { key: "ArrowRight" });
    expect(within(dialog).getByRole("tab", { name: /Verlauf/ })).toHaveAttribute("aria-selected", "true");
    fireEvent.click(within(dialog).getByRole("button", { name: "Schliessen" }));
    await waitFor(() => expect(screen.queryByRole("dialog")).toBeNull());
    await waitFor(() => expect(document.activeElement).toBe(screen.getByRole("button", { name: "INC-0042 öffnen" })));
  });

  it("1.12: Deep-Link ?incident= öffnet das Popup direkt", async () => {
    search = "incident=42";
    respond(routes());
    render(<SecurityIncidents />);
    expect(await screen.findByRole("dialog", { name: TITLE })).toBeInTheDocument();
  });

  it("1.12: Übernehmen, Status, Abschliessen mit Begründung, Wieder öffnen und Notiz ohne Passkey", async () => {
    search = "incident=42";
    browserApiFetchMock.mockReset();
    respond(routes());
    const posts: [string, unknown][] = [];
    const base = browserApiFetchMock.getMockImplementation()!;
    browserApiFetchMock.mockImplementation((path: unknown, init?: { method?: string; body?: string }) => {
      if (init?.method === "POST") {
        posts.push([String(path), JSON.parse(init.body ?? "null")]);
        return Promise.resolve({});
      }
      return base(path);
    });
    render(<SecurityIncidents />);
    const dialog = await screen.findByRole("dialog", { name: TITLE });

    fireEvent.click(within(dialog).getByRole("button", { name: "Übernehmen" }));
    await waitFor(() => expect(posts).toContainEqual(["/api/admin/auth-security/incidents/42/assign", { admin_id: "me-id" }]));

    fireEvent.click(within(dialog).getByRole("radio", { name: "In Bearbeitung" }));
    await waitFor(() => expect(posts).toContainEqual(["/api/admin/auth-security/incidents/42/status", { status: "in_progress" }]));

    // Abschliessen: Unteransicht im Popup (kein zweites Modal), Begründung optional
    fireEvent.click(within(dialog).getByRole("button", { name: "Abschliessen" }));
    const heading = await within(dialog).findByRole("heading", { name: "Status «Erledigt» setzen" });
    await waitFor(() => expect(document.activeElement).toBe(heading));
    expect(screen.getAllByRole("dialog")).toHaveLength(1);
    fireEvent.change(within(dialog).getByLabelText(/^Begründung \(optional\)/), { target: { value: "Behoben" } });
    fireEvent.click(within(dialog).getByRole("button", { name: "Status setzen" }));
    await waitFor(() => expect(posts).toContainEqual(["/api/admin/auth-security/incidents/42/status", { status: "resolved", note: "Behoben" }]));
    await waitFor(() => expect(within(dialog).queryByRole("heading", { name: "Status «Erledigt» setzen" })).toBeNull());

    // Fehlalarm über den Fuss, Escape in der Unteransicht führt zurück statt zu schliessen
    const falseAlarm = within(dialog).getByRole("button", { name: "Fehlalarm" });
    falseAlarm.focus();
    fireEvent.click(falseAlarm);
    await within(dialog).findByRole("heading", { name: "Status «Fehlalarm» setzen" });
    fireEvent.keyDown(document.activeElement ?? dialog, { key: "Escape" });
    await waitFor(() => expect(within(dialog).queryByRole("heading", { name: "Status «Fehlalarm» setzen" })).toBeNull());
    expect(screen.getByRole("dialog", { name: TITLE })).toBeInTheDocument();
    await waitFor(() => expect(document.activeElement).toBe(within(dialog).getByRole("button", { name: "Fehlalarm" })));

    fireEvent.click(within(dialog).getByRole("tab", { name: /Verlauf/ }));
    fireEvent.change(within(dialog).getByLabelText(/^Notiz hinzufügen/), { target: { value: "Hosting-Netz" } });
    fireEvent.click(within(dialog).getByRole("button", { name: "Notiz speichern" }));
    await waitFor(() => expect(posts).toContainEqual(["/api/admin/auth-security/incidents/42/notes", { note: "Hosting-Netz" }]));
    expect(stepUpFetchMock).not.toHaveBeenCalled();
  });

  it("1.12: abgeschlossener Vorfall – «Wieder öffnen» ohne Passkey", async () => {
    search = "incident=42";
    respond(routes({ ...detail, status: "resolved", closed_at: "2026-11-26T11:00:00Z" }));
    const base = browserApiFetchMock.getMockImplementation()!;
    browserApiFetchMock.mockImplementation((path: unknown, init?: { method?: string }) => (init?.method === "POST" ? Promise.resolve({}) : base(path)));
    render(<SecurityIncidents />);
    const dialog = await screen.findByRole("dialog", { name: TITLE });
    expect(within(dialog).queryByRole("button", { name: "Abschliessen" })).toBeNull();
    fireEvent.click(within(dialog).getByRole("button", { name: "Wieder öffnen" }));
    await waitFor(() => expect(browserApiFetchMock).toHaveBeenCalledWith("/api/admin/auth-security/incidents/42/status", {
      method: "POST", body: JSON.stringify({ status: "in_progress" }),
    }));
    expect(stepUpFetchMock).not.toHaveBeenCalled();
  });

  it("Netz sperren bleibt mit Passkey (security-block), als Unteransicht im Popup", async () => {
    search = "incident=42";
    stepUpFetchMock.mockResolvedValue({});
    respond(routes());
    render(<SecurityIncidents />);
    const dialog = await screen.findByRole("dialog", { name: TITLE });
    fireEvent.click(within(dialog).getByRole("button", { name: "Netz sperren (Stufe 5)" }));
    await within(dialog).findByRole("heading", { name: `Netz ${NET_SHORT} sperren` });
    expect(screen.getAllByRole("dialog")).toHaveLength(1);
    fireEvent.change(within(dialog).getByLabelText(/^Grund/), { target: { value: "Spraying" } });
    fireEvent.click(within(dialog).getByRole("button", { name: "Mit Passkey sperren" }));
    await waitFor(() => expect(stepUpFetchMock).toHaveBeenCalledWith("security-block", "/api/admin/auth-security/incidents/42/block", {
      method: "POST", body: JSON.stringify({ minutes: 60, reason: "Spraying" }),
    }));
  });

  it("Kennzeichen «Datenschutzverletzung»: Schalter per Tastatur erreichbar, Änderung weiter über den Passkey", async () => {
    search = "incident=42";
    stepUpFetchMock.mockResolvedValue({});
    respond(routes());
    render(<SecurityIncidents />);

    const toggle = await screen.findByRole("switch", { name: /Als Datenschutzverletzung kennzeichnen/ });
    expect(toggle).not.toBeChecked();
    expect(screen.getByText(/mindestens 2 Jahre erhalten statt 365 Tage/)).toBeTruthy();
    toggle.focus();
    expect(document.activeElement).toBe(toggle);
    fireEvent.click(toggle);

    await waitFor(() => expect(stepUpFetchMock).toHaveBeenCalledWith("security-incident", "/api/admin/auth-security/incidents/42/privacy-breach", {
      method: "POST", body: JSON.stringify({ privacy_breach: true }),
    }));
  });

  it("zeigt einen gekennzeichneten Vorfall mit Badge und Datum", async () => {
    search = "incident=42";
    respond(routes({ ...detail, privacy_breach: true, privacy_breach_marked_at: "2026-11-27T08:00:00Z" }));
    render(<SecurityIncidents />);

    expect(await screen.findByRole("switch", { name: /Als Datenschutzverletzung kennzeichnen/ })).toBeChecked();
    expect(screen.getByText("Datenschutzverletzung")).toBeTruthy();
    expect(screen.getByText(/Gekennzeichnet am .*Aufbewahrung mindestens 2 Jahre/)).toBeTruthy();
  });

  it("support-Rolle (403) sieht einen Hinweis", async () => {
    respond({ "/api/admin/auth-security": new ApiError("forbidden", "auth", 403) });
    render(<SecurityIncidents />);
    expect(await screen.findByText("Diese Ansicht ist nur für Owner sichtbar.")).toBeInTheDocument();
  });
});

describe("Lagebild (1.6)", () => {
  beforeEach(() => {
    browserApiFetchMock.mockReset();
    search = "";
  });

  const points = Array.from({ length: 48 }, (_, index) => ({
    start: new Date(Date.UTC(2026, 10, 25, 10) + index * 1800_000).toISOString(), failures: index === 47 ? 412 : 1, blocked: 0, challenged: 0, successes: 3,
  }));
  const situation: SecuritySituation = {
    range: "24h", start: points[0].start, end: "2026-11-26T10:00:00Z", bucket_minutes: 30,
    posture: { level: "attack", attack_mode: false, open: 1, critical: 1, active_rules: 1, rules_near: 0 },
    points,
    totals: { failures: 459, blocked: 0, challenged: 0, successes: 144, admin_logins: 2 },
    previous: { failures: 31, blocked: 0, challenged: 0, successes: 140, admin_logins: 2 },
    incident_stats: STATS,
    markers: [{ id: 42, rule: "spraying", severity: "critical", status: "new", at: "2026-11-26T09:12:00Z" }],
    heatmap: [{ dow: 3, hour: 9, count: 412 }], heatmap_days: 7,
    countries: [{ code: "NL", failures: 412 }, { code: null, failures: 3 }],
    networks: [{ net: "3f9a1c07be42", failures: 412, accounts: 14, tenants: 3, country: "NL" }],
    accounts: [{ subject: "7c2e91a0f3b1", failures: 61, networks: 1 }],
    active_blocks: 2,
  };

  it("zeigt Lage, Kennzahlen, Markierungen und Tabellenalternativen", async () => {
    respond({
      "/api/admin/auth-security/situation": situation,
      "/api/admin/auth-security/incidents/42": detail,
      "/api/admin/auth-security/incidents?": { items: [incident], total: 1, offset: 0, limit: 8, counts: { open: 1, new: 1, in_progress: 0, closed: 0, all: 1 } },
      "/api/admin/auth-security/alert-rules": [],
    });
    render(<SecuritySituationView />);
    expect(await screen.findByText("1 kritischer Vorfall offen, die Regel löst noch aus. Die Abwehr greift automatisch.")).toBeInTheDocument();
    expect(screen.getByText("1381 % ggü. Vorperiode (31)")).toBeInTheDocument();
    expect(screen.getByRole("button", { name: /^#42 öffnen, erkannt/ })).toBeInTheDocument();
    // vier grosse Kacheln (Übersicht vor 1.7), die übrigen kompakt darunter
    const kpis = screen.getByRole("region", { name: "Kennzahlen" });
    expect(within(kpis).getAllByRole("link")).toHaveLength(3);
    expect(within(kpis).getByText("Aktive Sperren")).toBeInTheDocument();
    expect(within(kpis).getByText("Abgewiesen 24 h: 0")).toBeInTheDocument();
    expect(within(kpis).getByText("1 kritisch")).toBeInTheDocument();
    expect(screen.getByText("Zusatzprüfungen 24 h")).toBeInTheDocument();
    expect(screen.getByText("Ø bis Übernahme")).toBeInTheDocument();
    // auffällige Netze und betroffene Konten als Tabellen
    expect(screen.getByRole("heading", { name: "Auffällige Netze (24 h)" })).toBeInTheDocument();
    expect(screen.getByRole("heading", { name: "Betroffene Konten (24 h)" })).toBeInTheDocument();
    expect(screen.getByRole("link", { name: "7c2e91a0f3b1" })).toHaveAttribute("href", "/admin/security/events?range=7d&subject=7c2e91a0f3b1");
    // ohne Auswahl kein Detail (kein leerer Platzhalter); die Lage-Karte öffnet den wichtigsten offenen Vorfall
    expect(screen.queryByRole("dialog")).toBeNull();
    expect(screen.queryByText("Kein Vorfall ausgewählt.")).toBeNull();
    const posture = screen.getByRole("region", { name: "Lage" });
    fireEvent.click(await within(posture).findByRole("button", { name: /INC-0042.*Password Spraying aus einem Netz/ }));
    // 1.12: auch im Lagebild als Popup, mit Link in die Vorfall-Liste
    const dialog = await screen.findByRole("dialog", { name: "Password Spraying aus einem Netz" });
    expect(within(dialog).getByRole("link", { name: "In Vorfällen öffnen" })).toHaveAttribute("href", "/admin/security/incidents?incident=42");
    fireEvent.click(within(dialog).getByRole("button", { name: "Schliessen" }));
    await waitFor(() => expect(screen.queryByRole("dialog")).toBeNull());
    // Fokus zurück auf die Karte des Vorfalls in der Warteschlange
    await waitFor(() => expect(document.activeElement).toHaveAttribute("data-incident", "42"));
    const heatmap = screen.getByRole("img", { name: "Fehlversuche nach Wochentag und Stunde" });
    expect(heatmap).toHaveAttribute("aria-describedby");
    const toggles = screen.getAllByRole("button", { name: "Daten als Tabelle" });
    fireEvent.click(toggles[1]);
    expect(await screen.findByRole("rowheader", { name: "Mi" })).toBeInTheDocument();
    expect(screen.getByText("Niederlande (NL)")).toBeInTheDocument();
    expect(screen.getByText("unbekannt")).toBeInTheDocument();
    // Live umschalten
    const live = screen.getByRole("button", { name: "Live" });
    fireEvent.click(live);
    expect(screen.getByRole("button", { name: "Pausiert" })).toHaveAttribute("aria-pressed", "false");
  });

  it("ohne offene Vorfälle: ruhige Lage, kurze Leerdarstellung, keine Vorfall-Verknüpfung", async () => {
    respond({
      "/api/admin/auth-security/situation": {
        ...situation, posture: { level: "calm", attack_mode: false, open: 0, critical: 0, active_rules: 0, rules_near: 0 }, markers: [],
        incident_stats: { ...STATS, open: 0, critical: 0 },
      },
      "/api/admin/auth-security/incidents?": { items: [], total: 0, offset: 0, limit: 8, counts: { open: 0, new: 0, in_progress: 0, closed: 0, all: 0 } },
      "/api/admin/auth-security/alert-rules": [],
    });
    render(<SecuritySituationView />);
    expect(await screen.findByText("Fehlversuche im gewohnten Rahmen, keine offenen Vorfälle.")).toBeInTheDocument();
    expect(await screen.findByText(/^Keine offenen Vorfälle\. Neue Warnungen/)).toBeInTheDocument();
    expect(within(screen.getByRole("region", { name: "Lage" })).queryByRole("button")).toBeNull();
    expect(screen.queryByRole("dialog")).toBeNull();
  });
});
