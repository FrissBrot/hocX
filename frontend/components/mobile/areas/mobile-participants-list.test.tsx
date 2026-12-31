import { cleanup, fireEvent, render, screen, waitFor } from "@testing-library/react";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import type { ParticipantSummary, ParticipantTable, TableColumnInfo } from "@/types/api";

const api = vi.hoisted(() => vi.fn());
vi.mock("@/lib/api/client", () => ({ browserApiFetch: (url: string, init?: unknown) => api(url, init) }));

import {
  activeFilterCount,
  DEFAULT_FILTERS,
  MobileCardFieldsSheet,
  MobileFilterSheet,
  MobileMemberCards,
  rowMatches,
  useMobileParticipantTable,
  type MobileListFilters,
  type MobileTable,
} from "./mobile-participants-list";

// Mitgliederliste mobil (1.19, Design Nr. 94): Filter, Gruppen, Angaben auf der Karte.

const columns: TableColumnInfo[] = [
  { key: "nickname", type: "text", label: null },
  { key: "joined_at", type: "date", label: null },
  { key: "dues", type: "dues", label: null },
  { key: "list:f", type: "list", label: "Funktion" },
  { key: "list:g", type: "list", label: "Gruppe" },
];
const rows = [
  { participant_id: "a", display_name: "Anna Beispiel", is_active: true, left_at: null, cells: { nickname: "Ani", "list:f": ["Präsidium"], "list:g": ["Leitungsteam"], dues: "paid" } },
  { participant_id: "b", display_name: "Beat Beispiel", is_active: true, left_at: null, cells: { nickname: "Gizmo", "list:f": ["Kasse"], "list:g": ["Leitungsteam"], dues: "open" } },
  { participant_id: "d", display_name: "David Beispiel", is_active: false, left_at: null, cells: { nickname: null, "list:f": [], "list:g": ["Leitende"], dues: "overdue" } },
];
const data: ParticipantTable = {
  at: "2026-12-31", columns, rows, total: 3, truncated: false, group_by: "list:g",
  groups: [{ label: "Leitende", count: 1, participant_ids: ["d"] }, { label: "Leitungsteam", count: 2, participant_ids: ["a", "b"] }],
};
const summaries = new Map<string, ParticipantSummary>([
  ["a", { id: "a", display_name: "Anna Beispiel", login_enabled: true } as ParticipantSummary],
  ["b", { id: "b", display_name: "Beat Beispiel", login_enabled: false } as ParticipantSummary],
  ["d", { id: "d", display_name: "David Beispiel", login_enabled: false } as ParticipantSummary],
]);

function table(overrides: Partial<MobileTable> = {}): MobileTable {
  return {
    available: columns, cardFields: ["list:f", "list:g"], setCardFields: vi.fn(), groupBy: "list:g", setGroupBy: vi.fn(),
    asOf: null, setAsOf: vi.fn(), data, loading: false, failed: false, reload: vi.fn(), ...overrides,
  } as MobileTable;
}

beforeEach(() => vi.clearAllMocks());
afterEach(cleanup);

describe("Filterlogik", () => {
  it("counts only filters that differ from the default", () => {
    expect(activeFilterCount(DEFAULT_FILTERS)).toBe(0);
    expect(activeFilterCount({ status: "all", login: "with", lists: { "list:f": "Kasse", "list:g": "" }, dues: "open" })).toBe(4);
  });

  it("matches list entries, login and dues on the loaded rows", () => {
    const filters: MobileListFilters = { ...DEFAULT_FILTERS, lists: { "list:g": "Leitungsteam" } };
    expect(rows.filter((row) => rowMatches(row, filters, summaries.get(row.participant_id))).map((row) => row.participant_id)).toEqual(["a", "b"]);
    expect(rowMatches(rows[0], { ...DEFAULT_FILTERS, login: "without" }, summaries.get("a"))).toBe(false);
    expect(rowMatches(rows[2], { ...DEFAULT_FILTERS, dues: "overdue" }, summaries.get("d"))).toBe(true);
  });
});

describe("Karten", () => {
  it("shows name, nickname, the two chosen details and collapsible sticky group headings", () => {
    render(<MobileMemberCards table={table()} rows={rows} summaries={summaries} selecting={false} selected={[]} onOpen={vi.fn()} onToggle={vi.fn()} onLongPress={vi.fn()} />);
    expect(screen.getByText("«Ani»")).toBeInTheDocument();
    expect(screen.getByText("Präsidium · Leitungsteam")).toBeInTheDocument();
    const head = screen.getByRole("button", { name: /Leitungsteam · 2/ });
    expect(head).toHaveAttribute("aria-expanded", "true");
    fireEvent.click(head);
    expect(head).toHaveAttribute("aria-expanded", "false");
    expect(screen.queryByText("Anna Beispiel")).toBeNull();
    // Status als Punkt mit Sprachausgabe
    expect(screen.getByText("inaktiv")).toBeInTheDocument();
  });

  it("opens a person on tap and toggles while selecting", () => {
    const onOpen = vi.fn();
    const onToggle = vi.fn();
    const { rerender } = render(<MobileMemberCards table={table({ groupBy: "" })} rows={rows} summaries={summaries} selecting={false} selected={[]} onOpen={onOpen} onToggle={onToggle} onLongPress={vi.fn()} />);
    fireEvent.click(screen.getByRole("button", { name: /Anna Beispiel/ }));
    expect(onOpen).toHaveBeenCalledWith("a");
    rerender(<MobileMemberCards table={table({ groupBy: "" })} rows={rows} summaries={summaries} selecting selected={["a"]} onOpen={onOpen} onToggle={onToggle} onLongPress={vi.fn()} />);
    expect(screen.getByRole("button", { name: /Anna Beispiel/ })).toHaveAttribute("aria-pressed", "true");
    fireEvent.click(screen.getByRole("button", { name: /Beat Beispiel/ }));
    expect(onToggle).toHaveBeenCalledWith("b");
  });
});

describe("Blätter", () => {
  it("filter sheet shows the live count and applies the draft", () => {
    const onApply = vi.fn();
    const countFor = (draft: MobileListFilters) => rows.filter((row) => rowMatches(row, draft, summaries.get(row.participant_id))).length;
    render(<MobileFilterSheet open onClose={vi.fn()} filters={DEFAULT_FILTERS} onApply={onApply} table={table()} countFor={countFor} />);
    expect(screen.getByRole("button", { name: "3 anzeigen" })).toBeInTheDocument();
    fireEvent.click(screen.getByRole("button", { name: "Kasse" }));
    fireEvent.click(screen.getByRole("button", { name: "1 anzeigen" }));
    expect(onApply).toHaveBeenCalledWith(expect.objectContaining({ lists: { "list:f": "Kasse" } }));
    // Beitrag nur, weil die Spalte sichtbar ist (Recht)
    expect(screen.getByRole("button", { name: "Überfällig" })).toBeInTheDocument();
  });

  it("allows at most two details and explains locked contact details", () => {
    const setCardFields = vi.fn();
    render(<MobileCardFieldsSheet open onClose={vi.fn()} table={table({ setCardFields })} />);
    expect(screen.getByRole("button", { name: "Eintritt" })).toBeDisabled();
    expect(screen.getByRole("button", { name: /Telefon/ })).toBeDisabled();
    expect(screen.getAllByText(/Braucht das Recht «Kontaktdaten ansehen»/).length).toBe(2);
    fireEvent.click(screen.getByRole("button", { name: "Funktion" }));
    expect(setCardFields).toHaveBeenCalledWith(["list:g"]);
  });
});

describe("Laden", () => {
  it("loads the same server table as the desktop with list and dues columns", async () => {
    api.mockImplementation((url: string) => Promise.resolve(
      url === "/api/participants/table/columns" ? columns : url === "/api/users/me/ui-preferences" ? { values: {} } : data,
    ));
    function Probe() {
      const result = useMobileParticipantTable("active");
      return <span>{result.data ? `${result.cardFields.join(",")}` : "…"}</span>;
    }
    render(<Probe />);
    await waitFor(() => expect(screen.getByText("list:f,list:g")).toBeInTheDocument());
    const tableCall = api.mock.calls.map(([url]) => url as string).find((url) => url.startsWith("/api/participants/table?"));
    expect(tableCall).toContain("status=active");
    expect(tableCall).toContain("columns=dues");
    expect(tableCall).toContain("limit=2000");
  });
});
