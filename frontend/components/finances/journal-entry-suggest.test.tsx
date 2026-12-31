import { describe, expect, it } from "vitest";

import type { FinanceBook } from "@/types/api";

import { bookNamedInText } from "./journal-entry-modal";

function book(id: string, name: string): FinanceBook {
  return { id, name, method: "double", chart: "jugendverein", currency: "CHF", is_default: false, is_archived: false, created_at: "2026-01-01" };
}

describe("bookNamedInText (Vorschlag «Als Umbuchung buchen?», Design 1.19 Nr. 90)", () => {
  const books = [book("b2", "Lagerkasse"), book("b3", "LK")];

  it("findet ein anderes Buch, dessen Name im Text steht (ohne Gross-/Kleinschreibung)", () => {
    expect(bookNamedInText("An Lagerkasse", books)?.id).toBe("b2");
    expect(bookNamedInText("vorschuss LAGERKASSE sommer", books)?.id).toBe("b2");
  });

  it("schlägt nichts vor ohne Treffer, bei leerem Text und bei sehr kurzen Buchnamen", () => {
    expect(bookNamedInText("Mitgliederbeitrag 2027", books)).toBeNull();
    expect(bookNamedInText("   ", books)).toBeNull();
    expect(bookNamedInText("LK Material", books)).toBeNull();
  });
});
