import { describe, expect, it } from "vitest";

import { hasPersonColumn, labelColumnOf, resolveListDisplay, responsibleColumnOf } from "./list-display";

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
