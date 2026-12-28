import { describe, expect, it, vi } from "vitest";

vi.mock("@/lib/api/client", async (importOriginal) => ({ ...(await importOriginal<typeof import("@/lib/api/client")>()) }));

import { todayIso as billingToday } from "./project-billing-view";
import { todayIso as supplierToday } from "./supplier-invoices-view";

describe("«heute» in Lieferantenrechnungen und Projekt-Verrechnung (1.19)", () => {
  it("ist der Schweizer Kalendertag, auch kurz nach Mitternacht", () => {
    // 23:30 UTC am 27.12. = 00:30 Uhr am 28.12. in der Schweiz (Winterzeit)
    expect(supplierToday(new Date("2026-12-27T23:30:00Z"))).toBe("2026-12-28");
    expect(billingToday(new Date("2026-12-27T23:30:00Z"))).toBe("2026-12-28");
    // Sommerzeit: 22:30 UTC am 30.06. = 00:30 Uhr am 01.07.
    expect(supplierToday(new Date("2026-06-30T22:30:00Z"))).toBe("2026-07-01");
  });
});
