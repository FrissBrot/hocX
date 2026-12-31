import { render, screen } from "@testing-library/react";
import { describe, expect, it, vi } from "vitest";

vi.mock("@/lib/api/client", () => ({ ApiError: class extends Error {}, browserApiFetch: vi.fn() }));
vi.mock("@/contexts/toast-context", () => ({ useToast: () => vi.fn() }));
vi.mock("@/contexts/confirm-context", () => ({ useConfirm: () => vi.fn() }));

import { FinanceAccountingSwitch } from "./finance-accounting-switch";

describe("FinanceAccountingSwitch", () => {
  it("zeigt «seit» als Schweizer Kalendertag, nicht als UTC-Tag (23:30 UTC = 00:30 am Folgetag in der Schweiz)", () => {
    render(
      <FinanceAccountingSwitch
        initialSettings={{
          enabled: true, chart: "verein", enabled_at: "2026-12-31T23:30:00Z", feature: "full",
          charts: ["verein"], money_accounts: [], preview_chart: "verein",
        }}
      />,
    );
    expect(screen.getByText(/01\.01\.2027/)).toBeTruthy();
    expect(screen.queryByText(/31\.12\.2026/)).toBeNull();
  });
});
