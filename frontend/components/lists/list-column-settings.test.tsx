import { useState } from "react";
import { fireEvent, render, screen, within } from "@testing-library/react";
import { describe, expect, it, vi } from "vitest";

const fetchMock = vi.fn();
vi.mock("@/lib/api/client", () => ({ browserApiFetch: (...args: unknown[]) => fetchMock(...args), ApiError: class extends Error {} }));

import { ListColumnSettings } from "./list-column-settings";
import { ColumnFormState, columnForForm, updateListDefinition } from "@/lib/lists/save-list";
import type { ListColumn, StructuredListDefinition } from "@/types/api";

// Spalten-Einstellungen (1.17, L2): Pflicht, Zahl, Auswahl-Optionen, Option in Verwendung
const gruppe: ListColumn = {
  id: "gruppe", title: "Gruppe", value_type: "choice", sort_index: 10,
  config: { options: [{ id: "o-wolf", label: "Wölfe" }, { id: "o-pfadi", label: "Pfadi" }, { id: "o-pio", label: "Pio" }] },
};

function Harness({ initial, usage = () => 0 }: { initial: ColumnFormState; usage?: (columnId: string, optionId: string) => number }) {
  const [column, setColumn] = useState(initial);
  return (
    <>
      <ListColumnSettings column={column} index={0} optionUsage={usage} onChange={(patch) => setColumn((current) => ({ ...current, ...patch }))} />
      <output data-testid="state">{JSON.stringify(column)}</output>
    </>
  );
}

const state = () => JSON.parse(screen.getByTestId("state").textContent ?? "{}") as ColumnFormState;

describe("Spalten-Einstellungen", () => {
  it("legt Optionen an, benennt um, sortiert und erkennt Doppelte", () => {
    render(<Harness initial={columnForForm(gruppe)} />);
    fireEvent.click(screen.getByRole("button", { name: "Option hinzufügen" }));
    fireEvent.change(screen.getByRole("textbox", { name: "Option 4 von Spalte 1" }), { target: { value: "Rover" } });
    fireEvent.change(screen.getByRole("textbox", { name: "Option 1 von Spalte 1" }), { target: { value: "Wolfsstufe" } });
    // Alt+Pfeil verschiebt im Namensfeld
    fireEvent.keyDown(screen.getByRole("textbox", { name: "Option 4 von Spalte 1" }), { key: "ArrowUp", altKey: true });
    expect(state().options?.map((option) => option.label)).toEqual(["Wolfsstufe", "Pfadi", "Rover", "Pio"]);
    expect(state().options?.[0].id).toBe("o-wolf");
    fireEvent.change(screen.getByRole("textbox", { name: "Option 3 von Spalte 1" }), { target: { value: "pfadi" } });
    expect(screen.getByRole("alert")).toHaveTextContent("Zwei Optionen heissen gleich.");
  });

  it("zeigt bei entfernten, benutzten Optionen die Anzahl und die Wahl leeren oder umhängen", () => {
    render(<Harness initial={columnForForm(gruppe)} usage={(_column, option) => (option === "o-pfadi" ? 3 : 0)} />);
    fireEvent.click(screen.getByRole("button", { name: "Option «Pfadi» entfernen" }));
    fireEvent.click(screen.getByRole("button", { name: "Option «Pio» entfernen" }));
    const panel = screen.getByRole("group", { name: "Entfernte Optionen, die noch gewählt sind" });
    expect(panel).toHaveTextContent("«Pfadi» ist in 3 Einträgen gewählt.");
    expect(panel).not.toHaveTextContent("Pio"); // unbenutzt: fällt still weg
    const choice = within(panel).getByRole("combobox", { name: "Werte von «Pfadi»" });
    expect(choice).toHaveValue("");
    fireEvent.change(choice, { target: { value: "o-wolf" } });
    expect(state().optionMoves).toEqual({ "o-pfadi": "o-wolf" });
    fireEvent.click(within(panel).getByRole("button", { name: "Rückgängig" }));
    expect(screen.queryByRole("group", { name: "Entfernte Optionen, die noch gewählt sind" })).not.toBeInTheDocument();
  });

  it("Pflicht-Auswahl kann nur umhängen", () => {
    render(<Harness initial={{ ...columnForForm({ ...gruppe, is_required: true }) }} usage={() => 2} />);
    fireEvent.click(screen.getByRole("button", { name: "Option «Pfadi» entfernen" }));
    const choice = screen.getByRole("combobox", { name: "Werte von «Pfadi»" });
    expect(within(choice).queryByRole("option", { name: "Werte leeren" })).toBeNull();
    expect(choice).toHaveValue("o-wolf");
  });

  it("Zahl: Nachkommastellen und Einheit; Ja/Nein hat keine Einstellungen", () => {
    const { unmount } = render(<Harness initial={columnForForm({ id: "kg", title: "Gewicht", value_type: "number", sort_index: 10 })} />);
    fireEvent.change(screen.getByRole("combobox", { name: "Nachkommastellen von Spalte 1" }), { target: { value: "2" } });
    fireEvent.change(screen.getByRole("textbox", { name: "Einheit von Spalte 1" }), { target: { value: "kg" } });
    fireEvent.click(screen.getByRole("switch", { name: "Spalte 1 ist ein Pflichtfeld" }));
    expect(state()).toMatchObject({ decimals: 2, unit: "kg", is_required: true });
    unmount();
    render(<Harness initial={columnForForm({ id: "b", title: "Bezahlt", value_type: "boolean", sort_index: 10 })} />);
    expect(screen.queryByRole("switch")).toBeNull();
  });
});

describe("Speichern einer Auswahl-Spalte", () => {
  it("schickt Einstellungen, Pflicht und das Ziel entfernter Optionen mit", async () => {
    const definition = { id: "list", name: "Material", description: null, is_active: true, is_group_source: false, label_column_id: null, responsible_column_id: null, columns: [gruppe] } as unknown as StructuredListDefinition;
    fetchMock.mockReset();
    fetchMock.mockResolvedValue(definition);
    const column = columnForForm(gruppe);
    column.options = [column.options![0], { key: "neu", label: "Rover" }];
    column.optionMoves = { "o-pfadi": "o-wolf" };
    await updateListDefinition(definition, {
      name: "Material", description: "", is_active: true, is_group_source: false, columns: [column], labelColumn: "", responsibleColumn: "",
    }, { confirmRemove: async () => true, confirmRetype: async () => true });
    const patch = fetchMock.mock.calls.find(([url, init]) => String(url).endsWith("/columns/gruppe") && init?.method === "PATCH");
    expect(JSON.parse(patch![1].body)).toEqual({
      title: "Gruppe", value_type: "choice", is_required: false,
      config: { options: [{ id: "o-wolf", label: "Wölfe" }, { label: "Rover" }] },
      option_moves: { "o-pfadi": "o-wolf", "o-pio": null },
    });
  });
});
