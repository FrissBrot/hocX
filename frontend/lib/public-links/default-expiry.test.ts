import { describe, expect, it } from "vitest";

import { DEFAULT_LINK_VALIDITY_DAYS, defaultLinkExpiryDate } from "./default-expiry";

describe("defaultLinkExpiryDate", () => {
  it("liegt 90 Tage nach dem heutigen lokalen Tag", () => {
    expect(DEFAULT_LINK_VALIDITY_DAYS).toBe(90);
    expect(defaultLinkExpiryDate(new Date(2026, 10, 28, 15, 30))).toBe("2027-02-26");
  });

  it("rechnet über Monats- und Jahresgrenzen", () => {
    expect(defaultLinkExpiryDate(new Date(2027, 11, 31, 23, 59))).toBe("2028-03-30");
  });
});
