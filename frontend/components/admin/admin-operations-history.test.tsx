import { render, screen } from "@testing-library/react";
import { beforeEach, describe, expect, it, vi } from "vitest";

const browserApiFetchMock = vi.fn();
vi.mock("@/lib/api/client", () => ({ browserApiFetch: (...args: unknown[]) => browserApiFetchMock(...args) }));
// Diagramme (Recharts, lazy) sind hier nicht Thema.
vi.mock("@/components/admin/metric-history", () => ({ MetricHistory: () => null, useMetricFormatter: () => (value: number) => String(value) }));

import { AdminSystemHistory } from "./admin-operations-history";

describe("AdminSystemHistory", () => {
  beforeEach(() => {
    browserApiFetchMock.mockReset();
  });

  it("zeigt «seit» als Schweizer Kalendertag, auch wenn die erste Stichprobe kurz nach Mitternacht liegt", async () => {
    // 18.11.2026 00:30 Schweizer Zeit = 17.11. 23:30 UTC (min(ts) der Stichproben)
    browserApiFetchMock.mockResolvedValue({ range: "24h", bucket_minutes: 5, collecting_since: "2026-11-17T23:30:00+00:00", points: [] });
    render(<AdminSystemHistory />);
    expect(await screen.findByText(/seit 18\.11\.2026/)).toBeInTheDocument();
  });
});
