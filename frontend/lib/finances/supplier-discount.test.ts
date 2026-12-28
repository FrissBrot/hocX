import { describe, expect, it } from "vitest";

import { parseDiscountBp } from "./supplier-discount";

describe("Skonto-Satz (Lieferantenrechnung)", () => {
  it("rechnet Prozent in Basispunkte", () => {
    expect(parseDiscountBp("2")).toBe(200);
    expect(parseDiscountBp("2,5")).toBe(250);
    expect(parseDiscountBp(" 1.25 ")).toBe(125);
    expect(parseDiscountBp("20")).toBe(2000);
  });
  it("leer und 0 heissen kein Skonto", () => {
    expect(parseDiscountBp("")).toBeNull();
    expect(parseDiscountBp("0")).toBeNull();
  });
  it("verwirft Ungültiges nicht still, sondern meldet es", () => {
    for (const text of ["abc", "2%", "-2", "2.555", "20.01", "100", "1e2"]) expect(parseDiscountBp(text)).toBeUndefined();
  });
});
