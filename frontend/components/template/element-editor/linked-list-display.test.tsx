import { fireEvent, render, screen, within } from "@testing-library/react";
import { describe, expect, it, vi } from "vitest";

vi.mock("@/lib/api/client", () => ({ browserApiFetch: vi.fn(() => Promise.resolve([])), browserApiBaseUrl: "" }));

import type { StructuredListDefinition, StructuredListEntry } from "@/types/api";

import { newBlockForm, type BlockForm } from "./block-form";
import { TableBlockPreview, TableBlockSection } from "./table-block-editor";

// Tabellenblock mit Liste (1.13): kleiner Umschalter «Tabelle | Zuordnung», Standard automatisch,
// ohne Personen-Spalte kein Umschalter; «Offene hervorheben»; weitere Optionen eingeklappt.
const material = {
  id: "material", name: "Material", description: null, label_column_id: null, responsible_column_id: null, is_active: true,
  columns: [{ id: "m1", title: "Gegenstand", value_type: "text", sort_index: 10 }, { id: "m2", title: "Ort", value_type: "text", sort_index: 20 }],
} as unknown as StructuredListDefinition;
const aemtli = {
  id: "aemtli", name: "Ämtli", description: null, label_column_id: null, responsible_column_id: null, is_active: true,
  columns: [{ id: "a1", title: "Ämtli", value_type: "text", sort_index: 10 }, { id: "a2", title: "Verantwortlich", value_type: "participants", sort_index: 20 }],
} as unknown as StructuredListDefinition;
const entries = {
  aemtli: [
    { id: "e1", sort_index: 0, values: { a1: { text_value: "Abwart" }, a2: { participant_ids: ["p1"] } } },
    { id: "e2", sort_index: 1, values: { a1: { text_value: "Getränke" } } },
  ] as unknown as StructuredListEntry[],
  material: [{ id: "e3", sort_index: 0, values: { m1: { text_value: "Zelt" } } }] as unknown as StructuredListEntry[],
};
const data = {
  participants: [{ id: "p1", display_name: "Anna Muster" }], events: [], lists: [material, aemtli], listEntries: entries,
  ensureListEntries: () => undefined, knownEventTags: [], tagConfig: {},
} as never;

function formWith(config: Record<string, unknown>): BlockForm {
  const base = newBlockForm(6, 1, 10);
  return { ...base, config: { ...base.config, rows: [], ...config } };
}

function renderSection(config: Record<string, unknown>) {
  const onChange = vi.fn();
  render(<TableBlockSection form={formWith(config)} onChange={onChange} data={data} openKey={null} onOpenKey={() => undefined} previewItem={null} />);
  return onChange;
}

describe("Tabellenblock mit Liste: Darstellung", () => {
  it("neue Blöcke heben Offene standardmässig hervor und wählen die Darstellung automatisch", () => {
    const form = newBlockForm(6, 1, 10);
    expect(form.config.linked_list_highlight_empty).toBe(true);
    expect(form.config.linked_list_display).toBeNull();
  });

  it("ohne Personen-Spalte gibt es keinen Umschalter", () => {
    renderSection({ linked_list_id: "material" });
    expect(screen.queryByRole("radiogroup", { name: "Darstellung im Protokoll" })).toBeNull();
    expect(screen.getByRole("switch", { name: "Offene hervorheben" })).toBeChecked();
  });

  it("mit Personen-Spalte steht der Umschalter automatisch auf Zuordnung und reagiert auf Pfeiltasten", () => {
    const onChange = renderSection({ linked_list_id: "aemtli" });
    const group = screen.getByRole("radiogroup", { name: "Darstellung im Protokoll" });
    const assignment = within(group).getByRole("radio", { name: "Zuordnung" });
    expect(assignment).toHaveAttribute("aria-checked", "true");
    expect(assignment).toHaveAttribute("tabindex", "0");
    assignment.focus();
    fireEvent.keyDown(assignment, { key: "ArrowLeft" });
    expect((onChange.mock.calls.at(-1)![0] as BlockForm).config.linked_list_display).toBe("table");
  });

  it("Spalten, Sortierung, Gruppierung und Filter sind eingeklappt; Gruppierung nennt die Tabelle", () => {
    renderSection({ linked_list_id: "aemtli", linked_list_group_by: "a1" });
    // Gespeicherte Option: Bereich offen
    expect(screen.getByRole("button", { name: /Weitere Anzeigeoptionen/ })).toHaveAttribute("aria-expanded", "true");
    expect(screen.getByText("Mit Gruppierung zeigt der Block im Protokoll eine Tabelle.")).toBeInTheDocument();
    expect(screen.getByText("Nur Zeilen zeigen, deren Spalte …")).toBeInTheDocument();
  });

  it("ohne gesetzte Optionen bleibt der Bereich zu und öffnet per Knopf", () => {
    renderSection({ linked_list_id: "aemtli" });
    const toggle = screen.getByRole("button", { name: /Weitere Anzeigeoptionen/ });
    expect(toggle).toHaveAttribute("aria-expanded", "false");
    expect(screen.queryByText("Gruppieren nach")).toBeNull();
    fireEvent.click(toggle);
    expect(screen.getByText("Gruppieren nach")).toBeInTheDocument();
  });

  it("Listenwechsel setzt die Darstellung auf automatisch zurück", () => {
    const onChange = renderSection({ linked_list_id: "aemtli", linked_list_display: "table" });
    fireEvent.click(screen.getByRole("button", { name: /^Material/ }));
    const config = (onChange.mock.calls.at(-1)![0] as BlockForm).config;
    expect(config.linked_list_id).toBe("material");
    expect(config.linked_list_display).toBeNull();
  });
});

describe("Tabellenblock mit Liste: Live-Vorschau", () => {
  function preview(config: Record<string, unknown>) {
    return render(<TableBlockPreview form={formWith(config)} data={data} elementTitle="Ämtli" matching={[]} previewIndex={0} onPreviewIndex={() => undefined} openKey={null} onOpenKey={() => undefined} />);
  }

  it("zeigt die Zuordnung mit Besetzung und «Offen»", () => {
    preview({ linked_list_id: "aemtli", linked_list_highlight_empty: true });
    expect(screen.getByText("1 von 2 besetzt")).toBeInTheDocument();
    expect(screen.getByText("Offen")).toBeInTheDocument();
  });

  it("zeigt bei Tabelle und bei Listen ohne Personen die Spalten", () => {
    const { unmount } = preview({ linked_list_id: "aemtli", linked_list_display: "table" });
    expect(screen.queryByText(/besetzt/)).toBeNull();
    expect(screen.getByRole("columnheader", { name: "Verantwortlich" })).toBeInTheDocument();
    unmount();
    preview({ linked_list_id: "material", linked_list_display: "assignment" });
    expect(screen.queryByText(/besetzt/)).toBeNull();
    expect(screen.getByRole("columnheader", { name: "Ort" })).toBeInTheDocument();
  });
});
