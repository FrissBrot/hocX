import { describe, expect, it } from "vitest";

import { payableRounding, rateAt, ratePercent } from "@/components/finances/vat-format";

describe("ratePercent", () => {
  it("formatiert Basispunkte ohne überflüssige Nullen", () => {
    expect(ratePercent(810)).toBe("8.1");
    expect(ratePercent(800)).toBe("8");
    expect(ratePercent(260)).toBe("2.6");
    expect(ratePercent(5)).toBe("0.05");
  });
});

describe("payableRounding", () => {
  it("rundet kaufmännisch auf 5 Rappen (wie der Server)", () => {
    expect([0, 1, 2, 3, 4, 5].map(payableRounding)).toEqual([0, -1, -2, 2, 1, 0]);
    expect(48_523 + payableRounding(48_523)).toBe(48_525);
    expect(23_092 + payableRounding(23_092)).toBe(23_090);
    for (let gross = 0; gross < 1000; gross++) {
      const r = payableRounding(gross);
      expect((gross + r) % 5).toBe(0);
      expect(Math.abs(r)).toBeLessThanOrEqual(2);
      // Referenz: auf 0.05 runden (Hälfte kann bei ganzen Rappen nicht vorkommen)
      expect(gross + r).toBe(Math.round(gross / 5) * 5);
    }
  });
});

describe("rateAt", () => {
  const rates = [
    { code: "normal", rate_bp: 770, valid_from: "2018-01-01" },
    { code: "normal", rate_bp: 810, valid_from: "2024-01-01" },
    { code: "reduced", rate_bp: 260, valid_from: "2024-01-01" },
  ];
  it("wählt den am Datum gültigen Satz (Satzgrenze)", () => {
    expect(rateAt(rates, "normal", "2023-12-31")).toBe(770);
    expect(rateAt(rates, "normal", "2024-01-01")).toBe(810);
    expect(rateAt(rates, "reduced", "2023-12-31")).toBeNull();
    expect(rateAt(rates, "normal", "2017-12-31")).toBeNull();
  });
});
