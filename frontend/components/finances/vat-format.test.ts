import { describe, expect, it } from "vitest";

import { ratePercent } from "./vat-format";

describe("ratePercent (MWST-Satz in Basispunkten)", () => {
  it("zeigt Schweizer Sätze ohne überflüssige Nullen", () => {
    expect(ratePercent(810)).toBe("8.1");
    expect(ratePercent(260)).toBe("2.6");
    expect(ratePercent(380)).toBe("3.8");
    expect(ratePercent(800)).toBe("8");
    expect(ratePercent(0)).toBe("0");
    expect(ratePercent(5)).toBe("0.05");
    expect(ratePercent(10000)).toBe("100");
  });
});
