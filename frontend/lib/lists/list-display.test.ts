import { describe, expect, it } from "vitest";

import { hasPersonColumn, labelColumnOf, listRowFilter, matchesRowFilter, resolveListDisplay, responsibleColumnOf } from "./list-display";

const text = (id: string, sort_index: number) => ({ id, value_type: "text" as const, sort_index });
const people = (id: string, sort_index: number) => ({ id, value_type: "participants" as const, sort_index });
const event = (id: string, sort_index: number) => ({ id, value_type: "event" as const, sort_index });

describe("resolveListDisplay", () => {
  it("nimmt automatisch die Zuordnung nur mit Personen-Spalte", () => {
    expect(resolveListDisplay(null, [text("a", 1), people("b", 2)])).toBe("assignment");
    expect(resolveListDisplay(undefined, [text("a", 1), text("b", 2)])).toBe("table");
  });

  it("zeigt eine Liste ohne Personen nie als Zuordnung (Fehlerfall Materialliste)", () => {
    expect(resolveListDisplay("assignment", [text("a", 1), event("b", 2)])).toBe("table");
    expect(hasPersonColumn([text("a", 1)])).toBe(false);
  });

  it("respektiert die gewählte Tabelle und ignoriert unbekannte Werte", () => {
    expect(resolveListDisplay("table", [people("b", 1)])).toBe("table");
    expect(resolveListDisplay("karten", [people("b", 1)])).toBe("assignment");
  });
});

describe("Rollen «Automatisch»", () => {
  const columns = [people("p", 10), event("e", 20), text("t", 30), people("q", 40)];

  it("Verantwortliche: Rolle der Liste, sonst erste Personen-Spalte", () => {
    expect(responsibleColumnOf(columns, "q")?.id).toBe("q");
    expect(responsibleColumnOf(columns, "t")?.id).toBe("p");
    expect(responsibleColumnOf(columns, null)?.id).toBe("p");
    expect(responsibleColumnOf([text("t", 1)], null)).toBeNull();
  });

  it("Bezeichnung: Rolle, sonst erste Text-/Termin-Spalte, nie die Zuordnungsspalte", () => {
    expect(labelColumnOf(columns, "t")?.id).toBe("t");
    expect(labelColumnOf(columns, null)?.id).toBe("e");
    expect(labelColumnOf([people("p", 1), people("q", 2)], null, "p")?.id).toBe("q");
  });
});

describe("listRowFilter / matchesRowFilter (1.17, L3)", () => {
  it("liest Option, Ja/Nein und Text aus der Block-Konfiguration", () => {
    expect(listRowFilter({})).toBeNull();
    expect(listRowFilter({ linked_list_filter_column: "k" })).toBeNull();
    expect(listRowFilter({ linked_list_filter_column: "k", linked_list_filter_option_id: "opt1" })).toEqual({ column: "k", optionId: "opt1", bool: undefined, text: undefined });
    expect(listRowFilter({ linked_list_filter_column: "k", linked_list_filter_bool: false })?.bool).toBe(false);
    expect(listRowFilter({ linked_list_filter_column: "k", linked_list_filter_text: " zelt " })?.text).toBe(" zelt ");
  });

  it("vergleicht Auswahl über die ID, Ja/Nein über den Wert, sonst Text enthält", () => {
    expect(matchesRowFilter({ column: "k", optionId: "opt1" }, "choice", { option_id: "opt1" }, () => "")).toBe(true);
    expect(matchesRowFilter({ column: "k", optionId: "opt1" }, "choice", { option_id: "opt2" }, () => "opt1")).toBe(false);
    expect(matchesRowFilter({ column: "k", bool: false }, "boolean", {}, () => "")).toBe(true);
    expect(matchesRowFilter({ column: "k", bool: true }, "boolean", {}, () => "")).toBe(false);
    expect(matchesRowFilter({ column: "k", bool: true }, "boolean", { bool_value: true }, () => "")).toBe(true);
    expect(matchesRowFilter({ column: "k", text: "1’234" }, "number", { number_value: 1234 }, () => "1’234.00")).toBe(true);
  });
});
