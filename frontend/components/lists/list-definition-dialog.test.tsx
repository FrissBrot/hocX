import { act, fireEvent, render, screen, within } from "@testing-library/react";
import { beforeEach, describe, expect, it, vi } from "vitest";

// Dialog «Liste bearbeiten» (1.13): Typ-Menü, «⋯»-Menü, Alt+Pfeil, Typwechsel mit Rückgängig,
// Rollen eingeklappt unter «Erweitert» mit «Automatisch · <Spalte>».
vi.mock("@/lib/api/client", () => ({ browserApiFetch: vi.fn(() => Promise.resolve([])), browserApiBaseUrl: "", ApiError: class extends Error {} }));
vi.mock("@/contexts/toast-context", () => ({ useToast: () => vi.fn() }));
vi.mock("@/contexts/confirm-context", () => ({ useConfirm: () => vi.fn(() => Promise.resolve(true)) }));
vi.mock("@/contexts/participant-date-context", () => ({ useParticipantSelectable: () => () => true }));
vi.mock("@/components/documents/export-dialog", () => ({ DocumentExportDialog: () => null }));
vi.mock("@/lib/hooks/use-historical-list", () => ({
  useHistoricalList: () => ({ mode: "live", availableCycles: [], definition: null, entries: [], isLoading: false }),
}));

import { browserApiFetch } from "@/lib/api/client";
import type { StructuredListDefinition, StructuredListEntry } from "@/types/api";

import { ListManager } from "./list-manager";

const aemtli = {
  id: "aemtli", tenant_id: "t", name: "Ämtli", description: null, is_active: true, is_group_source: false, content_version: 1,
  // wie vom Backend beim Anlegen gesetzt: gleich der automatischen Wahl
  created_at: "", updated_at: "", label_column_id: "c1", responsible_column_id: "c2",
  columns: [
    { id: "c1", title: "Ämtli", value_type: "text", sort_index: 10 },
    { id: "c2", title: "Verantwortlich", value_type: "participants", sort_index: 20 },
    { id: "c3", title: "Ort", value_type: "text", sort_index: 30 },
  ],
} as StructuredListDefinition;

async function openEditDialog() {
  render(<ListManager initialLists={[aemtli]} initialEntriesByList={{ aemtli: [] }} availableParticipants={[]} availableEvents={[]} />);
  fireEvent.click(screen.getByRole("button", { name: "Aktionen" }));
  fireEvent.click(screen.getByRole("menuitem", { name: "Bearbeiten" }));
  // Der Dialog lädt beim ersten Öffnen nach (Budget der Listen-Seite)
  return screen.findByRole("dialog", { name: "Liste bearbeiten" });
}

const titles = (dialog: HTMLElement) =>
  within(dialog).getAllByRole("textbox", { name: /^Titel von Spalte/ }).map((input) => (input as HTMLInputElement).value);

describe("Dialog «Liste bearbeiten»", () => {
  beforeEach(() => {
    vi.spyOn(window, "requestAnimationFrame").mockImplementation((callback) => {
      callback(0);
      return 0;
    });
  });

  it("wählt den Datentyp im Menü mit Erklärung und bietet Rückgängig an", async () => {
    const dialog = await openEditDialog();
    const trigger = within(dialog).getByRole("button", { name: "Datentyp von Spalte 3: Freier Text" });
    fireEvent.keyDown(trigger, { key: "ArrowDown" });
    const menu = screen.getByRole("menu", { name: "Datentyp von Spalte 3" });
    expect(within(menu).getByText("Verweis auf einen Termin")).toBeInTheDocument();
    expect(within(menu).getByText(/andere Wechsel leeren die bisherigen Werte/)).toBeInTheDocument();
    expect(within(menu).getByRole("menuitemradio", { name: /Freier Text/ })).toHaveAttribute("aria-checked", "true");
    fireEvent.click(within(menu).getByRole("menuitemradio", { name: /Ein Termin/ }));
    expect(within(dialog).getByRole("button", { name: "Datentyp von Spalte 3: Ein Termin" })).toBeInTheDocument();
    expect(within(dialog).getByText(/1 Spalte bekommt einen neuen Datentyp/)).toBeInTheDocument();
    fireEvent.click(within(dialog).getByRole("button", { name: "Rückgängig" }));
    expect(within(dialog).getByRole("button", { name: "Datentyp von Spalte 3: Freier Text" })).toBeInTheDocument();
    expect(within(dialog).queryByRole("button", { name: "Rückgängig" })).toBeNull();
  });

  it("verschiebt Spalten mit Alt+Pfeil und über das «⋯»-Menü", async () => {
    const dialog = await openEditDialog();
    const first = within(dialog).getByRole("textbox", { name: "Titel von Spalte 1" });
    expect(first).toHaveAttribute("aria-keyshortcuts", "Alt+ArrowUp Alt+ArrowDown");
    fireEvent.keyDown(first, { key: "ArrowDown", altKey: true });
    expect(titles(dialog)).toEqual(["Verantwortlich", "Ämtli", "Ort"]);
    // Der Fokus bleibt auf dem verschobenen Titelfeld
    expect(document.activeElement).toHaveValue("Ämtli");

    fireEvent.click(within(dialog).getByRole("button", { name: "Weitere Aktionen für «Ort»" }));
    const menu = screen.getByRole("menu", { name: "Weitere Aktionen für «Ort»" });
    expect(within(menu).getByRole("menuitem", { name: "Nach unten" })).toBeDisabled();
    fireEvent.click(within(menu).getByRole("menuitem", { name: "Nach oben" }));
    expect(titles(dialog)).toEqual(["Verantwortlich", "Ort", "Ämtli"]);

    fireEvent.click(within(dialog).getByRole("button", { name: "Weitere Aktionen für «Ort»" }));
    fireEvent.click(within(screen.getByRole("menu", { name: "Weitere Aktionen für «Ort»" })).getByRole("menuitem", { name: "Spalte entfernen" }));
    expect(titles(dialog)).toEqual(["Verantwortlich", "Ämtli"]);
  });

  it("zeigt die Rollen eingeklappt mit «Automatisch · <Spalte>» und ohne Badges in den Titeln", async () => {
    const dialog = await openEditDialog();
    const toggle = within(dialog).getByRole("button", { name: /Erweitert: Rollen der Spalten/ });
    expect(toggle).toHaveAttribute("aria-expanded", "false");
    expect(toggle).toHaveTextContent("Bezeichnung: Automatisch · Ämtli · Verantwortliche: Automatisch · Verantwortlich");
    expect(within(dialog).queryByRole("radiogroup", { name: "Bezeichnung" })).toBeNull();
    fireEvent.click(toggle);
    const label = within(dialog).getByRole("radiogroup", { name: "Bezeichnung" });
    const auto = within(label).getByRole("radio", { name: /Automatisch/ });
    expect(auto).toHaveAttribute("aria-checked", "true");
    act(() => auto.focus());
    fireEvent.keyDown(auto, { key: "ArrowRight" });
    expect(within(label).getByRole("radio", { name: "Ämtli" })).toHaveAttribute("aria-checked", "true");
    // Personen-Spalte ist keine Bezeichnung, Textspalten nicht verantwortlich
    expect(within(label).queryByRole("radio", { name: "Verantwortlich" })).toBeNull();
    const responsible = within(dialog).getByRole("radiogroup", { name: "Verantwortliche" });
    expect(within(responsible).getAllByRole("radio").map((radio) => radio.textContent)).toEqual(["Automatisch · Verantwortlich", "Verantwortlich"]);
  });

  it("hat «Aktiv» und «Quelle der Gruppenstatistik» in den Einstellungen", async () => {
    const dialog = await openEditDialog();
    const settings = within(dialog).getByRole("complementary", { name: "Vorschau und Einstellungen" });
    expect(within(settings).getByRole("switch", { name: "Aktiv" })).toBeChecked();
    expect(within(settings).getByRole("switch", { name: "Quelle der Gruppenstatistik" })).not.toBeChecked();
  });

  it("schlägt für Zahlen-Text die Umwandlung vor und zeigt die Vorschau mit Zählung (L4)", async () => {
    const entries = ["12", "3,5", "1’200"].map((text, index) => ({
      id: `e${index}`, list_definition_id: "aemtli", sort_index: index, values: { c3: { text_value: text } },
    })) as unknown as StructuredListEntry[];
    vi.mocked(browserApiFetch).mockImplementation((path: string) => Promise.resolve(path.includes("/convert/preview") ? {
      target: "number", total: 3, filled: 3, convertible: 2, failing: 1, empty: 0,
      examples: [{ text: "3,5", result: "3.5" }], failing_examples: ["viel"], options: [], too_many_options: false, locked: false,
    } : []) as never);
    render(<ListManager initialLists={[aemtli]} initialEntriesByList={{ aemtli: entries }} availableParticipants={[]} availableEvents={[]} />);
    fireEvent.click(screen.getByRole("button", { name: "Aktionen" }));
    fireEvent.click(screen.getByRole("menuitem", { name: "Bearbeiten" }));
    const dialog = await screen.findByRole("dialog", { name: "Liste bearbeiten" });
    // Nur ein Hinweis, nichts automatisch (Entscheid F9)
    expect(within(dialog).getByText("Diese Spalte sieht nach Zahlen aus – umwandeln?")).toBeInTheDocument();
    expect(within(dialog).getByRole("button", { name: "Datentyp von Spalte 3: Freier Text" })).toBeInTheDocument();
    await act(async () => {
      fireEvent.click(within(dialog).getByRole("button", { name: "In Zahl umwandeln" }));
    });
    expect(await within(dialog).findByText("2 Werte passen")).toBeInTheDocument();
    expect(within(dialog).getByText("1 Wert passt nicht")).toBeInTheDocument();
    expect(within(dialog).getByText("viel")).toBeInTheDocument();
    expect(vi.mocked(browserApiFetch)).toHaveBeenCalledWith("/api/lists/aemtli/columns/c3/convert/preview", expect.objectContaining({ method: "POST" }));
  });

  it("zeigt Stufe, Hinweis «Prüfen, ob vertraulich» und öffnet «Stufe ändern» (1.18, P5)", async () => {
    render(<ListManager initialLists={[{ ...aemtli, review_hint: true }]} initialEntriesByList={{ aemtli: [] }} availableParticipants={[]} availableEvents={[]} />);
    // Hinweis in der Übersicht (Reiter der Liste)
    expect(screen.getAllByText("Prüfen, ob vertraulich").length).toBeGreaterThan(0);
    fireEvent.click(screen.getByRole("button", { name: "Aktionen" }));
    fireEvent.click(screen.getByRole("menuitem", { name: "Bearbeiten" }));
    const dialog = await screen.findByRole("dialog", { name: "Liste bearbeiten" });
    expect(within(dialog).getByText(/heiklen Angaben/)).toBeInTheDocument();
    fireEvent.click(within(dialog).getByRole("button", { name: "Stufe ändern" }));
    const levelDialog = await screen.findByRole("dialog", { name: "Stufe ändern" });
    fireEvent.click(within(levelDialog).getByRole("radio", { name: "Vertraulich" }));
    vi.mocked(browserApiFetch).mockResolvedValueOnce({ ...aemtli, classification: 2 } as never);
    await act(async () => {
      fireEvent.click(within(levelDialog).getByRole("button", { name: "Stufe speichern" }));
    });
    expect(vi.mocked(browserApiFetch)).toHaveBeenCalledWith("/api/lists/aemtli/classification", expect.objectContaining({ method: "PUT" }));
    expect(within(dialog).getAllByText("Vertraulich").length).toBeGreaterThan(0);
  });
});
