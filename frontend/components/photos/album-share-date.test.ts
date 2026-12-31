import { afterEach, describe, expect, it } from "vitest";

import { formatShareDate } from "./album-share-modal";

const originalTz = process.env.TZ;

afterEach(() => {
  if (originalTz === undefined) delete process.env.TZ;
  else process.env.TZ = originalTz;
});

describe("formatShareDate: Schweizer Kalendertag, unabhängig von der Zeitzone des Geräts", () => {
  // 23:30 UTC am 8.12. = 00:30 am 9.12. in der Schweiz
  const invitedAt = "2026-12-08T23:30:00Z";

  it("Gerät in UTC: trotzdem 9. Dez. 2026", () => {
    process.env.TZ = "UTC";
    expect(formatShareDate(invitedAt, "de")).toContain("9");
  });

  it("Gerät in Übersee: trotzdem 9. Dez. 2026", () => {
    process.env.TZ = "America/Los_Angeles";
    expect(formatShareDate(invitedAt, "de")).toContain("9");
  });
});
