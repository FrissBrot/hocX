import { afterEach, describe, expect, it, vi } from "vitest";
import { act, fireEvent, render, screen, within } from "@testing-library/react";

import { StructuredListTable } from "./structured-list-table";
import type { StructuredListDefinition, StructuredListEntry } from "@/types/api";

// Feldtypen Zahl, Datum, Auswahl, Ja/Nein, Pflicht und Summen in der Listentabelle (1.17, L2)
afterEach(() => vi.useRealTimers());

const definition = {
  id: "material", name: "Material", label_column_id: null, responsible_column_id: null,
  columns: [
    { id: "name", title: "Name", value_type: "text", sort_index: 10, is_required: true },
    { id: "kg", title: "Gewicht", value_type: "number", sort_index: 20, config: { decimals: 1, unit: "kg" } },
    { id: "bis", title: "Bis", value_type: "date", sort_index: 30 },
    { id: "gruppe", title: "Gruppe", value_type: "choice", sort_index: 40, config: { options: [{ id: "o-wolf", label: "Wölfe" }, { id: "o-pfadi", label: "Pfadi" }] } },
    { id: "bezahlt", title: "Bezahlt", value_type: "boolean", sort_index: 50 },
  ],
} as unknown as StructuredListDefinition;

const entries = [
  { id: "zelt", sort_index: 10, values: { name: { text_value: "Zelt" }, kg: { number_value: 1234.5 }, bis: { date_value: "2026-12-14" }, gruppe: { option_id: "o-pfadi" }, bezahlt: { bool_value: true } } },
  { id: "seil", sort_index: 20, values: { name: { text_value: "Seil" }, kg: { number_value: 9 }, gruppe: { option_id: "o-wolf" } } },
  { id: "alt", sort_index: 30, values: { kg: { number_value: 10 } } },
] as unknown as StructuredListEntry[];

function renderTable(props: Partial<Parameters<typeof StructuredListTable>[0]> = {}) {
  const handlers = { onCreateEntry: vi.fn().mockResolvedValue(true), onUpdateEntry: vi.fn().mockResolvedValue(true), onDeleteEntry: vi.fn() };
  render(<StructuredListTable definition={definition} entries={entries} availableParticipants={[]} availableEvents={[]} masterList showTotals {...handlers} {...props} />);
  return handlers;
}

const bodyRows = () => within(document.querySelector("tbody")!).getAllByRole("row");

describe("Listentabelle mit Feldtypen", () => {
  it("zeigt Werte schweizerisch und die Summe der sichtbaren Einträge", () => {
    renderTable({ editable: false });
    expect(screen.getByText("1’234.5 kg")).toBeInTheDocument();
    expect(screen.getByText("14.12.2026")).toBeInTheDocument();
    expect(screen.getByText("Pfadi")).toBeInTheDocument();
    expect(screen.getByText("Ja")).toBeInTheDocument();
    const totals = document.querySelector(".structured-list-totals")!;
    expect(totals).toHaveTextContent("Summe (3 Einträge)");
    expect(totals).toHaveTextContent("1’253.5 kg");
  });

  it("markiert fehlende Pflichtwerte im Bestand, ohne zu blockieren", () => {
    renderTable({ editable: false });
    const legacy = bodyRows()[2];
    expect(within(legacy).getByText("fehlt")).toBeInTheDocument();
    expect(screen.getByTitle("Pflichtfeld")).toHaveTextContent("*");
  });

  it("speichert Zahl, Datum, Auswahl und Ja/Nein mit dem passenden Wert", async () => {
    const { onUpdateEntry } = renderTable();
    // Editoren laden nach; bis dahin steht der Wert als Text da
    const number = await within(bodyRows()[0]).findByRole("textbox", { name: "Gewicht" });
    vi.useFakeTimers();
    const row = bodyRows()[0];
    expect(number).toHaveValue("1’234.5");
    // Passive Effekte der nachgeladenen Editoren (setText/setInvalid beim Mounten) erst ablaufen lassen
    await act(async () => { await vi.advanceTimersByTimeAsync(0); });
    fireEvent.change(number, { target: { value: "12 kg" } });
    fireEvent.blur(number);
    // Zustand setzt sich nach dem Blur noch in einem Microtask: abwarten statt sofort prüfen (CI-Flake)
    await act(async () => { await vi.advanceTimersByTimeAsync(0); });
    expect(number).toHaveAttribute("aria-invalid", "true");
    fireEvent.change(number, { target: { value: "1 500,25" } });
    fireEvent.keyDown(number, { key: "Enter" });
    await act(async () => { await vi.advanceTimersByTimeAsync(0); });
    expect(number).not.toHaveAttribute("aria-invalid");
    fireEvent.change(within(row).getByRole("combobox", { name: "Gruppe" }), { target: { value: "o-wolf" } });
    fireEvent.click(within(row).getByRole("checkbox", { name: "Bezahlt" }));
    await act(async () => { await vi.advanceTimersByTimeAsync(500); });
    expect(onUpdateEntry).toHaveBeenCalledWith("zelt", { values: {
      kg: { number_value: "1500.25" },
      gruppe: { option_id: "o-wolf" },
      bezahlt: { bool_value: false },
    } });
  });

  it("legt eine neue Zeile erst an, wenn die Pflichtfelder gefüllt sind", async () => {
    const { onCreateEntry } = renderTable();
    fireEvent.click(screen.getByRole("button", { name: /Eintrag hinzufügen/ }));
    const newRow = document.querySelector("tr.event-row-new") as HTMLElement;
    await within(newRow).findByRole("textbox", { name: "Gewicht" });
    vi.useFakeTimers();
    fireEvent.change(within(newRow).getByRole("textbox", { name: "Gewicht" }), { target: { value: "3" } });
    fireEvent.blur(within(newRow).getByRole("textbox", { name: "Gewicht" }));
    await act(async () => { await vi.advanceTimersByTimeAsync(0); });
    await act(async () => { await vi.advanceTimersByTimeAsync(600); });
    expect(onCreateEntry).not.toHaveBeenCalled();
    expect(screen.getByRole("status")).toHaveTextContent("sobald die Pflichtfelder ausgefüllt sind: Name");
    fireEvent.change(within(newRow).getAllByPlaceholderText("Wert")[0], { target: { value: "Blache" } });
    await act(async () => { await vi.advanceTimersByTimeAsync(600); });
    expect(onCreateEntry).toHaveBeenCalledWith({ sort_index: 40, values: { name: { text_value: "Blache" }, kg: { number_value: "3" } } });
  });

  it("sortiert Zahlen numerisch und Auswahl in Optionsreihenfolge, Leere zuletzt", () => {
    const { rerender } = render(<StructuredListTable definition={definition} entries={entries} availableParticipants={[]} availableEvents={[]} editable={false}
      sortByColumn="kg" sortDirection="asc" onCreateEntry={vi.fn()} onUpdateEntry={vi.fn()} onDeleteEntry={vi.fn()} />);
    expect(bodyRows().map((row) => row.textContent)).toEqual([expect.stringContaining("Seil"), expect.stringContaining("10.0 kg"), expect.stringContaining("Zelt")]);
    rerender(<StructuredListTable definition={definition} entries={entries} availableParticipants={[]} availableEvents={[]} editable={false}
      sortByColumn="gruppe" sortDirection="desc" onCreateEntry={vi.fn()} onUpdateEntry={vi.fn()} onDeleteEntry={vi.fn()} />);
    // absteigend: Pfadi (2. Option) vor Wölfe, ohne Wert zuletzt
    expect(bodyRows().map((row) => row.textContent)).toEqual([expect.stringContaining("Zelt"), expect.stringContaining("Seil"), expect.stringContaining("10.0 kg")]);
  });

  it("sortiert per Knopf im Spaltenkopf (Tastatur)", () => {
    const onHeaderSort = vi.fn();
    renderTable({ editable: false, onHeaderSort });
    fireEvent.click(screen.getByRole("button", { name: /Gewicht/ }));
    expect(onHeaderSort).toHaveBeenCalledWith("kg");
  });

  it("Protokoll-Block (1.17, L3): Filter über die Option bzw. Ja/Nein, Summe nur der gefilterten Einträge", () => {
    renderTable({ editable: false, masterList: false, rowFilter: { column: "gruppe", optionId: "o-wolf" } });
    expect(bodyRows().map((row) => row.textContent)).toEqual([expect.stringContaining("Seil")]);
    expect(document.querySelector(".structured-list-totals")).toHaveTextContent("9.0 kg");
  });

  it("Protokoll-Block (1.17, L3): Ja/Nein-Filter «Nein» zeigt Einträge ohne Haken", () => {
    renderTable({ editable: false, masterList: false, showTotals: false, rowFilter: { column: "bezahlt", bool: false } });
    expect(bodyRows()).toHaveLength(2);
    expect(document.querySelector(".structured-list-totals")).toBeNull();
  });
});
