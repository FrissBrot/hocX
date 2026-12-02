import { fireEvent, render, screen, within } from "@testing-library/react";
import { beforeEach, describe, expect, it, vi } from "vitest";

const replace = vi.fn();
let search = new URLSearchParams("");
vi.mock("next/navigation", () => ({
  useRouter: () => ({ replace, push: vi.fn(), refresh: vi.fn() }),
  usePathname: () => "/admin/storage-usage",
  useSearchParams: () => search,
}));
vi.mock("next/dynamic", () => ({ default: () => () => null }));
const fetchMock = vi.fn();
vi.mock("@/lib/api/client", () => ({ browserApiFetch: (path: string, init?: RequestInit) => fetchMock(path, init) }));
const toastMock = vi.fn();
vi.mock("@/contexts/toast-context", () => ({ useToast: () => toastMock }));

import { AdminStorageUsage, parseChf } from "./admin-storage-usage";
import type { PlatformStorageOverview } from "@/types/api";

const GB = 1024 ** 3;
const overview: PlatformStorageOverview = {
  mode: "local",
  provider: "garage_local",
  used_bytes: 400 * GB,
  database_bytes: 2 * GB,
  namespaces: { main: 380 * GB },
  measured_on: "2026-12-01",
  capacity_bytes: null,
  capacity_configured: false,
  sold_bytes: 1000 * GB,
  oversell_ratio: null,
  free_bytes: null,
  rate_bytes_per_month: 10 * GB,
  runway_days: null,
  monthly_cost_rp: null,
  sold_value_rp: null,
  history: [{ month: "2026-12", values: { used: 400 * GB, sold: 1000 * GB } }],
  hints: [{ code: "capacity_unknown" }],
  settings: { price_rp_per_tb_month: null, oversell_factor: 1.5, runway_warn_days: 90, updated_at: null },
};

beforeEach(() => {
  replace.mockReset();
  fetchMock.mockReset();
  search = new URLSearchParams("");
  fetchMock.mockImplementation(async (path: string, init?: RequestInit) => {
    if (path.startsWith("/api/admin/storage/usage-tenants")) {
      return { total: 1, over_80_count: 1, items: [{ tenant_id: "t-1", name: "Pfadi", quota_bytes: 10 * GB, used_bytes: 9 * GB, share: 0.9, trend_30d_bytes: GB }] };
    }
    if (path === "/api/admin/storage/usage-settings" && init?.method === "PUT") return { ...overview.settings, ...JSON.parse(String(init.body)) };
    throw new Error(path);
  });
});

describe("AdminStorageUsage", () => {
  it("zeigt Kennzahlen, Hinweis bei fehlender Kapazität und Vereine mit Anteil", async () => {
    render(<AdminStorageUsage initial={overview} isOwner />);
    expect(screen.getByText(/STORAGE_CAPACITY_BYTES/)).toBeInTheDocument();
    expect(screen.getByText("Nicht konfiguriert")).toBeInTheDocument();
    const row = (await screen.findByRole("link", { name: "Pfadi" })).closest("tr")!;
    expect(within(row).getByText("90 %")).toBeInTheDocument();
  });

  it("Filter «Über 80 %» steht in der URL und ist per Tastatur erreichbar", async () => {
    render(<AdminStorageUsage initial={overview} isOwner />);
    const tab = await screen.findByRole("tab", { name: /Über 80 %/ });
    fireEvent.click(tab);
    expect(replace).toHaveBeenCalledWith("/admin/storage-usage?filter=over80", { scroll: false });
  });

  it("speichert den Preis in Rappen je TB, Support sieht nur", async () => {
    const { unmount } = render(<AdminStorageUsage initial={overview} isOwner />);
    fireEvent.change(screen.getByLabelText(/^Preis in CHF pro TB und Monat/), { target: { value: "5,20" } });
    fireEvent.click(screen.getByRole("button", { name: "Speichern" }));
    await vi.waitFor(() =>
      expect(fetchMock).toHaveBeenCalledWith("/api/admin/storage/usage-settings", expect.objectContaining({ body: JSON.stringify({ price_rp_per_tb_month: 520, oversell_factor: 1.5, runway_warn_days: 90 }) })),
    );
    unmount();
    render(<AdminStorageUsage initial={overview} isOwner={false} />);
    expect(screen.queryByRole("button", { name: "Speichern" })).not.toBeInTheDocument();
    expect(screen.getByLabelText(/^Preis in CHF pro TB und Monat/)).toBeDisabled();
  });

  it("parseChf", () => {
    expect(parseChf("")).toBeNull();
    expect(parseChf("4.99")).toBe(499);
    expect(Number.isNaN(parseChf("-1"))).toBe(true);
  });
});
