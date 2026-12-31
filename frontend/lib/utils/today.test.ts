import { describe, expect, it } from "vitest";

import { todayIsoZurich } from "./today";

describe("todayIsoZurich", () => {
  it("nimmt den Schweizer Kalendertag, nicht den UTC-Tag (Winter, 00:30 Uhr)", () => {
    expect(todayIsoZurich(new Date("2026-12-30T23:30:00Z"))).toBe("2026-12-31");
  });
  it("nimmt im Sommer (UTC+2) ab 22 Uhr UTC schon den Folgetag", () => {
    expect(todayIsoZurich(new Date("2026-06-30T22:30:00Z"))).toBe("2026-07-01");
  });
  it("mittags stimmen beide Tage überein", () => {
    expect(todayIsoZurich(new Date("2026-03-10T12:00:00Z"))).toBe("2026-03-10");
  });
});
