import { fireEvent, render, screen, waitFor } from "@testing-library/react";
import { beforeEach, describe, expect, it, vi } from "vitest";

const api = vi.hoisted(() => ({
  updateCalDavConnection: vi.fn(),
  previewCalDav: vi.fn(),
  previewCalDavEvents: vi.fn(),
  resetCalDavPassword: vi.fn(),
  revokeCalDavConnection: vi.fn(),
}));

vi.mock("@/lib/caldav", async (importOriginal) => ({ ...(await importOriginal<typeof import("@/lib/caldav")>()), ...api }));
vi.mock("@/contexts/toast-context", () => ({ useToast: () => vi.fn() }));
vi.mock("@/contexts/confirm-context", () => ({ useConfirm: () => vi.fn() }));
vi.mock("@/components/security/totp-qr-code", () => ({ TotpQrCode: () => null }));

import { RemindersSection } from "@/components/connections/reminders-section";
import type { CalDavConnection } from "@/lib/caldav";

function connection(overrides: Partial<CalDavConnection> = {}): CalDavConnection {
  return {
    id: "0190c0de-0000-7000-8000-000000000001",
    name: "iPhone",
    list_name: "hocX – Pendenzen (Verein)",
    username: "hocx-abcdefghij",
    todo_scope: "mine",
    filter_tags: [],
    allow_complete: false,
    include_events: false,
    include_todos: true,
    event_list_name: null,
    event_filter_tags: [],
    include_holidays: false,
    write_state: "off",
    status: "active",
    created_at: "2026-11-29T10:00:00Z",
    secret_created_at: "2026-11-29T10:00:00Z",
    last_accessed_at: null,
    last_client: null,
    server_url: "https://app.example/api/caldav/",
    principal_url: "https://app.example/api/caldav/principals/x/",
    list_url: "https://app.example/api/caldav/calendars/x/todos/",
    events_url: null,
    ...overrides,
  };
}

beforeEach(() => {
  vi.clearAllMocks();
  api.previewCalDav.mockResolvedValue({ count: 1 });
  api.previewCalDavEvents.mockResolvedValue({ count: 2 });
});

function renderSection(item: CalDavConnection) {
  render(<RemindersSection initialConnections={[item]} tenantName="Verein" tagOptions={[]} eventTagOptions={["Lager"]} />);
  fireEvent.click(screen.getByRole("button", { name: "Mehr Optionen" }));
}

describe("RemindersSection: Sammlungen je Gerät", () => {
  it("Bestandsgerät (nur Pendenzen) schaltet Termine ein und bekommt den Kalendernamen", async () => {
    api.updateCalDavConnection.mockResolvedValue(connection({ include_events: true, event_list_name: "hocX – Termine (Verein)" }));
    renderSection(connection());
    // Die einzige eingeschaltete Sammlung lässt sich nicht ausschalten
    expect(screen.getByRole("switch", { name: /^Pendenzen/ })).toBeDisabled();
    const events = screen.getByRole("switch", { name: /^Termine/ });
    expect(events).not.toBeChecked();
    fireEvent.click(events);
    await waitFor(() => expect(api.updateCalDavConnection).toHaveBeenCalled());
    expect(api.updateCalDavConnection.mock.calls[0][1]).toMatchObject({
      include_events: true,
      include_todos: true,
      event_list_name: "hocX – Termine (Verein)",
      list_name: "hocX – Pendenzen (Verein)",
    });
    // Danach: Optionen der Termine sichtbar, Pendenzen wieder abschaltbar
    expect(await screen.findByRole("switch", { name: /Ferien & Feiertage/ })).toBeInTheDocument();
    expect(screen.getByRole("switch", { name: /^Pendenzen/ })).not.toBeDisabled();
    expect(screen.getByText("Termine:").parentElement).toHaveTextContent("Termine: alle Tags · nur anschauen");
  });

  it("speichert Ferien & Feiertage mit allen übrigen Optionen", async () => {
    const item = connection({ include_events: true, event_list_name: "hocX – Termine (Verein)", event_filter_tags: ["Lager"] });
    api.updateCalDavConnection.mockResolvedValue({ ...item, include_holidays: true });
    renderSection(item);
    fireEvent.click(screen.getByRole("switch", { name: /Ferien & Feiertage/ }));
    await waitFor(() => expect(api.updateCalDavConnection).toHaveBeenCalled());
    expect(api.updateCalDavConnection.mock.calls[0][1]).toMatchObject({ include_holidays: true, event_filter_tags: ["Lager"], include_events: true });
  });
});
