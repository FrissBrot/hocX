import { describe, expect, it } from "vitest";

import { parseFeeRappen, parseThresholdRappen } from "./reminder-fees";

describe("Mahngebühr und Überzahlungs-Schwelle", () => {
  it("rechnet Franken in Rappen und rundet Gebühren auf 5 Rappen", () => {
    expect(parseFeeRappen("5")).toBe(500);
    expect(parseFeeRappen("5,00")).toBe(500);
    expect(parseFeeRappen("1'000")).toBe(100_000);
    expect(parseFeeRappen("1.12")).toBe(110);
    expect(parseThresholdRappen("2.50")).toBe(250);
  });
  it("leer und 0 heissen keine Gebühr", () => {
    for (const text of ["", " ", "0", "0.00", "0,0"]) {
      expect(parseFeeRappen(text)).toBe(0);
      expect(parseThresholdRappen(text)).toBe(0);
    }
  });
  it("verwirft Ungültiges und Zuhohes nicht still zu 0 oder zur Obergrenze", () => {
    for (const text of ["abc", "5 Fr.", "-5", "1.005", "1000.05", "1e3"]) expect(parseFeeRappen(text)).toBeNull();
    expect(parseThresholdRappen("100.01")).toBeNull();
    expect(parseThresholdRappen("x")).toBeNull();
  });
});
