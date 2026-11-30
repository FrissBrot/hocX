import { fireEvent, render, screen, waitFor } from "@testing-library/react";
import { describe, expect, it, vi } from "vitest";

import type { TaskPackageEventTag, TaskPackageItem } from "@/types/api";
import { TaskPackageItemModal } from "./task-package-item-modal";
import { dueBeforeCreation, eventTagsOf, itemExample, recurrenceLabel } from "./task-package-labels";

const LEAD_LABEL = "erstellen";
const TAGS: TaskPackageEventTag[] = [
  { tag: "Höck", event_count: 18, next_date: "2026-12-11" },
  { tag: "Leitersitzung", event_count: 6, next_date: "2026-12-04" },
];

function item(overrides: Partial<TaskPackageItem> = {}): TaskPackageItem {
  return {
    id: "item-1",
    sort_index: 0,
    task: "Höck vorbereiten",
    reference_link: null,
    tags: [],
    responsible: [],
    recurrence: { type: "events", event_tags: ["Höck"], create_days_before: 14 },
    due_rule: { type: "offset", offset_days: -7 },
    ...overrides,
  };
}

function mount(current: TaskPackageItem | null, eventTags: TaskPackageEventTag[] = TAGS) {
  const onSave = vi.fn().mockResolvedValue(undefined);
  render(
    <TaskPackageItemModal
      open
      item={current}
      packageName="Scharleitung"
      responsibleLists={[]}
      entriesByList={{}}
      participants={[{ id: "p-1", display_name: "Anna" }] as never}
      eventTags={eventTags}
      onClose={() => undefined}
      onSave={onSave}
    />
  );
  return onSave;
}

const save = () => screen.getByRole("button", { name: "Speichern" });

describe("TaskPackageItemModal – mehrere Termin-Tags", () => {
  it("sends all chosen tags and reads the old single-tag format", async () => {
    const onSave = mount(item({ recurrence: { type: "events", event_tag: "Höck", create_days_before: null } }));
    expect(screen.getByText("Höck")).toBeInTheDocument();
    // zweiten Tag per Tastatur hinzufügen (Eingabe + Enter)
    const input = screen.getByPlaceholderText("+ Tag");
    fireEvent.change(input, { target: { value: "Leitersitzung" } });
    fireEvent.keyDown(input, { key: "Enter" });
    expect(screen.getByText("24 Termine haben einen dieser Tags. Einer genügt, jeder Termin zählt einmal.")).toBeInTheDocument();
    fireEvent.click(save());
    await waitFor(() => expect(onSave).toHaveBeenCalledTimes(1));
    expect(onSave.mock.calls[0][0].recurrence).toEqual({ type: "events", event_tags: ["Höck", "Leitersitzung"], create_days_before: null });
  });

  it("blocks saving without a tag («Termin-Tag fehlt»)", () => {
    mount(null);
    fireEvent.change(screen.getByPlaceholderText("z. B. Lagerplatz reservieren"), { target: { value: "Höck vorbereiten" } });
    fireEvent.click(screen.getByLabelText(/Pro Termin/));
    expect(screen.getByRole("alert")).toHaveTextContent("Mindestens ein Termin-Tag nötig.");
    expect(screen.getByText("Zum Speichern fehlt mindestens ein Termin-Tag.")).toBeInTheDocument();
    expect(save()).toBeDisabled();
  });

  it("warns (without blocking) when a chosen tag has no events", () => {
    mount(item({ recurrence: { type: "events", event_tags: ["Höck", "Lager"] } }));
    expect(screen.getByText("Termin-Tag fehlt: «Lager» kommt bei keinem Termin vor.")).toBeInTheDocument();
    expect(save()).toBeEnabled();
  });

  it("shows a real example from the next event", () => {
    mount(item());
    // nächster Termin mit «Höck»: 11.12.2026, 14 Tage Vorlauf, fällig 7 Tage vorher
    expect(screen.getByText(/Beispiel: Höck am 11\.12\.2026 → (erstellt am 27\.11\.2026|schon erstellt), fällig 04\.12\.2026/)).toBeInTheDocument();
  });
});

describe("TaskPackageItemModal – Vorlauf pro Termin", () => {
  it("shows the lead field only for «Pro Termin»", () => {
    mount(item({ recurrence: { type: "once" }, due_rule: { type: "none" } }));
    expect(screen.queryByLabelText(LEAD_LABEL)).not.toBeInTheDocument();
    fireEvent.click(screen.getByLabelText(/Pro Termin/));
    expect(screen.getByLabelText(LEAD_LABEL)).toHaveValue(null);
    fireEvent.click(screen.getByLabelText(/Wöchentlich/));
    expect(screen.queryByLabelText(LEAD_LABEL)).not.toBeInTheDocument();
  });

  it("saves the number of days and null when empty", async () => {
    const onSave = mount(item());
    const field = screen.getByLabelText(LEAD_LABEL);
    expect(field).toHaveValue(14);
    fireEvent.change(field, { target: { value: "10" } });
    fireEvent.click(save());
    await waitFor(() => expect(onSave).toHaveBeenCalledTimes(1));
    expect(onSave.mock.calls[0][0].recurrence).toEqual({ type: "events", event_tags: ["Höck"], create_days_before: 10 });
    fireEvent.change(field, { target: { value: "" } });
    fireEvent.click(save());
    await waitFor(() => expect(onSave).toHaveBeenCalledTimes(2));
    expect(onSave.mock.calls[1][0].recurrence).toEqual({ type: "events", event_tags: ["Höck"], create_days_before: null });
  });

  it("does not send tags or a lead for other recurrences", async () => {
    const onSave = mount(item());
    fireEvent.click(screen.getByLabelText(/Wöchentlich/));
    fireEvent.click(save());
    await waitFor(() => expect(onSave).toHaveBeenCalledTimes(1));
    expect(onSave.mock.calls[0][0].recurrence).toEqual({ type: "weekly", weekday: 0 });
  });

  it("blocks saving for invalid values", () => {
    mount(item());
    const field = screen.getByLabelText(LEAD_LABEL);
    for (const value of ["1.5", "-1", "3651"]) {
      fireEvent.change(field, { target: { value } });
      expect(save()).toBeDisabled();
      expect(field).toHaveAttribute("aria-invalid", "true");
    }
    fireEvent.change(field, { target: { value: "0" } });
    expect(save()).toBeEnabled();
  });

  it("warns (without blocking) when the due date is before the creation date", () => {
    mount(item({ due_rule: { type: "offset", offset_days: -21 } }));
    expect(screen.getByText("schon beim Erstellen überfällig")).toBeInTheDocument();
    expect(save()).toBeEnabled();
    fireEvent.change(screen.getByLabelText(LEAD_LABEL), { target: { value: "21" } });
    expect(screen.queryByText("schon beim Erstellen überfällig")).not.toBeInTheDocument();
  });

  it("offers a fixed date only for «Einmal pro Zyklus»", () => {
    mount(item());
    expect(screen.getByLabelText(/Festes Datum/)).toBeDisabled();
    fireEvent.click(screen.getByLabelText(/^Einmal pro Zyklus/));
    expect(screen.getByLabelText(/Festes Datum/)).toBeEnabled();
  });
});

describe("task package labels", () => {
  const t = (key: string, values?: Record<string, unknown>) => `${key}${values ? JSON.stringify(values) : ""}`;

  it("lists all event tags in the recurrence summary", () => {
    expect(recurrenceLabel({ type: "events", event_tags: ["Höck", "Übung"] }, t)).toBe(
      'recurrenceSummary.events{"tags":"quotedTag{\\"tag\\":\\"Höck\\"}, quotedTag{\\"tag\\":\\"Übung\\"}"}'
    );
    expect(recurrenceLabel({ type: "events", event_tags: [] }, t)).toBe("recurrenceSummary.eventsMissing");
  });

  it("normalises old and new tag formats", () => {
    expect(eventTagsOf({ type: "events", event_tag: " Höck " })).toEqual(["Höck"]);
    expect(eventTagsOf({ type: "events", event_tags: ["Höck", "Höck", " ", "Übung"] })).toEqual(["Höck", "Übung"]);
  });

  it("detects a due date before the creation date", () => {
    const events = { type: "events" as const, event_tags: ["Schar"], create_days_before: 14 };
    expect(dueBeforeCreation(events, { type: "offset", offset_days: -15 })).toBe(true);
    expect(dueBeforeCreation(events, { type: "offset", offset_days: -14 })).toBe(false);
    expect(dueBeforeCreation(events, { type: "none" })).toBe(false);
    expect(dueBeforeCreation({ type: "events", event_tags: ["Schar"] }, { type: "offset", offset_days: -30 })).toBe(false);
  });

  it("builds examples from the cycle and the next occurrence", () => {
    const today = new Date(2026, 10, 30);
    const config = { id: "c", tenant_id: "t", name: "Pfadijahr", reset_month: 8, reset_day: 31 };
    expect(itemExample({ type: "once" }, { type: "fixed", day: 30, month: 9 }, { cycle: { config, year: 2026, label: "2026/27" }, eventTags: [], today }, t)).toBe(
      'example.once{"cycle":"2026/27","date":"01.09.2026","hasDue":"yes","due":"30.09.2026"}'
    );
    expect(itemExample({ type: "monthly", day_of_month: 1 }, { type: "none" }, { cycle: null, eventTags: [], today }, t)).toBe(
      'example.recurring{"date":"01.12.2026","hasDue":"no","due":""}'
    );
    expect(itemExample({ type: "events", event_tags: ["X"] }, { type: "none" }, { cycle: null, eventTags: [], today }, t)).toBeNull();
  });
});
