import { fireEvent, render, screen, waitFor, within } from "@testing-library/react";
import { beforeEach, expect, it, vi } from "vitest";

const browserApiFetchMock = vi.hoisted(() => vi.fn());
const showToastMock = vi.hoisted(() => vi.fn());
const confirmMock = vi.hoisted(() => vi.fn(async () => true));
vi.mock("@/lib/api/client", async (importOriginal) => {
  const actual = await importOriginal<typeof import("@/lib/api/client")>();
  return { ...actual, browserApiFetch: (...args: unknown[]) => browserApiFetchMock(...args) };
});
vi.mock("@/contexts/toast-context", () => ({ useToast: () => showToastMock }));
vi.mock("@/contexts/confirm-context", () => ({ useConfirm: () => confirmMock }));

import { ReadingCircleManagement } from "./reading-circle-management";
import { draftFromCircle, sourceAction } from "./reading-circle-source";
import type { CircleRead, CircleSourcePreview, StructuredListDefinition } from "@/types/api";

const LIST: StructuredListDefinition = {
  id: "l-1", tenant_id: "t", name: "Gruppen", description: null, label_column_id: "c-name", responsible_column_id: null,
  is_active: true, is_group_source: true, content_version: 1, created_at: "2026-12-01", updated_at: "2026-12-01",
  columns: [
    { id: "c-name", title: "Name", value_type: "text", sort_index: 0 },
    { id: "c-people", title: "Mitglieder", value_type: "participants", sort_index: 1 },
  ],
};
const PLAIN: CircleRead = { id: "k-1", name: "Technik", description: null, archived: false, members: [], protocol_count: 0, template_count: 0 };
const BOUND: CircleRead = {
  ...PLAIN,
  members: [
    { kind: "user", id: "p-1", label: "Anna Muster", system_key: null, lacks_read: false, from_source: true, lacks_login: false },
    { kind: "user", id: "p-2", label: "Ohne Login", system_key: null, lacks_read: true, from_source: true, lacks_login: true },
  ],
  source: {
    id: "s-1", kind: "list_column", list_id: "l-1", list_name: "Gruppen", person_column: "c-people", label_column: null,
    filter_column: null, filter_value: null, missing: false, last_synced_at: "2026-12-12T10:00:00Z", circles: [],
  },
};
const PREVIEW: CircleSourcePreview = { circles: [], people_count: 7, lacks_read_count: 2, lacks_login_count: 1, list_editor_count: 12 };

beforeEach(() => {
  browserApiFetchMock.mockReset();
  showToastMock.mockReset();
  confirmMock.mockReset();
  confirmMock.mockResolvedValue(true);
});

function routes(saved: CircleRead) {
  browserApiFetchMock.mockImplementation(async (path: string) => {
    if (path === "/api/reading-circle-sources/preview") return PREVIEW;
    return saved;
  });
}

it("bindet einen Kreis an eine Personenspalte: Vorschau, Warnzeile und PUT mit Step-up-Text", async () => {
  routes(BOUND);
  render(<ReadingCircleManagement initialCircles={[PLAIN]} roles={[]} people={[]} lists={[LIST]} />);
  fireEvent.click(screen.getByRole("button", { name: "Technik" }));
  const section = screen.getByTestId("circle-source-section");
  fireEvent.click(within(section).getByRole("switch", { name: "Personen aus einer Liste oder Matrix übernehmen" }));
  fireEvent.click(within(section).getByRole("button", { name: /^Liste/ }));
  fireEvent.click(await screen.findByRole("option", { name: "Gruppen" }));
  fireEvent.click(within(section).getByRole("button", { name: /^Personenspalte/ }));
  fireEvent.click(await screen.findByRole("option", { name: "Mitglieder" }));

  expect(await screen.findByText("ergibt heute 7 Personen · 2 ohne Leserecht · 1 ohne Login")).toBeInTheDocument();
  expect(screen.getByText(/12 Personen können diese Liste bearbeiten/)).toBeInTheDocument();
  expect(browserApiFetchMock).toHaveBeenCalledWith("/api/reading-circle-sources/preview", expect.objectContaining({
    method: "POST",
    body: JSON.stringify({ kind: "list_column", circle_id: "k-1", list_id: "l-1", person_column: "c-people" }),
  }));

  fireEvent.click(screen.getByRole("button", { name: "Speichern" }));
  await waitFor(() => expect(browserApiFetchMock).toHaveBeenCalledWith("/api/reading-circles/k-1/source", expect.objectContaining({
    method: "PUT",
    body: JSON.stringify({ list_id: "l-1", person_column: "c-people" }),
    stepUpDescription: "Lesekreis an eine Liste binden",
  })));
  expect(await screen.findByText("aus Liste «Gruppen»")).toBeInTheDocument();
});

it("zeigt Personen aus der Liste mit Kennzeichen und speichert sie nicht als Handeinträge; Lösen behält auf Wunsch", async () => {
  routes(PLAIN);
  render(<ReadingCircleManagement initialCircles={[BOUND]} roles={[]} people={[]} lists={[LIST]} />);
  fireEvent.click(screen.getByRole("button", { name: "Technik" }));
  const derived = screen.getByRole("list", { name: "Personen aus der Liste" });
  expect(within(derived).getByText("Anna Muster")).toBeInTheDocument();
  expect(within(derived).getByText("ohne Login")).toBeInTheDocument();

  fireEvent.click(screen.getByRole("switch", { name: "Personen aus einer Liste oder Matrix übernehmen" }));
  const keep = screen.getByRole("checkbox", { name: /als von Hand gewählte Mitglieder behalten/ });
  expect(keep).toBeChecked();
  fireEvent.click(keep);
  fireEvent.click(screen.getByRole("button", { name: "Speichern" }));
  await waitFor(() => expect(browserApiFetchMock).toHaveBeenCalledWith("/api/reading-circles/k-1/source?keep_members=false", expect.objectContaining({ method: "DELETE" })));
  expect(browserApiFetchMock).toHaveBeenCalledWith("/api/reading-circles/k-1/members", expect.objectContaining({
    body: JSON.stringify({ members: [] }),
  }));
});

it("legt Kreise aus einer Gruppenliste an (Vorgabe Bezeichnung und Personenspalte aus der Liste)", async () => {
  browserApiFetchMock.mockImplementation(async (path: string, init?: RequestInit) => {
    if (path === "/api/reading-circle-sources/preview") {
      return { ...PREVIEW, list_editor_count: 0, circles: [
        { name: "TK", entry_id: "e-1", existing_circle_id: null, people: [{ id: "p-1", display_name: "Anna Muster", lacks_read: false, lacks_login: false }] },
        { name: "Leitung", entry_id: "e-2", existing_circle_id: null, people: [] },
      ] };
    }
    if (path === "/api/reading-circle-sources" && init?.method === "POST") return { ...BOUND.source, kind: "list_entries", circles: [{ id: "k-2", name: "TK", archived: false, entry_id: "e-1" }, { id: "k-3", name: "Leitung", archived: false, entry_id: "e-2" }] };
    return [];
  });
  render(<ReadingCircleManagement initialCircles={[]} roles={[]} people={[]} lists={[LIST]} />);
  fireEvent.click(screen.getByRole("button", { name: "Kreise aus Gruppenliste" }));
  const dialog = screen.getByRole("dialog");
  fireEvent.click(within(dialog).getByRole("button", { name: /^Liste/ }));
  fireEvent.click(await screen.findByRole("option", { name: "Gruppen (Gruppenliste)" }));
  expect(await within(dialog).findByText("TK")).toBeInTheDocument();
  fireEvent.click(within(dialog).getByRole("button", { name: "2 Lesekreise anlegen" }));
  await waitFor(() => expect(browserApiFetchMock).toHaveBeenCalledWith("/api/reading-circle-sources", expect.objectContaining({
    method: "POST",
    body: JSON.stringify({ list_id: "l-1", label_column: "c-name", person_column: "c-people" }),
  })));
  expect(showToastMock).toHaveBeenCalledWith("2 Lesekreise aus der Gruppenliste", "success");
});

it("ohne Listen-Recht: kein Knopf «Kreise aus Gruppenliste», Herkunft nur Matrix", async () => {
  browserApiFetchMock.mockResolvedValue([]);
  render(<ReadingCircleManagement initialCircles={[PLAIN]} roles={[]} people={[]} lists={null} />);
  expect(screen.queryByRole("button", { name: "Kreise aus Gruppenliste" })).not.toBeInTheDocument();
  fireEvent.click(screen.getByRole("button", { name: "Technik" }));
  fireEvent.click(screen.getByRole("switch", { name: "Personen aus einer Liste oder Matrix übernehmen" }));
  expect(screen.getByRole("radio", { name: "Liste" })).toBeDisabled();
  expect(screen.getByRole("radio", { name: "Matrix" })).toBeChecked();
  expect(await screen.findByTestId("circle-matrix-fields")).toBeInTheDocument();
});

it("sourceAction: nichts bei unveränderter Bindung, nie für Kreise einer Gruppenliste", () => {
  expect(sourceAction(BOUND, draftFromCircle(BOUND))).toBeNull();
  expect(sourceAction(BOUND, { ...draftFromCircle(BOUND), filterColumn: "c-name", filterValue: "TK" })).toBe("bind");
  expect(sourceAction(BOUND, { ...draftFromCircle(BOUND), enabled: false })).toBe("unbind");
  const setCircle = { ...BOUND, source: { ...BOUND.source!, kind: "list_entries" as const } };
  expect(sourceAction(setCircle, { ...draftFromCircle(null), enabled: false })).toBeNull();
});

// ── 1.17, Listen L3: Filter über Auswahl-Option und Ja/Nein ───────────────────────────────────

const TYPED_LIST: StructuredListDefinition = {
  ...LIST,
  columns: [
    ...LIST.columns,
    { id: "c-area", title: "Bereich", value_type: "choice", sort_index: 2, config: { options: [{ id: "optTech", label: "Technik" }, { id: "optLeit", label: "Leitung" }] } },
    { id: "c-active", title: "Aktiv", value_type: "boolean", sort_index: 3 },
  ],
};

it("filtert über die Option (ID, nicht Text) und sendet filter_option_id", async () => {
  routes(BOUND);
  render(<ReadingCircleManagement initialCircles={[PLAIN]} roles={[]} people={[]} lists={[TYPED_LIST]} />);
  fireEvent.click(screen.getByRole("button", { name: "Technik" }));
  const section = screen.getByTestId("circle-source-section");
  fireEvent.click(within(section).getByRole("switch", { name: "Personen aus einer Liste oder Matrix übernehmen" }));
  fireEvent.click(within(section).getByRole("button", { name: /^Liste/ }));
  fireEvent.click(await screen.findByRole("option", { name: "Gruppen" }));
  fireEvent.click(within(section).getByRole("button", { name: /^Personenspalte/ }));
  fireEvent.click(await screen.findByRole("option", { name: "Mitglieder" }));
  fireEvent.click(within(section).getByRole("button", { name: /^Nur Einträge mit/ }));
  fireEvent.click(await screen.findByRole("option", { name: "Bereich" }));
  fireEvent.change(within(section).getByRole("combobox", { name: /^Option/ }), { target: { value: "optLeit" } });
  fireEvent.click(screen.getByRole("button", { name: "Speichern" }));
  await waitFor(() => expect(browserApiFetchMock).toHaveBeenCalledWith("/api/reading-circles/k-1/source", expect.objectContaining({
    method: "PUT",
    body: JSON.stringify({ list_id: "l-1", person_column: "c-people", filter_column: "c-area", filter_option_id: "optLeit" }),
  })));
});

it("draftFromCircle liest Options- und Ja/Nein-Filter; fehlende Option wird gemeldet", () => {
  const option = { ...BOUND, source: { ...BOUND.source!, filter_column: "c-area", filter_option_id: "optTech", filter_missing: true } };
  expect(draftFromCircle(option)).toMatchObject({ filterKind: "choice", filterValue: "optTech" });
  expect(sourceAction(option, draftFromCircle(option))).toBeNull();
  const flag = { ...BOUND, source: { ...BOUND.source!, filter_column: "c-active", filter_bool: false } };
  expect(draftFromCircle(flag)).toMatchObject({ filterKind: "boolean", filterValue: "no" });
  expect(sourceAction(flag, { ...draftFromCircle(flag), filterValue: "yes" })).toBe("bind");

  render(<ReadingCircleManagement initialCircles={[option]} roles={[]} people={[]} lists={[TYPED_LIST]} />);
  fireEvent.click(screen.getByRole("button", { name: "Technik" }));
  expect(screen.getByText(/Die gefilterte Option gibt es nicht mehr/)).toBeInTheDocument();
});
