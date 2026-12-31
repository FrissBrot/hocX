import { afterEach, describe, expect, it } from "vitest";

import { todoDoneLabel } from "./protocol-todo-display";

const t = (_key: string, values?: Record<string, string | number>) => `Erledigt ${values?.date}`;
const originalTz = process.env.TZ;

afterEach(() => {
  if (originalTz === undefined) delete process.env.TZ;
  else process.env.TZ = originalTz;
});

describe("todoDoneLabel: Schweizer Kalendertag, unabhängig von der Zeitzone des Geräts/Servers", () => {
  // 23:30 UTC am 8.12. = 00:30 am 9.12. in der Schweiz
  const completedAt = "2026-12-08T23:30:00Z";

  it("Server/Gerät in UTC: trotzdem 09.12.", () => {
    process.env.TZ = "UTC";
    expect(todoDoneLabel(completedAt, t)).toBe("Erledigt 09.12.");
  });

  it("Gerät in Übersee: trotzdem 09.12.", () => {
    process.env.TZ = "America/Los_Angeles";
    expect(todoDoneLabel(completedAt, t)).toBe("Erledigt 09.12.");
  });

  it("Sommerzeit: 22:30 UTC am 30.6. = 00:30 am 1.7.", () => {
    process.env.TZ = "UTC";
    expect(todoDoneLabel("2026-06-30T22:30:00Z", t)).toBe("Erledigt 01.07.");
  });
});
