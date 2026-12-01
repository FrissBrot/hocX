import { fireEvent, render, screen, waitFor } from "@testing-library/react";
import { beforeEach, describe, expect, it, vi } from "vitest";
import type { TaskPackage } from "@/types/api";
const api = vi.hoisted(() => vi.fn());
const toast = vi.hoisted(() => vi.fn());
vi.mock("@/lib/api/client", () => ({
  browserApiFetch: api,
  ApiError: class ApiError extends Error { constructor(message: string, public kind?: string, public status?: number, public detail?: unknown) { super(message); } },
}));
vi.mock("@/contexts/toast-context", () => ({ useToast: () => toast }));
vi.mock("@/contexts/confirm-context", () => ({ useConfirm: () => vi.fn().mockResolvedValue(true) }));
import { TaskPackageManager } from "./task-package-manager";
import { currentCycleYear, dueRuleLabel } from "./task-package-labels";

const pkg: TaskPackage = {
  id: "pkg-1",
  name: "Sommerlager",
  description: null,
  is_active: true,
  cycles: [{ id: "pc-1", cycle_config_id: "cy-1", cycle_config_name: "Scharjahr", start_cycle_year: 2026, current_cycle_year: 2026, current_cycle_label: "2026/2027" }],
  items: [
    {
      id: "item-1",
      sort_index: 0,
      task: "Lagerplatz reservieren",
      reference_link: null,
      tags: [],
      responsible: [{ list_definition_id: "list-1", list_entry_id: "entry-1" }],
      recurrence: { type: "once" },
      due_rule: { type: "fixed", day: 31, month: 3 },
    },
  ],
  open_todo_count: 1,
  todo_count: 1,
  created_at: "2026-10-12T00:00:00Z",
  updated_at: "2026-10-12T00:00:00Z",
};

function mount(packages: TaskPackage[] = [pkg], readOnly = false, eventTags = [{ tag: "Höck", event_count: 3, next_date: "2026-12-11" }]) {
  render(
    <TaskPackageManager
      readOnly={readOnly}
      initialPackages={packages}
      cycleConfigs={[{ id: "cy-1", tenant_id: "t", name: "Scharjahr", reset_month: 7, reset_day: 31 }]}
      responsibleLists={[
        {
          id: "list-1", tenant_id: "t", name: "Ämtliliste", description: null, columns: [{ id: "c-amt", title: "Ämtli", value_type: "text", sort_index: 10 }, { id: "c-pers", title: "Personen", value_type: "participants", sort_index: 20 }],
          label_column_id: "c-amt", responsible_column_id: "c-pers", is_active: true, content_version: 1, created_at: "", updated_at: "",
        },
      ]}
      entriesByList={{
        "list-1": [{ id: "entry-1", list_definition_id: "list-1", sort_index: 0, values: { "c-amt": { text_value: "Lagerleitung" }, "c-pers": { participant_ids: ["p-1", "p-2"] } }, created_at: "", updated_at: "" }],
      }}
      participants={[
        { id: "p-1", display_name: "Anna" },
        { id: "p-2", display_name: "Ben" },
      ] as never}
      eventTags={eventTags}
    />
  );
}

beforeEach(() => vi.clearAllMocks());

const IMPACT = { all: { deleted: 1, kept: 0 }, future: { deleted: 0, kept: 1 }, none: { deleted: 0, kept: 1 } };
const NO_TODOS = { all: { deleted: 0, kept: 0 }, future: { deleted: 0, kept: 0 }, none: { deleted: 0, kept: 0 } };

function openDelete() {
  fireEvent.click(screen.getByRole("button", { name: /Aktionen für Sommerlager/ }));
  fireEvent.click(screen.getByRole("menuitem", { name: "Löschen" }));
}

describe("TaskPackageManager", () => {
  it("shows the aemtli with its current people and the package stats", () => {
    mount();
    expect(screen.getByText("Lagerleitung (Anna, Ben)")).toBeInTheDocument();
    expect(screen.getByText("Liste «Ämtliliste»")).toBeInTheDocument();
    expect(screen.getByText("1 offen von 1 Pendenz")).toBeInTheDocument();
    expect(screen.getByText("Scharjahr")).toBeInTheDocument();
  });

  it("asks what happens to existing tasks before deleting a package, with real counts", async () => {
    api.mockImplementation((path: string) => Promise.resolve(path.includes("removal-impact") ? IMPACT : { deleted: 0, kept: 1 }));
    mount();
    openDelete();
    await waitFor(() => expect(api).toHaveBeenCalledWith("/api/task-packages/pkg-1/removal-impact"));
    expect(await screen.findByText("0 löschen · 1 behalten")).toBeInTheDocument();
    fireEvent.click(screen.getByLabelText(/Alle Aufgaben löschen/));
    expect(screen.getByText("1 löschen · 0 behalten")).toBeInTheDocument();
    fireEvent.click(screen.getByLabelText(/Keine Aufgaben löschen/));
    fireEvent.click(screen.getByRole("button", { name: "Paket löschen" }));
    await waitFor(() => expect(api).toHaveBeenCalledWith("/api/task-packages/pkg-1?todos=none", { method: "DELETE" }));
    await waitFor(() => expect(screen.queryByText("Lagerplatz reservieren")).not.toBeInTheDocument());
  });

  it("deletes a package without to-dos without asking for a mode", async () => {
    api.mockImplementation((path: string) => Promise.resolve(path.includes("removal-impact") ? NO_TODOS : { deleted: 0, kept: 0 }));
    mount();
    openDelete();
    expect(await screen.findByText(/Es wurden noch keine Pendenzen daraus erzeugt/)).toBeInTheDocument();
    expect(screen.queryByLabelText(/Alle Aufgaben löschen/)).not.toBeInTheDocument();
    fireEvent.click(screen.getByRole("button", { name: "Paket löschen" }));
    await waitFor(() => expect(api).toHaveBeenCalledWith("/api/task-packages/pkg-1?todos=none", { method: "DELETE" }));
  });

  it("translates backend error codes instead of showing the German detail", async () => {
    const { ApiError } = await import("@/lib/api/client");
    api.mockImplementation((path: string) =>
      path.includes("removal-impact")
        ? Promise.resolve(IMPACT)
        : Promise.reject(new ApiError("Aufgabenpaket konnte nicht gelöscht werden", "validation", 400, { code: "delete_failed", message: "x" }))
    );
    mount();
    openDelete();
    fireEvent.click(await screen.findByLabelText(/Keine Aufgaben löschen/));
    fireEvent.click(screen.getByRole("button", { name: "Paket löschen" }));
    await waitFor(() => expect(toast).toHaveBeenCalledWith("Das Aufgabenpaket konnte nicht gelöscht werden.", "error"));
  });

  it("shows a taken name inside the dialog instead of a toast", async () => {
    const { ApiError } = await import("@/lib/api/client");
    api.mockRejectedValue(new ApiError("x", "conflict", 409, { code: "name_taken", message: "x" }));
    mount();
    fireEvent.click(screen.getByRole("button", { name: "Neues Paket" }));
    fireEvent.change(screen.getByLabelText("Name"), { target: { value: "Sommerlager" } });
    fireEvent.click(screen.getByRole("button", { name: "Erstellen" }));
    expect(await screen.findByText("Ein Aufgabenpaket mit diesem Namen existiert bereits.")).toBeInTheDocument();
    expect(toast).not.toHaveBeenCalled();
  });

  it("duplicates a package with a free copy name", async () => {
    api.mockResolvedValue({ ...pkg, id: "pkg-2", name: "Sommerlager (Kopie)", cycles: [] });
    mount();
    fireEvent.click(screen.getByRole("button", { name: /Aktionen für Sommerlager/ }));
    fireEvent.click(screen.getByRole("menuitem", { name: "Duplizieren" }));
    await waitFor(() =>
      expect(api).toHaveBeenCalledWith("/api/task-packages/pkg-1/duplicate", { method: "POST", body: JSON.stringify({ name: "Sommerlager (Kopie)" }) })
    );
    expect(await screen.findByRole("tab", { name: /Sommerlager \(Kopie\)/ })).toHaveAttribute("aria-selected", "true");
  });

  it("switches packages with the arrow keys (tabs)", () => {
    mount([pkg, { ...pkg, id: "pkg-2", name: "Elternabend", is_active: false, items: [], open_todo_count: 0 }]);
    const first = screen.getByRole("tab", { name: /Elternabend/ });
    first.focus();
    fireEvent.keyDown(first, { key: "ArrowRight" });
    expect(screen.getByRole("tab", { name: /Sommerlager/ })).toHaveAttribute("aria-selected", "true");
    expect(screen.getByText("Lagerplatz reservieren")).toBeInTheDocument();
    fireEvent.keyDown(screen.getByRole("tab", { name: /Sommerlager/ }), { key: "ArrowLeft" });
    expect(screen.getByText("Pausiert – dieses Paket erzeugt und aktualisiert keine Aufgaben.")).toBeInTheDocument();
  });

  it("uses a package picker from seven packages on", () => {
    const many = Array.from({ length: 7 }, (_, index) => ({ ...pkg, id: `pkg-${index}`, name: `Paket ${index + 1}` }));
    mount(many);
    expect(screen.queryByRole("tab", { name: /Paket 1/ })).not.toBeInTheDocument();
    expect(screen.getByText("1 von 7")).toBeInTheDocument();
    fireEvent.click(screen.getByRole("button", { name: "Nächstes Paket" }));
    expect(screen.getByText("2 von 7")).toBeInTheDocument();
  });

  it("hides every change in read-only mode (downgraded subscription)", () => {
    mount([pkg], true);
    expect(screen.queryByRole("button", { name: "Neues Paket" })).not.toBeInTheDocument();
    expect(screen.queryByRole("button", { name: /Aktionen für Sommerlager/ })).not.toBeInTheDocument();
    expect(screen.queryByRole("button", { name: "Aufgabe hinzufügen" })).not.toBeInTheDocument();
    expect(screen.queryByRole("button", { name: /bearbeiten/ })).not.toBeInTheDocument();
    expect(screen.getByRole("button", { name: "Vorschau" })).toBeInTheDocument();
  });

  it("creates the camp checklist relative to the chosen camp events", async () => {
    let created = { ...pkg, id: "new", name: "Lager-Checkliste", items: [] as TaskPackage["items"], cycles: [] };
    api.mockImplementation((path: string) => {
      if (path.endsWith("/items")) created = { ...created, items: [...created.items, { ...pkg.items[0], id: `item-${created.items.length}` }] };
      return Promise.resolve(created);
    });
    mount([], false, [{ tag: "Höck", event_count: 3, next_date: "2026-12-11" }, { tag: "Lager", event_count: 1, next_date: "2027-07-10" }]);
    fireEvent.click(screen.getByRole("button", { name: /Lager-Checkliste/ }));
    expect(screen.getByText("Für welche Termine?")).toBeInTheDocument();
    expect(screen.getByText("Wird mit 15 Aufgaben aus der Vorlage angelegt.")).toBeInTheDocument();
    // Vorschlag «Lager», weil ein Termin diesen Tag hat
    expect(screen.getByText("1 Termin hat diesen Tag.")).toBeInTheDocument();
    fireEvent.click(screen.getByRole("button", { name: "Erstellen" }));
    await waitFor(() => expect(toast).toHaveBeenCalledWith("Paket mit 15 Aufgaben erstellt", "success"));
    const bodies = api.mock.calls.filter(([path]) => String(path).endsWith("/items")).map(([, init]) => JSON.parse(String(init.body)));
    expect(bodies).toHaveLength(15);
    expect(bodies[0]).toMatchObject({
      task: "Lagerdaten festlegen und den Eltern mitteilen",
      recurrence: { type: "events", event_tags: ["Lager"], create_days_before: 365 },
      due_rule: { type: "offset", offset_days: -330 },
    });
    expect(bodies[14]).toMatchObject({ recurrence: { event_tags: ["Lager"] }, due_rule: { type: "offset", offset_days: 30 } });
  });

  it("asks for the camp events when no event has the suggested tag", () => {
    mount([]);
    fireEvent.click(screen.getByRole("button", { name: /Lager-Checkliste/ }));
    expect(screen.getByText(/Termin-Tag des Lagers wählen/)).toBeInTheDocument();
    expect(screen.getByRole("button", { name: "Erstellen" })).toBeDisabled();
  });

  it("creates other starters without an event question", async () => {
    let created = { ...pkg, id: "new", name: "Elternabend", items: [] as TaskPackage["items"], cycles: [] };
    api.mockImplementation((path: string) => {
      if (path.endsWith("/items")) created = { ...created, items: [...created.items, { ...pkg.items[0], id: `item-${created.items.length}` }] };
      return Promise.resolve(created);
    });
    mount([]);
    fireEvent.click(screen.getByRole("button", { name: /Elternabend/ }));
    expect(screen.queryByText("Für welche Termine?")).not.toBeInTheDocument();
    fireEvent.click(screen.getByRole("button", { name: "Erstellen" }));
    await waitFor(() => expect(toast).toHaveBeenCalledWith("Paket mit 3 Aufgaben erstellt", "success"));
  });

  it("reorders tasks with the keyboard-reachable buttons", async () => {
    const two = { ...pkg, items: [pkg.items[0], { ...pkg.items[0], id: "item-2", task: "Budget" }] };
    api.mockResolvedValue(two);
    mount([two]);
    fireEvent.click(screen.getByRole("button", { name: "Reihenfolge" }));
    fireEvent.click(screen.getAllByRole("button", { name: /nach unten/i })[0]);
    await waitFor(() =>
      expect(api).toHaveBeenCalledWith("/api/task-packages/pkg-1/items/reorder", { method: "POST", body: JSON.stringify({ item_ids: ["item-2", "item-1"] }) })
    );
  });
});

describe("task package labels", () => {
  it("computes the current cycle like the backend", () => {
    expect(currentCycleYear({ reset_month: 7, reset_day: 31 }, new Date(2026, 6, 31))).toBe(2025);
    expect(currentCycleYear({ reset_month: 7, reset_day: 31 }, new Date(2026, 7, 1))).toBe(2026);
    expect(currentCycleYear({ reset_month: 12, reset_day: 31 }, new Date(2026, 4, 1))).toBe(2026);
    expect(currentCycleYear({ reset_month: 2, reset_day: 30 }, new Date(2026, 2, 1))).toBe(2026);
  });

  it("describes relative due dates", () => {
    const t = (key: string, values?: Record<string, unknown>) => `${key}${values ? JSON.stringify(values) : ""}`;
    expect(dueRuleLabel({ type: "offset", offset_days: -14 }, { type: "events", event_tags: ["Lager"] }, t)).toBe(
      'dueSummary.before{"days":14,"anchor":"anchor.event"}'
    );
  });
});
