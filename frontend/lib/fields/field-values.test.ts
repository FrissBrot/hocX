import { describe, expect, it } from "vitest";

import {
  compareTyped,
  displayText,
  formatFieldNumber,
  formatNumber,
  isEmptyValue,
  missingRequired,
  numberInputText,
  parseNumberInput,
  totalOf,
} from "./field-values";
import { canConvert } from "./can-convert";
import { looksLike } from "./looks-like";

const words = { yes: "Ja", no: "Nein" };
const gewicht = { value_type: "number" as const, config: { decimals: 1, unit: "kg" } };
const gruppe = { value_type: "choice" as const, config: { options: [{ id: "a1b2", label: "Pfadi" }, { id: "c3d4", label: "Wölfe" }] } };

describe("Feldwerte im Frontend (gleiche Regeln wie das Backend)", () => {
  it("formatiert Zahlen fest schweizerisch", () => {
    expect(formatNumber("1234567.5")).toBe("1’234’567.5");
    expect(formatNumber("1234.50")).toBe("1’234.5");
    expect(formatNumber("-1234.5", { decimals: 2, unit: "CHF" })).toBe("-1’234.50 CHF");
    expect(formatNumber("2.25", { decimals: 1 })).toBe("2.3");
    expect(formatNumber("-2.25", { decimals: 1 })).toBe("-2.3");
    expect(formatNumber("-0.004", { decimals: 2 })).toBe("0.00");
    expect(formatFieldNumber(gewicht, "12")).toBe("12.0 kg");
    expect(numberInputText({ number_value: 1234.5 })).toBe("1’234.5");
  });

  it("liest Zahleingaben wie parse_number", () => {
    for (const [input, expected] of [["1234", "1234"], ["1234,5", "1234.5"], ["1'234.50", "1234.50"], ["1’234.50", "1234.50"], ["1 234,50", "1234.50"], ["-12", "-12"], ["0.5", "0.5"], ["", ""]]) {
      expect(parseNumberInput(input)).toBe(expected);
    }
    for (const bad of ["0791234567", "08000", "+41", "12 kg", "abc", "1.23456", "1000000000000", "12%"]) {
      expect(parseNumberInput(bad)).toBeNull();
    }
  });

  it("zeigt Datum, Auswahl und Ja/Nein", () => {
    expect(displayText({ value_type: "date" }, { date_value: "2026-12-14" }, words)).toBe("14.12.2026");
    expect(displayText(gruppe, { option_id: "c3d4" }, words)).toBe("Wölfe");
    expect(displayText(gruppe, { option_id: "weg" }, words)).toBe("");
    expect(displayText({ value_type: "boolean" }, { bool_value: true }, words)).toBe("Ja");
    expect(displayText({ value_type: "boolean" }, {}, words)).toBe("Nein");
  });

  it("kennt leere Werte und fehlende Pflichtfelder", () => {
    expect(isEmptyValue(gewicht, { number_value: 0 })).toBe(false);
    expect(isEmptyValue(gewicht, {})).toBe(true);
    expect(isEmptyValue({ value_type: "boolean" }, { bool_value: false })).toBe(true);
    const fields = [
      { id: "n", value_type: "text" as const, is_required: true },
      { id: "b", value_type: "boolean" as const, is_required: true },
      { id: "g", ...gruppe, is_required: true },
    ];
    expect(missingRequired(fields, { g: { option_id: "a1b2" } }).map((field) => field.id)).toEqual(["n"]);
  });

  it("sortiert typisiert", () => {
    expect(compareTyped(gewicht, { number_value: 9 }, { number_value: 10 })).toBeLessThan(0);
    expect(compareTyped(gewicht, { number_value: 9 }, {})).toBeNull();
    expect(compareTyped({ value_type: "date" }, { date_value: "2026-01-02" }, { date_value: "2025-12-31" })).toBeGreaterThan(0);
    // Optionsreihenfolge statt Alphabet
    expect(compareTyped(gruppe, { option_id: "c3d4" }, { option_id: "a1b2" })).toBeGreaterThan(0);
    expect(compareTyped({ value_type: "boolean" }, { bool_value: true }, {})).toBeLessThan(0);
  });

  it("summiert exakt", () => {
    expect(totalOf(gewicht, [{ number_value: 0.1 }, { number_value: 0.2 }, {}, { number_value: "1000000" }])).toEqual({ total: "1000000.3", count: 3 });
    expect(totalOf({ value_type: "text" }, [])).toBeNull();
  });

  it("erkennt Textspalten, die nach Zahl oder Datum aussehen", () => {
    expect(looksLike(["12", "1’200.50", ""])).toBe("number");
    expect(looksLike(["1.2.2026", "14.12.2026"])).toBe("date");
    expect(looksLike(["8000", "Zürich"])).toBeNull();
    expect(looksLike(["0791234567"])).toBeNull();
    // Postleitzahlen und Nummern: nie als Zahl vorschlagen (Entscheid F9)
    expect(looksLike(["8000", "3011"], "PLZ")).toBeNull();
    expect(looksLike(["12", "13"], "Mitglieder-Nr.")).toBeNull();
    expect(looksLike(["12", "13"], "Anzahl")).toBe("number");
    expect(looksLike(["2026-01-31"])).toBe("date");
  });

  it("kennt die umwandelbaren Typwechsel", () => {
    expect(canConvert("text", "number")).toBe(true);
    expect(canConvert("text", "choice")).toBe(true);
    expect(canConvert("boolean", "text")).toBe(true);
    expect(canConvert("number", "date")).toBe(false);
    expect(canConvert("text", "participant")).toBe(false);
    expect(canConvert("text", "text")).toBe(false);
  });
});
