import { fireEvent, render, screen, waitFor, within } from "@testing-library/react";
import { beforeEach, describe, expect, it, vi } from "vitest";

const browserApiFetchMock = vi.fn();
vi.mock("@/lib/api/client", () => ({
  browserApiFetch: (...args: unknown[]) => browserApiFetchMock(...args),
}));
vi.mock("next/navigation", () => ({
  usePathname: () => "/admin/tenants/t1/activity",
  useRouter: () => ({ replace: vi.fn(), push: vi.fn(), refresh: vi.fn() }),
  useSearchParams: () => new URLSearchParams(""),
}));

import { ConfirmProvider } from "@/contexts/confirm-context";
import { ToastProvider } from "@/contexts/toast-context";
import type { AdminDomainPage, AuditLogPage } from "@/types/api";
import { TenantActivityPanel, TenantDomainsPanel } from "./tenant-detail-panels";

function entry(id: string, outcome: "success" | "failure") {
  return { id, created_at: "2026-11-27T10:00:00Z", action: "user.login", outcome, actor_name: "Sara Keller", actor_email: null };
}

const ALL = { items: [entry("a1", "success"), entry("a2", "failure")], total: 2, retention_days: 365 } as unknown as AuditLogPage;
const FAILURES = { items: [entry("a2", "failure")], total: 1, retention_days: 365 } as unknown as AuditLogPage;

function wrap(node: React.ReactNode) {
  return render(
    <ToastProvider>
      <ConfirmProvider>{node}</ConfirmProvider>
    </ToastProvider>,
  );
}

describe("Mandanten-Detail: Aktivität und Domains", () => {
  beforeEach(() => {
    browserApiFetchMock.mockReset();
  });

  it("zeigt zuerst die vom Server gelieferte Seite und lädt «Nur Fehlschläge» ab Offset 0 nach", async () => {
    browserApiFetchMock.mockResolvedValue(FAILURES);
    wrap(<TenantActivityPanel tenantId="t1" initialPage={ALL} />);
    expect(screen.getAllByRole("row").slice(1)).toHaveLength(2);
    expect(browserApiFetchMock).not.toHaveBeenCalled();

    fireEvent.click(screen.getByRole("tab", { name: "Nur Fehlschläge" }));
    await waitFor(() => expect(browserApiFetchMock).toHaveBeenCalledWith("/api/admin/audit-log?tenant_id=t1&outcome=failure&limit=25&offset=0"));
    await waitFor(() => expect(screen.getAllByRole("row").slice(1)).toHaveLength(1));

    // Zurück auf «Alle»: wieder die Server-Seite, ohne weiteren Abruf.
    fireEvent.click(screen.getByRole("tab", { name: "Alle" }));
    await waitFor(() => expect(screen.getAllByRole("row").slice(1)).toHaveLength(2));
    expect(browserApiFetchMock).toHaveBeenCalledTimes(1);
  });

  it("nennt bei leerem Fehlschlag-Filter den Grund", async () => {
    browserApiFetchMock.mockResolvedValue({ items: [], total: 0, retention_days: 365 });
    wrap(<TenantActivityPanel tenantId="t1" initialPage={ALL} />);
    fireEvent.click(screen.getByRole("tab", { name: "Nur Fehlschläge" }));
    expect(await screen.findByText("Keine fehlgeschlagenen Aktionen.")).toBeInTheDocument();
  });

  it("zeigt Domains mit Zweck (auch Prüfseite) und Zustand als Text-Badge", () => {
    const page: AdminDomainPage = {
      total: 2,
      items: [
        { id: "d1", tenant_id: "t1", tenant_name: "Alpha", purpose: "verify", domain: "pruefen.alpha.example", status: "pending", is_healthy: false, last_checked_at: null, verified_at: null, created_at: "2026-01-01T00:00:00Z" },
        { id: "d2", tenant_id: "t1", tenant_name: "Alpha", purpose: "app", domain: "app.alpha.example", status: "active", is_healthy: false, last_checked_at: null, verified_at: null, created_at: "2026-01-01T00:00:00Z" },
      ],
    };
    wrap(<TenantDomainsPanel tenantId="t1" initialPage={page} />);
    const rows = screen.getAllByRole("row").slice(1);
    expect(within(rows[0]).getByText("Prüfseite")).toBeInTheDocument();
    expect(within(rows[0]).getByText("Ausstehend")).toBeInTheDocument();
    expect(within(rows[1]).getByText("Nicht erreichbar")).toHaveClass("badge-danger");
  });
});
