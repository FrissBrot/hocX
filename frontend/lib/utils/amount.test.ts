import { describe, expect, it } from "vitest";

import { parseAmountToRappen } from "./amount";

describe("parseAmountToRappen", () => {
  it("liest Franken mit Tausendertrenner und Komma", () => {
    expect(parseAmountToRappen("1'234.50")).toBe(123450);
    expect(parseAmountToRappen("12,5")).toBe(1250);
    expect(parseAmountToRappen("0.05")).toBe(5);
    expect(parseAmountToRappen("19.99")).toBe(1999);
  });

  it("lehnt Unlesbares ab statt still zu kürzen", () => {
    expect(parseAmountToRappen("12.5abc")).toBeNull();
    expect(parseAmountToRappen("1,234.50")).toBeNull();
    expect(parseAmountToRappen("1.005")).toBeNull();
    expect(parseAmountToRappen("0")).toBeNull();
    expect(parseAmountToRappen("")).toBeNull();
  });
});
