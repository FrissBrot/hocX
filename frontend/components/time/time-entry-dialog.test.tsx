import { fireEvent, render, screen, waitFor } from "@testing-library/react";
import { beforeEach, describe, expect, it, vi } from "vitest";

const createEntry = vi.fn();
const updateEntry = vi.fn();
const batch = vi.fn();
vi.mock("@/lib/time/api", async (importOriginal) => ({
  ...(await importOriginal<typeof import("@/lib/time/api")>()),
  createEntry: (...args: unknown[]) => createEntry(...args),
  updateEntry: (...args: unknown[]) => updateEntry(...args),
  deleteEntry: vi.fn(),
  batch: (...args: unknown[]) => batch(...args),
}));
vi.mock("@/contexts/toast-context", () => ({ useToast: () => vi.fn() }));
vi.mock("@/contexts/confirm-context", () => ({ useConfirm: () => vi.fn().mockResolvedValue(true) }));
vi.mock("@/lib/hooks/use-is-mobile", async (importOriginal) => ({
  ...(await importOriginal<typeof import("@/lib/hooks/use-is-mobile")>()),
  useContentIsMobile: () => false,
}));

import type { TimeBase } from "./use-time-base";
import { TimeEntryDialog } from "./time-entry-dialog";
import type { TimeEntry } from "@/lib/time/types";

const project = { id: "p1", number: 14, title: "Umbau Musterstrasse 12", status: "active", approvalRequired: true, open: true, leaderId: "lead" };
const activity = { id: "a1", name: "Montage", billable_default: false, rate_rappen: null, sort_index: 0, archived_at: null, lock_version: 1 };

function base(locked = false): TimeBase {
  return {
    projects: [project], activities: [activity], settings: { rounding_unit: 15, lock_version: 1 }, locks: [], loading: false, failed: false,
    reload: vi.fn(), isLocked: () => locked, lockFor: () => undefined, projectById: (id) => (id === "p1" ? project : undefined), activityById: (id) => (id === "a1" ? activity : undefined),
  };
}

const entry: TimeEntry = {
  id: "e1", person: { id: "me", name: "Timo Weber" }, entered_by_other: false, project: { id: "p1", number: 14, title: "Umbau Musterstrasse 12" },
  activity: { id: "a1", name: "Montage" }, work_date: "2027-03-16", start_time: null, end_time: null, break_minutes: null, minutes: 20,
  rounded_minutes: 15, rounding_unit: 15, billable: true, description: "Wand", status: "approved", reject_reason: null, submitted_at: null,
  decided_at: null, corrected_at: null, correction_reason: null, rate_rappen: null, lock_version: 3,
};

describe("TimeEntryDialog", () => {
  beforeEach(() => {
    createEntry.mockReset().mockResolvedValue({});
    batch.mockReset().mockResolvedValue({ count: 1 });
  });

  it("speichert erst mit Tätigkeit und gültiger Dauer, Schnelltaste setzt die Dauer, verrechenbar folgt der Tätigkeit", async () => {
    const onChanged = vi.fn();
    const onClose = vi.fn();
    render(<TimeEntryDialog base={base()} entry={null} preset={{ projectId: "p1", workDate: "2027-03-16" }} canTrack ownUserId="me" onClose={onClose} onChanged={onChanged} />);
    const save = screen.getByRole("button", { name: "Speichern" });
    expect(save).toBeDisabled();
    fireEvent.click(screen.getByRole("button", { name: "Montage" }));
    expect(screen.getByRole("switch", { name: "Verrechenbar" })).not.toBeChecked();
    fireEvent.change(screen.getByLabelText(/^Dauer/, { selector: "input" }), { target: { value: "abc" } });
    expect(save).toBeDisabled();
    fireEvent.click(screen.getByRole("button", { name: "1:00" }));
    fireEvent.click(screen.getByRole("button", { name: "15 Minuten mehr" }));
    expect(screen.getByText("Dauer: 1.25 h (1:15)")).toBeInTheDocument();
    fireEvent.click(save);
    await waitFor(() => expect(createEntry).toHaveBeenCalled());
    expect(createEntry.mock.calls[0][0]).toMatchObject({ project_id: "p1", activity_id: "a1", work_date: "2027-03-16", minutes: 75, billable: false, start_time: null });
    expect(onChanged).toHaveBeenCalled();
    expect(onClose).toHaveBeenCalled();
  });

  it("von/bis mit Pause schickt die Uhrzeiten statt Minuten", async () => {
    render(<TimeEntryDialog base={base()} entry={null} preset={{ projectId: "p1", activityId: "a1", workDate: "2027-03-16" }} canTrack ownUserId="me" onClose={vi.fn()} onChanged={vi.fn()} />);
    fireEvent.click(screen.getByRole("radio", { name: "Von/bis" }));
    const [from, to] = screen.getAllByPlaceholderText("hh:mm");
    fireEvent.change(from, { target: { value: "08:00" } });
    fireEvent.blur(from);
    fireEvent.change(to, { target: { value: "12:00" } });
    fireEvent.blur(to);
    fireEvent.change(screen.getByLabelText("Pause (Minuten)"), { target: { value: "30" } });
    expect(screen.getByText("Dauer: 3.50 h (3:30)")).toBeInTheDocument();
    fireEvent.click(screen.getByRole("button", { name: "Speichern" }));
    await waitFor(() => expect(createEntry).toHaveBeenCalled());
    expect(createEntry.mock.calls[0][0]).toMatchObject({ start_time: "08:00", end_time: "12:00", break_minutes: 30 });
    expect(createEntry.mock.calls[0][0].minutes).toBeUndefined();
  });

  it("freigegebener Eintrag ist nur lesbar und erklärt warum", () => {
    render(<TimeEntryDialog base={base()} entry={entry} canTrack ownUserId="me" onClose={vi.fn()} onChanged={vi.fn()} />);
    expect(screen.getByText(/Freigegeben – der Eintrag ist unveränderlich/)).toBeInTheDocument();
    expect(screen.queryByRole("button", { name: "Speichern" })).not.toBeInTheDocument();
    expect(screen.queryByRole("button", { name: "Löschen" })).not.toBeInTheDocument();
  });

  it("eingereichter Eintrag lässt sich zurückziehen", async () => {
    render(<TimeEntryDialog base={base()} entry={{ ...entry, status: "submitted" }} canTrack ownUserId="me" onClose={vi.fn()} onChanged={vi.fn()} />);
    fireEvent.click(screen.getByRole("button", { name: "Zurückziehen" }));
    await waitFor(() => expect(batch).toHaveBeenCalledWith("withdraw", ["e1"]));
  });

  it("im gesperrten Monat nur lesen", () => {
    render(<TimeEntryDialog base={base(true)} entry={{ ...entry, status: "draft" }} canTrack ownUserId="me" onClose={vi.fn()} onChanged={vi.fn()} />);
    expect(screen.getByText("Dieser Monat ist gesperrt. Der Eintrag lässt sich nur ansehen.")).toBeInTheDocument();
    expect(screen.queryByRole("button", { name: "Speichern" })).not.toBeInTheDocument();
  });
});
