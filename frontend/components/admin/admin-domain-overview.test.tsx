import { fireEvent, render, screen, waitFor, within } from "@testing-library/react";
import { beforeEach, describe, expect, it, vi } from "vitest";

const browserApiFetchMock = vi.fn();
vi.mock("@/lib/api/client", () => ({
  browserApiFetch: (...args: unknown[]) => browserApiFetchMock(...args),
}));

const replaceMock = vi.fn();
let currentSearch = "";
vi.mock("next/navigation", () => ({
  usePathname: () => "/admin/domains",
  useRouter: () => ({ replace: replaceMock, push: vi.fn() }),
  useSearchParams: () => new URLSearchParams(currentSearch),
}));

import { ConfirmProvider } from "@/contexts/confirm-context";
import { ToastProvider } from "@/contexts/toast-context";
import type { AdminDomainPage } from "@/types/api";
import { AdminDomainOverview, DOMAIN_TABLE } from "./admin-domain-overview";
import { serverTableStateFromParams } from "@/lib/admin/use-server-table";

const PAGE: AdminDomainPage = {
  total: 3,
  counts: { total: 3, active: 1, pending: 1, unreachable: 1 },
  items: [
    { id: "d1", tenant_id: "t1", tenant_name: "Alpha Verein", purpose: "app", domain: "app.alpha.example", status: "active", is_healthy: true, last_checked_at: "2026-11-28T10:00:00Z", verified_at: null, created_at: "2026-01-01T00:00:00Z" },
    { id: "d2", tenant_id: "t2", tenant_name: "Beta Verein", purpose: "abgabebox", domain: "abgabe.beta.example", status: "active", is_healthy: false, last_checked_at: null, verified_at: null, created_at: "2026-01-01T00:00:00Z" },
    { id: "d3", tenant_id: "t2", tenant_name: "Beta Verein", purpose: "verify", domain: "pruefen.beta.example", status: "pending", is_healthy: false, last_checked_at: null, verified_at: null, created_at: "2026-01-01T00:00:00Z" },
  ],
};

function renderOverview(page: AdminDomainPage = PAGE) {
  return render(
    <ToastProvider>
      <ConfirmProvider>
        <AdminDomainOverview initialPage={page} />
      </ConfirmProvider>
    </ToastProvider>,
  );
}

describe("AdminDomainOverview", () => {
  beforeEach(() => {
    browserApiFetchMock.mockReset();
    browserApiFetchMock.mockResolvedValue(PAGE);
    replaceMock.mockReset();
    currentSearch = "";
  });

  it("zeigt Kennzahlen, Zweck und den abgeleiteten Zustand je Zeile", () => {
    renderOverview();
    const tiles = screen.getByRole("region", { name: "Kennzahlen der Domains" });
    expect(within(tiles).getByText("Nicht erreichbar").parentElement).toHaveTextContent("1");
    expect(within(tiles).getByText("Bei der letzten Prüfung nicht erreichbar")).toBeInTheDocument();

    const rows = screen.getAllByRole("row").slice(1);
    expect(within(rows[0]).getByText("Aktiv")).toBeInTheDocument();
    expect(within(rows[1]).getByText("Nicht erreichbar")).toBeInTheDocument();
    // Ausstehend ist nie «nicht erreichbar», und der Zweck «verify» hat einen eigenen Namen.
    expect(within(rows[2]).getByText("Ausstehend")).toBeInTheDocument();
    expect(within(rows[2]).getByText("Prüfseite")).toBeInTheDocument();
    expect(within(rows[1]).getByRole("link", { name: "Beta Verein" })).toHaveAttribute("href", "/admin/tenants/t2/domains");
  });

  it("schickt Zweck und Zustand als Codes ans Backend", async () => {
    renderOverview();
    fireEvent.change(screen.getByLabelText("Status"), { target: { value: "unreachable" } });
    await waitFor(() => expect(browserApiFetchMock).toHaveBeenCalledWith(expect.stringContaining("state=unreachable"), expect.anything()));
    fireEvent.change(screen.getByLabelText("Zweck"), { target: { value: "abgabebox" } });
    await waitFor(() => expect(browserApiFetchMock).toHaveBeenCalledWith(expect.stringMatching(/purpose=abgabebox.*state=unreachable|state=unreachable.*purpose=abgabebox/), expect.anything()));
  });

  it("übernimmt aus der URL nur bekannte Codes und nie den Suchbegriff", () => {
    const state = serverTableStateFromParams(new URLSearchParams("state=unreachable&purpose=evil&q=alpha"), DOMAIN_TABLE);
    expect(state.filters).toEqual({ q: "", purpose: "", state: "unreachable" });
  });

  it("zeigt bei gesetztem Filter einen eigenen leeren Zustand", () => {
    currentSearch = "state=pending";
    browserApiFetchMock.mockResolvedValue({ items: [], total: 0, counts: PAGE.counts });
    renderOverview({ items: [], total: 0, counts: PAGE.counts });
    expect(screen.getByText("Keine Domains für diese Auswahl.")).toBeInTheDocument();
  });
});
