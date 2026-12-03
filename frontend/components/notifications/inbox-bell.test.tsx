import { act, fireEvent, render, screen, waitFor, within } from "@testing-library/react";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

const api = vi.hoisted(() => vi.fn());
vi.mock("@/lib/api/client", () => ({ browserApiFetch: (url: string, init?: { method?: string; body?: string }) => api(url, init) }));
vi.mock("@/contexts/toast-context", () => ({ useToast: () => vi.fn() }));
vi.mock("next/navigation", () => ({ useRouter: () => ({ push: vi.fn(), replace: vi.fn() }), usePathname: () => "/" }));

import { resetInboxStoreForTests } from "@/lib/inbox/inbox-store";
import type { InboxItem } from "@/types/api";

import { InboxBell } from "./inbox-bell";

function item(overrides: Partial<InboxItem>): InboxItem {
  return {
    id: "i1", category: "todo_new", kind: "todo.assigned", subject_type: "todo", subject_ref: "t-1", title: "Lagerbudget",
    params: {}, count: 1, created_at: new Date().toISOString(), updated_at: new Date().toISOString(), read: false, resolved: false,
    ...overrides,
  };
}

const items = [
  item({}),
  item({ id: "i2", category: "todo_submissions", kind: "todo.submission_done", count: 3, title: "Materialliste", read: true }),
  item({ id: "i3", category: "platform_announcements", kind: "platform.announcement", subject_type: "notice", subject_ref: "n-1", title: "Wartung", params: { message: "Am Sonntag kurz offline." } }),
];

beforeEach(() => {
  resetInboxStoreForTests();
  api.mockReset();
  api.mockImplementation((url: string, init?: { method?: string; body?: string }) => {
    if (url === "/api/inbox/summary") return Promise.resolve({ unread: 2 });
    if (url.startsWith("/api/inbox?")) return Promise.resolve({ items, unread: 2, unread_by_category: { todo_new: 1, platform_announcements: 1 }, has_more: false });
    if (url.endsWith("/read") && init?.method === "POST") {
      const id = url.split("/")[4];
      const body = JSON.parse(init.body ?? "{}");
      return Promise.resolve({ ...items.find((row) => row.id === id), read: body.read });
    }
    if (url === "/api/inbox/read-all") return Promise.resolve({ unread: 0 });
    return Promise.resolve(null);
  });
});

afterEach(() => resetInboxStoreForTests());

describe("InboxBell", () => {
  it("zeigt den Zähler und öffnet per Tastatur, Escape gibt den Fokus an die Glocke zurück", async () => {
    render(<InboxBell />);
    const bell = await screen.findByRole("button", { name: "Benachrichtigungen, 2 ungelesen" });
    expect(bell).toHaveAttribute("aria-haspopup", "dialog");
    bell.focus();
    fireEvent.click(bell);
    const dialog = await screen.findByRole("dialog", { name: "Benachrichtigungen" });
    expect(await within(dialog).findByText("Neue Pendenz: Lagerbudget")).toBeInTheDocument();
    // Bündelung im Text, Mitteilung mit eigenem Titel
    expect(within(dialog).getByText("3 neue Abgaben zu Materialliste")).toBeInTheDocument();
    expect(within(dialog).getByText("Wartung")).toBeInTheDocument();
    // Link zum Subjekt
    expect(within(dialog).getByRole("link", { name: /Lagerbudget/ })).toHaveAttribute("href", "/todos?todo=t-1");
    // Fokus liegt im Panel
    expect(dialog.contains(document.activeElement)).toBe(true);
    await act(async () => {
      fireEvent.keyDown(document.activeElement as Element, { key: "Escape" });
    });
    expect(screen.queryByRole("dialog")).not.toBeInTheDocument();
    expect(bell).toHaveFocus();
  });

  it("markiert einzeln gelesen und alle gelesen", async () => {
    render(<InboxBell />);
    fireEvent.click(await screen.findByRole("button", { name: /Benachrichtigungen/ }));
    const dialog = await screen.findByRole("dialog");
    fireEvent.click(await within(dialog).findByRole("button", { name: "«Neue Pendenz: Lagerbudget» als gelesen markieren" }));
    await waitFor(() => expect(api).toHaveBeenCalledWith("/api/inbox/items/i1/read", expect.objectContaining({ method: "POST", body: JSON.stringify({ read: true }) })));
    fireEvent.click(within(dialog).getByRole("button", { name: "Alle gelesen" }));
    await waitFor(() => expect(api).toHaveBeenCalledWith("/api/inbox/read-all", expect.objectContaining({ method: "POST" })));
  });

  it("hat unten «Alle Benachrichtigungen» als Rahmenknopf und das Zahnrad zu den Einstellungen (Design)", async () => {
    render(<InboxBell />);
    fireEvent.click(await screen.findByRole("button", { name: /Benachrichtigungen/ }));
    const dialog = await screen.findByRole("dialog");
    const all = within(dialog).getByRole("link", { name: "Alle Benachrichtigungen" });
    expect(all).toHaveAttribute("href", "/notifications");
    expect(all).toHaveClass("button-secondary");
    const settings = within(dialog).getByRole("link", { name: "Einstellungen für Benachrichtigungen" });
    expect(settings).toHaveAttribute("href", "/profile/notifications");
    expect(settings).toHaveClass("button-icon");
    // «Alle gelesen» ist der kleine Link im Kopf, kein Text-Button der Varianten
    expect(within(dialog).getByRole("button", { name: "Alle gelesen" })).toHaveClass("inbox-popover-readall");
    // Klick auf das Zahnrad schliesst das Popover
    fireEvent.click(settings);
    await waitFor(() => expect(screen.queryByRole("dialog")).not.toBeInTheDocument());
  });

  it("öffnet eine Mitteilung ohne Ziel im Dialog und markiert sie gelesen", async () => {
    render(<InboxBell />);
    fireEvent.click(await screen.findByRole("button", { name: /Benachrichtigungen/ }));
    const dialog = await screen.findByRole("dialog");
    fireEvent.click(await within(dialog).findByRole("button", { name: /Ungelesen:\s*Wartung/ }));
    expect(await screen.findByText("Am Sonntag kurz offline.")).toBeInTheDocument();
    await waitFor(() => expect(api).toHaveBeenCalledWith("/api/inbox/items/i3/read", expect.objectContaining({ method: "POST" })));
  });
});
