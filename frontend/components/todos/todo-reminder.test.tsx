import { cleanup, fireEvent, render, screen, waitFor, within } from "@testing-library/react";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

import type { TodoReminderStatus } from "@/types/api";

// «Erinnern» im Pendenz-Popup (1.18, Design «Pendenz Erinnern»): Popover mit Personen, Kanälen und
// fester Nachricht; senden an die gewählten Personen; «Heute erinnert», solange alle gesperrt sind.

const api = vi.hoisted(() => vi.fn());
const toast = vi.hoisted(() => vi.fn());
vi.mock("@/lib/api/client", () => ({
  browserApiFetch: (url: string, init?: unknown) => api(url, init),
  ApiError: class ApiError extends Error { detail: unknown; constructor(detail: unknown) { super("api"); this.detail = detail; } },
}));
vi.mock("@/contexts/toast-context", () => ({ useToast: () => toast }));
import { TodoReminderControl } from "./todo-reminder";

const lukas = { participant_id: "p-lukas", name: "Lukas Weber", is_self: false, channels: ["email", "app"], last_reminded_at: null, available: true, retry_at: null };
const me = { participant_id: "p-timo", name: "Timo Weber", is_self: true, channels: [], last_reminded_at: null, available: false, retry_at: null };
const fresh: TodoReminderStatus = { released: true, recipients: [lukas, me], last_reminded_at: null, last_reminded_by: null, last_reminded_by_self: false, last_reminded_names: [] };

function mount() {
  render(<TodoReminderControl todoId="t1" task="Arbeitsweekend Hütte reservieren" dueDate="2026-10-30" overdue statusText={<small>Überfällig</small>} />);
}

beforeEach(() => vi.clearAllMocks());
afterEach(cleanup);

describe("TodoReminderControl", () => {
  it("zeigt Personen mit Kanälen, sich selbst gesperrt, und die feste Nachricht", async () => {
    api.mockResolvedValue(fresh);
    mount();
    const trigger = await screen.findByRole("button", { name: "Erinnern" });
    await waitFor(() => expect(trigger).not.toBeDisabled());
    fireEvent.click(trigger);
    const dialog = await screen.findByRole("dialog", { name: "Erinnerung senden" });
    expect(within(dialog).getByRole("checkbox", { name: /Lukas Weber/ })).toBeChecked();
    expect(within(dialog).getByText("E-Mail, App")).toBeInTheDocument();
    expect(within(dialog).getByRole("checkbox", { name: /Timo Weber \(du\)/ })).toBeDisabled();
    expect(dialog).toHaveTextContent("Erinnerung: «Arbeitsweekend Hütte reservieren» war am 30.10.2026 fällig. Bitte erledigen oder melden.");
    expect(within(dialog).getByRole("button", { name: "An 1 Person senden" })).toBeEnabled();
  });

  it("sendet nur an die gewählten Personen und meldet den Namen", async () => {
    api.mockImplementation((url: string, init?: { method?: string }) =>
      Promise.resolve(init?.method === "POST" ? { reminded: 1, too_soon: 0, limited: 0, retry_at: null, todo: null } : fresh));
    mount();
    const trigger = await screen.findByRole("button", { name: "Erinnern" });
    await waitFor(() => expect(trigger).not.toBeDisabled());
    fireEvent.click(trigger);
    const dialog = await screen.findByRole("dialog", { name: "Erinnerung senden" });
    fireEvent.click(within(dialog).getByRole("button", { name: "An 1 Person senden" }));
    await waitFor(() => expect(toast).toHaveBeenCalledWith("Erinnerung an Lukas Weber gesendet.", "success"));
    const post = api.mock.calls.find(([, init]) => (init as { method?: string } | undefined)?.method === "POST");
    expect(post?.[0]).toBe("/api/protocol-todos/t1/remind");
    expect(JSON.parse((post?.[1] as { body: string }).body)).toEqual({ participant_ids: ["p-lukas"] });
  });

  it("ist gesperrt, solange alle schon erinnert sind, und sagt, wann es wieder geht", async () => {
    const now = new Date();
    const retry = new Date(now.getTime() + 20 * 3600 * 1000).toISOString();
    api.mockResolvedValue({
      ...fresh,
      recipients: [{ ...lukas, available: false, last_reminded_at: now.toISOString(), retry_at: retry }, me],
      last_reminded_at: now.toISOString(), last_reminded_by: "Timo Weber", last_reminded_by_self: true, last_reminded_names: ["Lukas Weber"],
    });
    mount();
    const trigger = await screen.findByRole("button", { name: "Heute erinnert" });
    expect(trigger).toBeDisabled();
    expect(screen.getByText(/von dir erinnert · .*wieder möglich/)).toBeInTheDocument();
  });

  it("zeigt den Tag der letzten Erinnerung als Schweizer Kalendertag (00:30 Uhr ist nicht der Vortag)", async () => {
    // 23:30 UTC am 10.12. = 00:30 Uhr am 11.12. in der Schweiz
    api.mockResolvedValue({ ...fresh, last_reminded_at: "2026-12-10T23:30:00+00:00", last_reminded_by: "Timo Weber", last_reminded_names: ["Lukas Weber"] });
    mount();
    expect(await screen.findByText("Zuletzt erinnert am 11.12.2026")).toBeInTheDocument();
  });
});
