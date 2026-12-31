import { render, screen, waitFor } from "@testing-library/react";
import { beforeEach, describe, expect, it, vi } from "vitest";

import type { TimeEntry, TimeLock } from "@/lib/time/types";
import { localToday } from "@/lib/time/duration";

const fetchEntries = vi.fn();
vi.mock("@/lib/time/api", async (importOriginal) => ({
  ...(await importOriginal<typeof import("@/lib/time/api")>()),
  fetchEntries: (...args: unknown[]) => fetchEntries(...args),
  batch: vi.fn(),
  createEntry: vi.fn(),
  deleteEntry: vi.fn(),
}));
let mobile = false;
let lock: TimeLock | undefined;
vi.mock("@/lib/hooks/use-is-mobile", async (importOriginal) => ({
  ...(await importOriginal<typeof import("@/lib/hooks/use-is-mobile")>()),
  useContentIsMobile: () => mobile,
}));
vi.mock("@/components/mobile/mobile-ui", () => ({ MobileFab: () => null }));
vi.mock("@/components/time/time-suggestions", () => ({ TimeSuggestions: () => null }));
vi.mock("@/contexts/toast-context", () => ({ useToast: () => vi.fn() }));
vi.mock("@/contexts/confirm-context", () => ({ useConfirm: () => vi.fn().mockResolvedValue(true) }));
const project = { id: "p1", number: 14, title: "Umbau Musterstrasse 12", status: "active", approvalRequired: true, open: true, leaderId: "lead" };
const activity = { id: "a1", name: "Montage", billable_default: true, rate_rappen: null, sort_index: 0, archived_at: null, lock_version: 1 };
vi.mock("@/components/time/use-time-base", async (importOriginal) => ({
  ...(await importOriginal<typeof import("@/components/time/use-time-base")>()),
  useTimeBase: () => ({
    projects: [project], activities: [activity], settings: { rounding_unit: 15, text_required: false, week_reminder: true, lock_version: 1 },
    locks: lock ? [lock] : [], loading: false, failed: false, reload: vi.fn(),
    isLocked: () => Boolean(lock), lockFor: () => lock,
    projectById: (id: string) => (id === "p1" ? project : undefined), activityById: (id: string) => (id === "a1" ? activity : undefined),
  }),
}));

import { MyTimeView } from "./my-time-view";

function entry(over: Partial<TimeEntry>): TimeEntry {
  return {
    id: crypto.randomUUID(), person: { id: "me", name: "Timo Weber" }, entered_by_other: false, project: { id: "p1", number: 14, title: "Umbau Musterstrasse 12" },
    activity: { id: "a1", name: "Montage" }, work_date: localToday(), start_time: null, end_time: null, break_minutes: null, minutes: 150,
    rounded_minutes: 150, rounding_unit: 15, billable: true, description: "Fensterrahmen gesetzt", status: "draft", reject_reason: null, submitted_at: null,
    decided_at: null, corrected_at: null, correction_reason: null, rate_rappen: null, lock_version: 1, ...over,
  };
}

function load(items: TimeEntry[]) {
  fetchEntries.mockImplementation((query: { dateFrom: string }) => Promise.resolve(query.dateFrom > localToday() || items.some((e) => e.work_date >= query.dateFrom) ? { items, total: items.length } : { items: [], total: 0 }));
}

describe("«Meine Zeit» nach Mockup", () => {
  beforeEach(() => {
    mobile = false;
    lock = undefined;
    fetchEntries.mockReset();
  });

  it("Wochenblatt: Zurückgewiesenes mit Grund im Banner, «Nochmals einreichen», Zellen ohne überflüssige Nullen", async () => {
    load([entry({ status: "rejected", reject_reason: "Bitte Pause abziehen." })]);
    render(<MyTimeView ownUserId="me" canTrack proxyPeople={[]} />);
    expect(await screen.findByText("1 Eintrag zurückgewiesen")).toBeInTheDocument();
    expect(screen.getByText(/Montage: «Bitte Pause abziehen\.»/)).toBeInTheDocument();
    expect(screen.getByRole("button", { name: "Zum ersten Eintrag" })).toBeInTheDocument();
    expect(screen.getByRole("button", { name: "Nochmals einreichen" })).toBeInTheDocument();
    expect(screen.getByRole("button", { name: /Umbau Musterstrasse 12 Montage.*2\.50 h, Zurückgewiesen/ })).toHaveTextContent("2.5");
  });

  it("leere Woche: Titel, Text und «Zeile hinzufügen» als Hauptaktion, ohne «Woche einreichen»", async () => {
    load([]);
    render(<MyTimeView ownUserId="me" canTrack proxyPeople={[]} />);
    expect(await screen.findByRole("heading", { name: "Noch keine Zeit in dieser Woche" })).toBeInTheDocument();
    expect(screen.getByRole("button", { name: "Zeile hinzufügen" })).toHaveClass("button-primary");
    expect(screen.queryByRole("button", { name: /Woche einreichen/ })).not.toBeInTheDocument();
  });

  it("alles eingereicht: «Zurückziehen» statt «Woche einreichen»", async () => {
    load([entry({ status: "submitted" })]);
    render(<MyTimeView ownUserId="me" canTrack proxyPeople={[]} />);
    expect(await screen.findByRole("button", { name: "Zurückziehen" })).toBeInTheDocument();
    expect(screen.queryByRole("button", { name: /Woche einreichen/ })).not.toBeInTheDocument();
  });

  it("gesperrter Monat nennt Datum und Person", async () => {
    lock = { month: `${localToday().slice(0, 7)}-01`, locked_at: "2027-04-05T08:00:00Z", locked_by: "Timo Weber" };
    load([entry({ status: "approved" })]);
    render(<MyTimeView ownUserId="me" canTrack proxyPeople={[]} />);
    await waitFor(() => expect(screen.getAllByText(/ist gesperrt/).length).toBeGreaterThan(0));
    expect(screen.getAllByText("Gesperrt am 05.04.2027 von Timo Weber. Du kannst alles ansehen.").length).toBeGreaterThan(0);
  });

  it("Handy: Tagessumme und leerer Tag mit eigenem Titel", async () => {
    mobile = true;
    load([]);
    render(<MyTimeView ownUserId="me" canTrack proxyPeople={[]} />);
    expect(await screen.findByRole("heading", { name: "Noch nichts erfasst" })).toBeInTheDocument();
    expect(screen.getByText("Tagessumme")).toBeInTheDocument();
  });
});
