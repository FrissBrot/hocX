import { fireEvent, render, screen, waitFor, within } from "@testing-library/react";
import { beforeEach, describe, expect, it, vi } from "vitest";

const apiFetch = vi.hoisted(() => vi.fn());
const showToast = vi.hoisted(() => vi.fn());
const confirm = vi.hoisted(() => vi.fn());

vi.mock("@/lib/api/client", async (importOriginal) => ({ ...(await importOriginal<typeof import("@/lib/api/client")>()), browserApiFetch: apiFetch }));
vi.mock("@/contexts/toast-context", () => ({ useToast: () => showToast }));
vi.mock("@/contexts/confirm-context", () => ({ useConfirm: () => confirm }));
vi.mock("@/components/security/totp-qr-code", () => ({ TotpQrCode: () => <img alt="" /> }));

import { ConnectionsView } from "@/components/connections/connections-view";
import type { CalDavConnection } from "@/lib/caldav";
import type { ClaudeAccessMe } from "@/lib/claude-access/types";
import type { CalendarFeed } from "@/types/api";

const READ = ["meetings.read"];

function feed(overrides: Partial<CalendarFeed> = {}): CalendarFeed {
  return {
    kind: "todos",
    calendar_name: "hocX – Pendenzen (Verein)",
    path: "/api/public/calendar/abc.ics",
    todo_scope: "mine",
    include_completed: false,
    hide_details: true,
    filter_tags: ["Vorstand"],
    include_holidays: false,
    created_at: "2026-11-01T10:00:00Z",
    token_created_at: "2026-11-01T10:00:00Z",
    last_accessed_at: "2026-11-29T08:00:00Z",
    status: "active",
    ...overrides,
  };
}

function device(overrides: Partial<CalDavConnection> = {}): CalDavConnection {
  return {
    id: "d1",
    name: "iPhone",
    list_name: "hocX – Pendenzen (Verein)",
    username: "hocx-abcdefghij",
    todo_scope: "all",
    filter_tags: [],
    allow_complete: true,
    include_events: true,
    include_todos: true,
    event_list_name: "hocX – Termine (Verein)",
    event_filter_tags: [],
    include_holidays: true,
    write_state: "on",
    status: "active",
    created_at: "2026-11-29T10:00:00Z",
    secret_created_at: "2026-11-29T10:00:00Z",
    last_accessed_at: null,
    last_client: null,
    server_url: "https://app.example/api/caldav/",
    principal_url: "https://app.example/api/caldav/principals/d1/",
    list_url: "https://app.example/api/caldav/calendars/d1/todos/",
    events_url: "https://app.example/api/caldav/calendars/d1/events/",
    ...overrides,
  };
}

const CLAUDE_OFF: ClaudeAccessMe = {
  available: false,
  reason: "tenant_disabled",
  connector_url: null,
  areas_allowed: [],
  allow_photo_originals: false,
  max_expiry_days: 365,
  default_expiry_days: 90,
  force_name_masking: false,
  max_connections: 3,
  connection_count: 0,
  available_areas: [],
  limits: { calls_per_minute: 60, calls_per_day: 1000, images_per_day: 300, originals_per_day: 30, text_chars_per_day: 20_000_000 },
};

describe("Mein Profil › Verbindungen", () => {
  beforeEach(() => {
    apiFetch.mockReset();
    showToast.mockReset();
    confirm.mockReset();
  });

  it("zeigt eingerichtete Arten als Block mit Daten und letztem Abruf, die übrigen als Zeile mit «Einrichten»", () => {
    render(
      <ConnectionsView
        initialFeeds={[feed()]}
        permissions={READ}
        tenantName="Verein"
        caldavConnections={[device()]}
        claude={{ me: CLAUDE_OFF, connections: [] }}
      />,
    );
    const calendar = screen.getByRole("region", { name: "Weitere Möglichkeiten: Kalender-Abo" });
    const todos = within(calendar).getByRole("listitem", { name: "Pendenzen" });
    expect(todos).toHaveTextContent("Nur meine Pendenzen · nur offene · Tags: Vorstand · nur Titel und Datum");
    expect(todos).toHaveTextContent(/Zuletzt abgerufen/);
    // Termine-Abo fehlt: Zeile im Block, Einrichtung zugeklappt
    const events = within(calendar).getByRole("listitem", { name: "Termine" });
    expect(within(events).getByRole("button", { name: "Einrichten" })).toHaveAttribute("aria-expanded", "false");

    // Gerät für Apple Erinnerungen: Daten inkl. Abhaken
    expect(screen.getByText("iPhone")).toBeInTheDocument();
    expect(screen.getByText(/Alle Pendenzen, die ich sehe · alle Tags · Abhaken erlaubt/)).toBeInTheDocument();
    // 1.10: dasselbe Gerät zeigt auch die Termine (nur lesend)
    expect(screen.getByText(/alle Tags · mit Ferien & Feiertagen · nur anschauen/)).toBeInTheDocument();
    // Gerät zuerst, Kalender-Abo als «Weitere Möglichkeiten» danach
    const order = [...document.querySelectorAll(".connections-kind")].map((element) => element.id);
    expect(order.indexOf("connections-reminders")).toBeLessThan(order.indexOf("connections-calendar"));

    // Claude nicht freigegeben: kurze Zeile mit Grund, kein «Einrichten»
    const claudeLine = document.getElementById("connections-claude")!;
    expect(claudeLine).toHaveTextContent(/nicht eingeschaltet|nicht freigeschaltet|Verein/);
    expect(within(claudeLine).queryByRole("button")).toBeNull();
  });

  it("öffnet über «Einrichten» den Block mit offener Einrichtung und Fokus auf dem Block", async () => {
    render(<ConnectionsView initialFeeds={[]} permissions={READ} tenantName="Verein" caldavConnections={null} />);
    expect(screen.queryByRole("region", { name: "Weitere Möglichkeiten: Kalender-Abo" })).toBeNull();
    const line = document.getElementById("connections-calendar")!;
    fireEvent.click(within(line).getByRole("button", { name: "Einrichten" }));

    const calendar = await screen.findByRole("region", { name: "Weitere Möglichkeiten: Kalender-Abo" });
    await waitFor(() => expect(within(calendar).getByRole("heading", { name: "Weitere Möglichkeiten: Kalender-Abo" })).toHaveFocus());
    expect(within(calendar).getAllByRole("button", { name: "Einrichtung ausblenden" })).toHaveLength(2);
    expect(within(calendar).getAllByRole("button", { name: "Abo erstellen" })[0]).toBeVisible();
  });

  it("widerruft ein Kalender-Abo nach Rückfrage und erzeugt eine neue URL", async () => {
    confirm.mockResolvedValue(true);
    apiFetch.mockImplementation((url: string, init?: { method?: string }) => {
      if (init?.method === "DELETE") return Promise.resolve(null);
      if (url.endsWith("/regenerate")) return Promise.resolve(feed({ path: "/api/public/calendar/neu.ics", last_accessed_at: null }));
      return Promise.resolve({ count: 0 });
    });
    render(<ConnectionsView initialFeeds={[feed()]} permissions={READ} tenantName="Verein" />);
    const todos = screen.getByRole("listitem", { name: "Pendenzen" });

    fireEvent.click(within(todos).getByRole("button", { name: "Neue URL" }));
    await waitFor(() => expect(apiFetch).toHaveBeenCalledWith("/api/calendar-feeds/todos/regenerate", { method: "POST" }));
    // neue Adresse gleich sichtbar (muss neu abonniert werden)
    await waitFor(() => expect(within(todos).getByRole("button", { name: "Einstellungen ausblenden" })).toHaveAttribute("aria-expanded", "true"));

    fireEvent.click(within(todos).getByRole("button", { name: "Widerrufen" }));
    await waitFor(() => expect(apiFetch).toHaveBeenCalledWith("/api/calendar-feeds/todos", { method: "DELETE" }));
    expect(confirm).toHaveBeenCalledWith(expect.objectContaining({ tone: "danger" }));
    expect(await within(todos).findByText("Nicht eingerichtet")).toBeInTheDocument();
  });

  it("ohne Leserecht und ohne Claude: Hinweis statt leerer Seite", () => {
    render(<ConnectionsView initialFeeds={[]} permissions={[]} tenantName="Verein" />);
    expect(screen.getByText(/keine Verbindungen/)).toBeInTheDocument();
  });

  it("«Weitere Möglichkeiten» im Assistenten öffnet das Kalender-Abo", async () => {
    render(<ConnectionsView initialFeeds={[]} permissions={READ} tenantName="Verein" caldavConnections={[]} />);
    fireEvent.click(within(document.getElementById("connections-reminders")!).getByRole("button", { name: "Einrichten" }));
    const dialog = await screen.findByRole("dialog");
    fireEvent.click(within(dialog).getByRole("button", { name: "Abo-Link einrichten" }));
    const calendar = await screen.findByRole("region", { name: "Weitere Möglichkeiten: Kalender-Abo" });
    await waitFor(() => expect(within(calendar).getByRole("heading", { name: "Weitere Möglichkeiten: Kalender-Abo" })).toHaveFocus());
    expect(screen.queryByRole("dialog")).toBeNull();
  });
});
