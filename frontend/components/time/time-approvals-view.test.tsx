import { fireEvent, render, screen, waitFor } from "@testing-library/react";
import { beforeEach, describe, expect, it, vi } from "vitest";

import type { TimeEntry } from "@/lib/time/types";

const fetchEntries = vi.fn();
const batch = vi.fn();
vi.mock("@/lib/time/api", async (importOriginal) => ({
  ...(await importOriginal<typeof import("@/lib/time/api")>()),
  fetchEntries: (...args: unknown[]) => fetchEntries(...args),
  batch: (...args: unknown[]) => batch(...args),
}));
vi.mock("@/lib/api/client", async (importOriginal) => ({
  ...(await importOriginal<typeof import("@/lib/api/client")>()),
  browserApiFetch: vi.fn().mockResolvedValue({ budget_minutes: null }),
}));
let locked = false;
vi.mock("@/lib/hooks/use-is-mobile", async (importOriginal) => ({
  ...(await importOriginal<typeof import("@/lib/hooks/use-is-mobile")>()),
  useContentIsMobile: () => false,
}));
vi.mock("@/contexts/toast-context", () => ({ useToast: () => vi.fn() }));
const project = { id: "p1", number: 14, title: "Umbau Musterstrasse 12", status: "active", approvalRequired: true, open: true, leaderId: "lead" };
vi.mock("@/components/time/use-time-base", async (importOriginal) => ({
  ...(await importOriginal<typeof import("@/components/time/use-time-base")>()),
  useTimeBase: () => ({
    projects: [project], activities: [], settings: null, locks: [], loading: false, failed: false, reload: vi.fn(),
    isLocked: () => locked, lockFor: () => undefined,
    projectById: (id: string) => (id === "p1" ? project : undefined), activityById: () => undefined,
  }),
}));

import { TimeApprovalsView } from "./time-approvals-view";

function entry(over: Partial<TimeEntry>): TimeEntry {
  return {
    id: crypto.randomUUID(), person: { id: "anna", name: "Anna Beispiel" }, entered_by_other: false, project: { id: "p1", number: 14, title: "Umbau Musterstrasse 12" },
    activity: { id: "a1", name: "Montage" }, work_date: "2027-03-17", start_time: null, end_time: null, break_minutes: null, minutes: 240,
    rounded_minutes: 240, rounding_unit: 15, billable: true, description: null, status: "submitted", reject_reason: null, submitted_at: null,
    decided_at: null, corrected_at: null, correction_reason: null, rate_rappen: null, can_decide: true, lock_version: 1, ...over,
  };
}

describe("Freigaben nach Mockup", () => {
  beforeEach(() => {
    locked = false;
    fetchEntries.mockReset();
    batch.mockReset().mockResolvedValue({ count: 1 });
  });

  it("Tabelle je Person und Woche: Auffälligkeit als Hinweiszeile, Aktionen im Zeilenmenü, Auswahl mit Stunden", async () => {
    const one = entry({});
    fetchEntries.mockImplementation((query: { status: string[] }) => Promise.resolve(query.status.includes("submitted") ? { items: [one], total: 1 } : { items: [], total: 0 }));
    render(<TimeApprovalsView ownUserId="lead" initialProjectId="p1" />);
    expect(await screen.findByText("Ohne Text")).toHaveClass("time-flag");
    fireEvent.click(screen.getByRole("checkbox", { name: /Eintrag vom 17\.03\.2027/ }));
    expect(screen.getByText("1 gewählt · 4.00 h")).toBeInTheDocument();
    fireEvent.click(screen.getByRole("button", { name: "Weitere Aktionen zum Eintrag vom 17.03.2027" }));
    fireEvent.click(await screen.findByRole("menuitem", { name: "Freigeben" }));
    await waitFor(() => expect(batch).toHaveBeenCalledWith("approve", [one.id]));
  });

  it("gesperrter Monat: Hinweis, keine Auswahl und kein Freigeben", async () => {
    locked = true;
    fetchEntries.mockImplementation((query: { status: string[] }) => Promise.resolve(query.status.includes("submitted") ? { items: [entry({})], total: 1 } : { items: [], total: 0 }));
    render(<TimeApprovalsView ownUserId="lead" initialProjectId="p1" />);
    expect(await screen.findByText("Freigeben und Zurückweisen gehen nicht mehr.")).toBeInTheDocument();
    expect(screen.queryByRole("checkbox", { name: /Eintrag vom/ })).not.toBeInTheDocument();
    expect(screen.queryByRole("button", { name: /Alle freigeben|Freigeben \(/ })).not.toBeInTheDocument();
  });
});
