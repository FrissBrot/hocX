// «Mein Profil › Verbindungen» auf dem Smartphone (1.11): Liste «Aktiv»/«Einrichten», Gerät als
// eigene Ansicht mit Zustand, Optionen, neuem Passwort und Widerrufen (Rückfrage).
import { fireEvent, render, screen, waitFor, within } from "@testing-library/react";
import { beforeEach, describe, expect, it, vi } from "vitest";

const api = vi.hoisted(() => ({
  updateCalDavConnection: vi.fn(),
  previewCalDav: vi.fn(),
  previewCalDavEvents: vi.fn(),
  resetCalDavPassword: vi.fn(),
  revokeCalDavConnection: vi.fn(),
}));
const confirm = vi.hoisted(() => vi.fn());
const push = vi.hoisted(() => vi.fn());
const params = vi.hoisted(() => ({ value: new URLSearchParams() }));
const fetchApi = vi.hoisted(() => vi.fn());
vi.mock("@/lib/api/client", () => ({ browserApiFetch: (url: string, init?: unknown) => fetchApi(url, init) }));

vi.mock("@/lib/caldav", async (importOriginal) => ({ ...(await importOriginal<typeof import("@/lib/caldav")>()), ...api }));
vi.mock("@/contexts/toast-context", () => ({ useToast: () => vi.fn() }));
vi.mock("@/contexts/confirm-context", () => ({ useConfirm: () => confirm }));
vi.mock("@/components/security/totp-qr-code", () => ({ TotpQrCode: () => null }));
vi.mock("@/components/claude-access/claude-connections-section", () => ({ ClaudeConnectionsSection: () => <p>Claude-Bereich</p> }));
vi.mock("next/navigation", () => ({
  useRouter: () => ({ refresh: vi.fn(), push, replace: vi.fn() }),
  usePathname: () => "/profile/connections",
  useSearchParams: () => params.value,
}));

import { ConnectionsMobile } from "@/components/connections/connections-mobile";
import type { CalDavConnection } from "@/lib/caldav";
import type { ClaudeAccessMe } from "@/lib/claude-access/types";

function device(overrides: Partial<CalDavConnection> = {}): CalDavConnection {
  return {
    id: "0190c0de-0000-7000-8000-000000000001",
    name: "iPhone von Mia",
    list_name: "hocX – Pendenzen (Verein)",
    username: "hocx-abcdefghij",
    todo_scope: "mine",
    filter_tags: [],
    allow_complete: false,
    include_events: true,
    include_todos: true,
    event_list_name: "hocX – Termine (Verein)",
    event_filter_tags: [],
    include_holidays: true,
    write_state: "off",
    status: "active",
    created_at: "2026-11-29T10:00:00Z",
    secret_created_at: "2026-11-29T10:00:00Z",
    last_accessed_at: "2026-12-02T07:12:00Z",
    last_client: "apple",
    server_url: "https://app.example/api/caldav/",
    principal_url: "https://app.example/api/caldav/principals/x/",
    list_url: "https://app.example/api/caldav/calendars/x/todos/",
    events_url: "https://app.example/api/caldav/calendars/x/events/",
    ...overrides,
  };
}

function renderMobile(devices: CalDavConnection[] = [device()], claude: { me: ClaudeAccessMe; connections: [] } | null = null) {
  render(
    <ConnectionsMobile
      feedKinds={["events", "todos"]}
      initialFeeds={[]}
      tenantName="Verein"
      caldavConnections={devices}
      tagOptions={{ events: [], todos: [] }}
      mfaActive={false}
      writePolicy="blocked"
      claude={claude}
    />,
  );
}

beforeEach(() => {
  vi.clearAllMocks();
  params.value = new URLSearchParams();
  api.previewCalDav.mockResolvedValue({ count: 1 });
  api.previewCalDavEvents.mockResolvedValue({ count: 2 });
});

describe("Übersicht", () => {
  it("zeigt aktive Geräte mit Zustand und was sich einrichten lässt", () => {
    renderMobile([device(), device({ id: "0190c0de-0000-7000-8000-000000000002", name: "Mac", last_accessed_at: null })], {
      me: { available: true } as ClaudeAccessMe,
      connections: [],
    });
    const active = screen.getByRole("region", { name: "Aktiv" });
    const row = within(active).getByRole("link", { name: /iPhone von Mia/ });
    expect(row).toHaveAttribute("href", "/profile/connections?view=device&id=0190c0de-0000-7000-8000-000000000001");
    expect(within(row).getByText("Verbunden")).toBeInTheDocument();
    expect(within(active).getByRole("link", { name: /Mac/ })).toHaveTextContent("Noch nicht abgerufen");
    const setup = screen.getByRole("region", { name: "Einrichten" });
    expect(within(setup).getByRole("button", { name: /Termine und Pendenzen auf deinem Gerät/ })).toBeInTheDocument();
    expect(within(setup).getByRole("button", { name: /Kalender-Abo/ })).toBeInTheDocument();
    fireEvent.click(within(setup).getByRole("button", { name: /Claude verbinden/ }));
    expect(push).toHaveBeenCalledWith("/profile/connections?view=claude", { scroll: false });
  });

  it("«Termine und Pendenzen auf dem Gerät» öffnet den Assistenten", () => {
    renderMobile([]);
    expect(screen.queryByRole("region", { name: "Aktiv" })).not.toBeInTheDocument();
    fireEvent.click(screen.getByRole("button", { name: /Termine und Pendenzen auf deinem Gerät/ }));
    expect(screen.getByRole("dialog", { name: "Termine und Pendenzen auf dem Gerät anzeigen" })).toBeInTheDocument();
  });
});

describe("Gerät", () => {
  it("zeigt Zustand, was es bekommt, Optionen per «Ändern» und widerruft nach Rückfrage", async () => {
    params.value = new URLSearchParams("view=device&id=0190c0de-0000-7000-8000-000000000001");
    confirm.mockResolvedValue(true);
    api.revokeCalDavConnection.mockResolvedValue(undefined);
    renderMobile([device({ write_state: "blocked" })]);
    expect(screen.getByRole("heading", { level: 1, name: "iPhone von Mia" })).toBeInTheDocument();
    expect(screen.getByRole("status")).toHaveTextContent(/Verbunden.*Zuletzt abgerufen.*Apple/);
    expect(screen.getByText(/mit Ferien & Feiertagen · nur anschauen/)).toBeInTheDocument();

    const change = screen.getByRole("button", { name: "Ändern" });
    expect(change).toHaveAttribute("aria-expanded", "false");
    fireEvent.click(change);
    expect(screen.getByRole("button", { name: "Fertig" })).toHaveAttribute("aria-expanded", "true");
    // Verein sperrt das Abhaken: Schloss statt Schalter
    expect(screen.getByText("Deine Organisation erlaubt kein Abhaken aus Kalender-Apps.")).toBeInTheDocument();

    fireEvent.click(screen.getByRole("button", { name: /^Widerrufen/ }));
    await waitFor(() => expect(api.revokeCalDavConnection).toHaveBeenCalledWith("0190c0de-0000-7000-8000-000000000001"));
    expect(confirm).toHaveBeenCalledWith(expect.objectContaining({ title: "«iPhone von Mia» widerrufen?", tone: "danger" }));
    expect(push).toHaveBeenCalledWith("/profile/connections", { scroll: false });
  });

  it("Zurück führt zur Übersicht", () => {
    params.value = new URLSearchParams("view=device&id=0190c0de-0000-7000-8000-000000000001");
    renderMobile();
    fireEvent.click(screen.getByRole("button", { name: "Verbindungen" }));
    expect(push).toHaveBeenCalledWith("/profile/connections", { scroll: false });
  });
});

describe("Kalender-Abo in zwei Schritten", () => {
  it("legt die gewählten Abos mit «nur Titel und Datum» an und zeigt danach App, Schritte und Adresse", async () => {
    params.value = new URLSearchParams("view=calendar-new");
    fetchApi.mockImplementation((url: string, init?: { body?: string }) => {
      const kind = url.endsWith("/events") ? "events" : "todos";
      return Promise.resolve({ kind, path: `/api/public/calendar/${kind}-token.ics`, calendar_name: "hocX", status: "active", ...JSON.parse(init?.body ?? "{}") });
    });
    renderMobile([]);
    expect(screen.getByRole("progressbar")).toHaveAttribute("aria-valuenow", "1");
    expect(screen.getByRole("switch", { name: /Nur Titel und Datum/ })).toBeChecked();
    // Pendenzen abwählen: Optionen der Pendenzen verschwinden
    fireEvent.click(screen.getByRole("switch", { name: /^Pendenzen/ }));
    expect(screen.queryByRole("radio", { name: "Nur meine Pendenzen" })).not.toBeInTheDocument();
    fireEvent.click(screen.getByRole("button", { name: "Abo erstellen" }));
    await waitFor(() => expect(fetchApi).toHaveBeenCalledTimes(1));
    expect(fetchApi.mock.calls[0][0]).toBe("/api/calendar-feeds/events");
    expect(JSON.parse(fetchApi.mock.calls[0][1].body)).toMatchObject({ hide_details: true, include_holidays: false, filter_tags: [] });

    expect(await screen.findByRole("heading", { level: 1, name: "Abo hinzufügen" })).toBeInTheDocument();
    expect(screen.getByRole("progressbar")).toHaveAttribute("aria-valuenow", "2");
    // jsdom ist kein Apple-Gerät: Google vorgewählt, Link öffnet Google Kalender in neuem Tab
    const open = screen.getByRole("link", { name: "Termine in Google Kalender öffnen" });
    expect(open.getAttribute("href")).toMatch(/^https:\/\/calendar\.google\.com\//);
    fireEvent.click(screen.getByRole("radio", { name: "Apple" }));
    expect(screen.getByRole("link", { name: "Termine in Apple Kalender öffnen" }).getAttribute("href")).toMatch(/^webcal:\/\//);
    expect(screen.getByText(/events-token\.ics$/)).toBeInTheDocument();
    fireEvent.click(screen.getByRole("button", { name: "Fertig" }));
    expect(push).toHaveBeenCalledWith("/profile/connections", { scroll: false });
  });
});
