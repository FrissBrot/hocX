import { describe, expect, it } from "vitest";

import { selectionNetRappen, timeLineRappen } from "./billing-selection";

describe("timeLineRappen", () => {
  it("rechnet wie der Server: Stunden-Hundertstel × Satz, kaufmännisch gerundet", () => {
    // 14.50 h × CHF 120.00 = CHF 1'740.00 (870 min → 1450 Hundertstel × 12000 Rp / 100)
    expect(timeLineRappen(870, 12000)).toBe(174000);
    // 7.00 h × CHF 140.00 = CHF 980.00
    expect(timeLineRappen(420, 14000)).toBe(98000);
    // 0.05 h × CHF 0.99 = 4.95 Rp → 5 Rp (0.5 auf)
    expect(timeLineRappen(3, 99)).toBe(5);
    // 0.05 h × CHF 0.89 = 4.45 Rp → 4 Rp
    expect(timeLineRappen(3, 89)).toBe(4);
  });

  it("stimmt mit Minuten × Satz / 60 überein (zweite, unabhängige Formel)", () => {
    for (const minutes of [15, 30, 45, 60, 90, 345, 1440]) {
      for (const rate of [0, 1, 7999, 12000, 13550]) {
        expect(timeLineRappen(minutes, rate)).toBe(Math.floor((minutes * rate + 30) / 60));
      }
    }
  });

  it("lehnt Minuten ohne exakte Hundertstel und ungültige Werte ab", () => {
    expect(timeLineRappen(10, 12000)).toBeNull();
    expect(timeLineRappen(-15, 12000)).toBeNull();
    expect(timeLineRappen(15.5, 12000)).toBeNull();
  });
});

describe("selectionNetRappen", () => {
  const groups = [
    { rate_rappen: 12000, amount_rappen: 174000, entry_ids: ["a", "b", "c", "d"] },
    { rate_rappen: 14000, amount_rappen: 98000, entry_ids: ["e"] },
  ];
  const entries = [
    { id: "a", rounded_minutes: 150 },
    { id: "b", rounded_minutes: 240 },
    { id: "c", rounded_minutes: 360 },
    { id: "d", rounded_minutes: 120 },
    { id: "e", rounded_minutes: 420 },
  ];
  const charges = [
    { id: "x", amount_rappen: 8400 },
    { id: "y", amount_rappen: 23600 },
  ];

  it("summiert ganze Gruppen mit dem Serverbetrag und die Positionen (Mockup: CHF 3'040.00)", () => {
    const total = selectionNetRappen(groups, entries, new Set(["a", "b", "c", "d", "e"]), charges, new Set(["x", "y"]));
    // 1'740.00 + 980.00 + 84.00 + 236.00 = 3'040.00
    expect(total).toBe(304000);
  });

  it("rechnet teilweise gewählte Gruppen einmal je Gruppe", () => {
    // a + c = 510 min = 8.50 h × 120.00 = 1'020.00
    const total = selectionNetRappen(groups, entries, new Set(["a", "c"]), charges, new Set());
    expect(total).toBe(102000);
  });

  it("ohne Auswahl 0, unbekannter Eintrag ergibt null", () => {
    expect(selectionNetRappen(groups, entries, new Set(), charges, new Set())).toBe(0);
    expect(selectionNetRappen([{ rate_rappen: 100, amount_rappen: 0, entry_ids: ["z", "a"] }], entries, new Set(["z"]), [], new Set())).toBeNull();
  });
});
