import { describe, expect, it } from "vitest";

import { vatPeriodRange } from "@/components/finances/vat-period";

const base = { year: 2027, quarter: 1, semester: 1, from: "", to: "" };

describe("vatPeriodRange", () => {
  it("Quartale mit echtem Monatsende", () => {
    expect(vatPeriodRange({ ...base, kind: "quarter", quarter: 1 })).toEqual({ from: "2027-01-01", to: "2027-03-31" });
    expect(vatPeriodRange({ ...base, kind: "quarter", quarter: 2 })).toEqual({ from: "2027-04-01", to: "2027-06-30" });
    expect(vatPeriodRange({ ...base, kind: "quarter", quarter: 4 })).toEqual({ from: "2027-10-01", to: "2027-12-31" });
    expect(vatPeriodRange({ ...base, year: 2028, kind: "quarter", quarter: 1 })).toEqual({ from: "2028-01-01", to: "2028-03-31" });
  });
  it("Semester", () => {
    expect(vatPeriodRange({ ...base, kind: "semester", semester: 1 })).toEqual({ from: "2027-01-01", to: "2027-06-30" });
    expect(vatPeriodRange({ ...base, kind: "semester", semester: 2 })).toEqual({ from: "2027-07-01", to: "2027-12-31" });
  });
  it("Jahr", () => {
    expect(vatPeriodRange({ ...base, kind: "year" })).toEqual({ from: "2027-01-01", to: "2027-12-31" });
  });
  it("frei: gültig, leer oder Ende vor Beginn", () => {
    expect(vatPeriodRange({ ...base, kind: "free", from: "2027-02-01", to: "2027-02-28" })).toEqual({ from: "2027-02-01", to: "2027-02-28" });
    expect(vatPeriodRange({ ...base, kind: "free", from: "", to: "2027-02-28" })).toBeNull();
    expect(vatPeriodRange({ ...base, kind: "free", from: "2027-03-01", to: "2027-02-28" })).toBeNull();
  });
});
