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

import { groupMatrixBindings } from "@/lib/reading-circles/matrix-bindings";
import type { CircleRead, MatrixOptions, MatrixPreview } from "@/types/api";

import { ReadingCircleManagement } from "./reading-circle-management";
import { draftFromCircle, sourceAction, sourceLabel } from "./reading-circle-source";

const OPTIONS: MatrixOptions = {
  template_id: "tpl-1", template_name: "Leitungssitzung",
  blocks: [{
    template_element_id: "te-1", section: "Einteilung", block_key: "7", block_title: "Gruppen",
    rows: [{ id: "r1", label: "Leitung" }], columns: [{ id: "c1", title: "Gruppe A" }, { id: "c2", title: "Gruppe B" }], auto_columns: null,
  }],
};
const PREVIEW: MatrixPreview = {
  circles: [{ name: "", column_id: null, existing_circle_id: "k-1", people: [] }], people_count: 3, lacks_read_count: 0,
  lacks_login_count: 1, list_editor_count: 0, protocol_id: "p-9", protocol_number: "LS-9", protocol_date: "2026-12-01", missing: false,
};
const PLAIN: CircleRead = { id: "k-1", name: "Leitung", description: null, archived: false, members: [], protocol_count: 0, template_count: 0 };
const MATRIX_SOURCE = {
  id: "s-1", kind: "matrix_row" as const, list_id: null, list_name: null, person_column: null, label_column: null, filter_column: null,
  filter_value: null, missing: false, last_synced_at: null, circles: [], template_id: "tpl-1", template_name: "Leitungssitzung",
  template_element_id: "te-1", matrix_block_key: "7", matrix_row_id: "r1", matrix_row_label: "Leitung", matrix_column_id: null,
  source_protocol_number: "LS-9", source_protocol_date: "2026-12-01", pending_protocol_number: "LS-10",
};
const BOUND: CircleRead = { ...PLAIN, source: MATRIX_SOURCE };

beforeEach(() => {
  browserApiFetchMock.mockReset();
  showToastMock.mockReset();
  confirmMock.mockReset();
  confirmMock.mockResolvedValue(true);
});

function routes(saved: CircleRead) {
  browserApiFetchMock.mockImplementation(async (path: string) => {
    if (path === "/api/templates") return [{ id: "tpl-1", name: "Leitungssitzung" }];
    if (path.startsWith("/api/reading-circle-sources/matrix-options")) return OPTIONS;
    if (path === "/api/reading-circle-sources/matrix-preview") return PREVIEW;
    if (path.endsWith("/apply-pending")) return { circles: 1, added: 12, removed: 0, created: 0, archived: 0 };
    if (path.startsWith("/api/reading-circles?")) return [saved];
    return saved;
  });
}

it("bindet einen Kreis an eine Matrix-Zeile: Vorlage → Zeile → Spalte, Vorschau mit Stand, PUT mit Step-up", async () => {
  routes(BOUND);
  render(<ReadingCircleManagement initialCircles={[PLAIN]} roles={[]} people={[]} lists={[]} />);
  fireEvent.click(screen.getByRole("button", { name: "Leitung" }));
  const section = screen.getByTestId("circle-source-section");
  fireEvent.click(within(section).getByRole("switch", { name: "Personen aus einer Liste oder Matrix übernehmen" }));
  fireEvent.click(within(section).getByRole("radio", { name: "Matrix" }));
  fireEvent.click(await within(section).findByRole("button", { name: /^Sitzungsvorlage/ }));
  fireEvent.click(await screen.findByRole("option", { name: "Leitungssitzung" }));
  await waitFor(() => expect(browserApiFetchMock).toHaveBeenCalledWith("/api/reading-circle-sources/matrix-options?template_id=tpl-1"));
  fireEvent.click(within(section).getByRole("button", { name: /^Matrix-Zeile/ }));
  fireEvent.click(await screen.findByRole("option", { name: "Einteilung › Gruppen › Leitung" }));
  fireEvent.click(within(section).getByRole("button", { name: /^Spalte/ }));
  fireEvent.click(await screen.findByRole("option", { name: "Gruppe B" }));

  expect(await screen.findByText("ergibt 3 Personen · Stand Protokoll LS-9 vom 01.12.2026 · 1 ohne Login")).toBeInTheDocument();
  fireEvent.click(screen.getByRole("button", { name: "Speichern" }));
  await waitFor(() => expect(browserApiFetchMock).toHaveBeenCalledWith("/api/reading-circles/k-1/matrix-source", expect.objectContaining({
    method: "PUT",
    body: JSON.stringify({ template_element_id: "te-1", block_key: "7", row_id: "r1", column_id: "c2" }),
    stepUpDescription: "Lesekreis an eine Matrix binden",
  })));
});

it("zeigt Herkunft, wartenden Abgleich und übernimmt ihn über das Aktionen-Menü", async () => {
  routes(BOUND);
  render(<ReadingCircleManagement initialCircles={[BOUND]} roles={[]} people={[]} lists={[]} />);
  expect(screen.getByText("aus Matrix «Leitungssitzung» · Leitung")).toBeInTheDocument();
  expect(screen.getByText("Abgleich wartet")).toBeInTheDocument();
  fireEvent.click(screen.getByRole("button", { name: "Aktionen für «Leitung»" }));
  fireEvent.click(await screen.findByRole("menuitem", { name: "Abgleich übernehmen" }));
  await waitFor(() => expect(browserApiFetchMock).toHaveBeenCalledWith("/api/reading-circle-sources/s-1/apply-pending", expect.objectContaining({
    method: "POST", stepUpDescription: "Lesekreis an eine Matrix binden",
  })));
  expect(showToastMock).toHaveBeenCalledWith("Abgeglichen: 12 dazu, 0 weg", "success");
});

it("im Kreis-Dialog steht genau ein Banner «Abgleich wartet» mit Knopf; «Matrix lösen» fragt nach und schaltet die Bindung aus", async () => {
  routes(BOUND);
  render(<ReadingCircleManagement initialCircles={[BOUND]} roles={[]} people={[]} lists={[]} />);
  fireEvent.click(screen.getByRole("button", { name: "Leitung" }));
  const section = screen.getByTestId("circle-source-section");
  expect(await within(section).findByText(/^Abgleich wartet\. Abgleich aus Protokoll LS-10/)).toBeInTheDocument();
  fireEvent.click(within(section).getByRole("button", { name: "Abgleich übernehmen" }));
  await waitFor(() => expect(browserApiFetchMock).toHaveBeenCalledWith("/api/reading-circle-sources/s-1/apply-pending", expect.objectContaining({ method: "POST" })));
  await waitFor(() => expect(within(section).queryByRole("button", { name: "Abgleich übernehmen" })).not.toBeInTheDocument());
  fireEvent.click(within(section).getByRole("button", { name: "Matrix lösen" }));
  await waitFor(() => expect(confirmMock).toHaveBeenCalledWith(expect.objectContaining({ title: "Matrix lösen?", confirmLabel: "Matrix lösen" })));
  await waitFor(() => expect(within(section).getByRole("switch", { name: "Personen aus einer Liste oder Matrix übernehmen" })).not.toBeChecked());
});

it("legt Kreise je Spalte einer Matrix an", async () => {
  browserApiFetchMock.mockImplementation(async (path: string, init?: RequestInit) => {
    if (path === "/api/templates") return [{ id: "tpl-1", name: "Leitungssitzung" }];
    if (path.startsWith("/api/reading-circle-sources/matrix-options")) return OPTIONS;
    if (path === "/api/reading-circle-sources/matrix-preview") {
      return { ...PREVIEW, circles: [{ name: "Gruppe A", column_id: "c1", existing_circle_id: null, people: [] }, { name: "Gruppe B", column_id: "c2", existing_circle_id: null, people: [] }] };
    }
    if (path === "/api/reading-circle-sources/matrix" && init?.method === "POST") return { ...MATRIX_SOURCE, kind: "matrix_columns", circles: [{ id: "a" }, { id: "b" }] };
    return [];
  });
  render(<ReadingCircleManagement initialCircles={[]} roles={[]} people={[]} lists={null} />);
  fireEvent.click(screen.getByRole("button", { name: "Kreise aus Matrix" }));
  const dialog = screen.getByRole("dialog");
  fireEvent.click(await within(dialog).findByRole("button", { name: /^Sitzungsvorlage/ }));
  fireEvent.click(await screen.findByRole("option", { name: "Leitungssitzung" }));
  await waitFor(() => expect(browserApiFetchMock).toHaveBeenCalledWith("/api/reading-circle-sources/matrix-options?template_id=tpl-1"));
  fireEvent.click(within(dialog).getByRole("button", { name: /^Matrix-Zeile/ }));
  fireEvent.click(await screen.findByRole("option", { name: "Einteilung › Gruppen › Leitung" }));
  expect(await within(dialog).findByText("Gruppe B")).toBeInTheDocument();
  expect(within(dialog).queryByRole("button", { name: /^Spalte/ })).not.toBeInTheDocument();
  fireEvent.click(within(dialog).getByRole("button", { name: "2 Lesekreise anlegen" }));
  await waitFor(() => expect(browserApiFetchMock).toHaveBeenCalledWith("/api/reading-circle-sources/matrix", expect.objectContaining({
    method: "POST", body: JSON.stringify({ template_element_id: "te-1", block_key: "7", row_id: "r1" }),
  })));
  expect(showToastMock).toHaveBeenCalledWith("2 Lesekreise aus der Matrix angelegt", "success");
});

it("Kreise aus Matrix: Häkchen je Spalte, gleicher Name ergibt «(2)» und ist vorab nicht angehakt, Auswahl geht als column_ids", async () => {
  browserApiFetchMock.mockImplementation(async (path: string, init?: RequestInit) => {
    if (path === "/api/templates") return [{ id: "tpl-1", name: "Leitungssitzung" }];
    if (path.startsWith("/api/reading-circle-sources/matrix-options")) return OPTIONS;
    if (path === "/api/reading-circle-sources/matrix-preview") {
      return {
        ...PREVIEW,
        circles: [
          { name: "Gruppe A", column_id: "c1", existing_circle_id: null, final_name: null, people: [{ id: "p1", display_name: "Anna", lacks_read: false, lacks_login: false }] },
          { name: "Gruppe B", column_id: "c2", existing_circle_id: "k-7", final_name: "Gruppe B (2)", people: [] },
        ],
      };
    }
    if (path === "/api/reading-circle-sources/matrix" && init?.method === "POST") return { ...MATRIX_SOURCE, kind: "matrix_columns", circles: [{ id: "a" }] };
    return [];
  });
  render(<ReadingCircleManagement initialCircles={[]} roles={[]} people={[]} lists={null} />);
  fireEvent.click(screen.getByRole("button", { name: "Kreise aus Matrix" }));
  const dialog = screen.getByRole("dialog");
  fireEvent.click(await within(dialog).findByRole("button", { name: /^Sitzungsvorlage/ }));
  fireEvent.click(await screen.findByRole("option", { name: "Leitungssitzung" }));
  fireEvent.click(within(dialog).getByRole("button", { name: /^Matrix-Zeile/ }));
  fireEvent.click(await screen.findByRole("option", { name: "Einteilung › Gruppen › Leitung" }));
  expect(await within(dialog).findByText("Lesekreis «Gruppe B» gibt es schon: Der neue Kreis heisst «Gruppe B (2)», der bestehende bleibt unverändert.")).toBeInTheDocument();
  expect(within(dialog).getByRole("checkbox", { name: "Gruppe A" })).toBeChecked();
  expect(within(dialog).getByRole("checkbox", { name: "Gruppe B" })).not.toBeChecked();
  fireEvent.click(within(dialog).getByRole("button", { name: "1 Lesekreis anlegen" }));
  await waitFor(() => expect(browserApiFetchMock).toHaveBeenCalledWith("/api/reading-circle-sources/matrix", expect.objectContaining({
    method: "POST", body: JSON.stringify({ template_element_id: "te-1", block_key: "7", row_id: "r1", column_ids: ["c1"] }),
  })));
});

it("sourceAction/sourceLabel für Matrix-Quellen; Kreis-Satz je Spalte nie am Kreis änderbar", () => {
  expect(sourceAction(BOUND, draftFromCircle(BOUND))).toBeNull();
  expect(sourceAction(BOUND, { ...draftFromCircle(BOUND), matrix: { ...draftFromCircle(BOUND).matrix, columnId: "c1" } })).toBe("bind");
  expect(sourceAction(BOUND, { ...draftFromCircle(BOUND), enabled: false })).toBe("unbind");
  const setCircle = { ...BOUND, source: { ...MATRIX_SOURCE, kind: "matrix_columns" as const } };
  expect(sourceAction(setCircle, { ...draftFromCircle(null), enabled: false })).toBeNull();
  const t = (key: string, values?: Record<string, string>) => `${key}:${JSON.stringify(values ?? {})}`;
  expect(sourceLabel(setCircle.source, t)).toBe('matrix.fromSet:{"template":"Leitungssitzung","row":"Leitung"}');
});

it("gruppiert Kennzeichen je Block und Zeile", () => {
  const map = groupMatrixBindings([
    { block_id: "b1", template_element_id: null, block_key: null, row_id: "r1", column_id: null, per_column: false, circles: ["Leitung"], requires_mfa: true },
    { block_id: "b1", template_element_id: null, block_key: null, row_id: "r1", column_id: null, per_column: true, circles: ["A", "B"], requires_mfa: true },
  ]);
  expect(map.b1.r1.flatMap((item) => item.circles)).toEqual(["Leitung", "A", "B"]);
});
