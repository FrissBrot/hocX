import { fireEvent, render, screen, waitFor, within } from "@testing-library/react";
import { beforeEach, describe, expect, it, vi } from "vitest";

const fetchMock = vi.fn();
vi.mock("@/lib/api/client", () => ({ browserApiFetch: (path: string, init?: RequestInit) => fetchMock(path, init) }));

import { ConfirmProvider } from "@/contexts/confirm-context";
import { ToastProvider } from "@/contexts/toast-context";
import { AdminNonprofitApplications, type AdminNonprofitConfirmation, type AdminNonprofitFollowup } from "./admin-nonprofit";

// hocX Nonprofit (0722): Bestätigung nach Ablauf = Antrag auf Verlängerung. «Zur Kenntnis» zeigt
// dafür Verlängern/Entziehen statt «Zur Kenntnis genommen»; gewöhnliche Bestätigungen bleiben.

function confirmation(patch: Partial<AdminNonprofitConfirmation>): AdminNonprofitConfirmation {
  return {
    id: "c1", tenant_id: "t1", current_tenant_name: "Turnverein Beispiel", tenant_name: "Turnverein Beispiel",
    legal_form: "association", purpose: "Turnen", contribution: "Offene Trainings", areas: ["sport"], website_url: null, evidence: null,
    contact_name: "Anna", contact_role: "Präsidentin", changed: false, confirmed_by_email: null, confirmed_at: "2026-12-05T10:00:00Z",
    previous_expires_at: "2026-12-01T10:00:00Z", expires_at: "2026-12-01T10:00:00Z", acknowledged_at: null, acknowledged_by_email: null,
    ...patch,
  };
}

function renderPage(followup: AdminNonprofitFollowup) {
  render(
    <ToastProvider>
      <ConfirmProvider>
        <AdminNonprofitApplications initialApplications={[]} initialFollowup={followup} canDecide />
      </ConfirmProvider>
    </ToastProvider>,
  );
}

beforeEach(() => {
  fetchMock.mockReset();
  fetchMock.mockImplementation(async (path: string) => {
    if (path.startsWith("/api/admin/nonprofit-applications/counts")) return {};
    if (path.startsWith("/api/admin/nonprofit-applications")) return [];
    if (path.startsWith("/api/admin/nonprofit-followup")) return { confirmations: [], expired: [], read_only: [] };
    return { tenant_id: "t1", tenant_name: "Turnverein Beispiel" };
  });
});

describe("AdminNonprofitApplications › Zur Kenntnis", () => {
  it("Verlängerungsantrag: Verlängern und Entziehen statt Kenntnisnahme; Verlängern per Tastatur", async () => {
    renderPage({ confirmations: [confirmation({ renewal_requested: true })], expired: [], read_only: [] });
    const row = screen.getAllByRole("row").find((item) => within(item).queryByText("Antrag auf Verlängerung"));
    expect(row).toBeDefined();
    const scoped = within(row as HTMLElement);
    expect(scoped.getByText(/abgelaufen am/)).toBeInTheDocument();
    expect(scoped.queryByRole("button", { name: "Zur Kenntnis genommen" })).toBeNull();
    expect(scoped.getByRole("button", { name: "Zulassung entziehen" })).toBeInTheDocument();
    const extend = scoped.getByRole("button", { name: "Um 2 Jahre verlängern" });
    extend.focus();
    expect(extend).toHaveFocus();
    fireEvent.click(extend);
    const dialog = await screen.findByRole("dialog");
    fireEvent.click(within(dialog).getByRole("button", { name: "Um 2 Jahre verlängern" }));
    await waitFor(() => expect(fetchMock).toHaveBeenCalledWith("/api/admin/tenants/t1/nonprofit/extend", expect.objectContaining({ method: "POST" })));
  });

  it("gewöhnliche Bestätigung: weiter «Zur Kenntnis genommen»", () => {
    renderPage({ confirmations: [confirmation({ renewal_requested: false, expires_at: "2028-12-05T10:00:00Z" })], expired: [], read_only: [] });
    const row = screen.getAllByRole("row").find((item) => within(item).queryByText("Bestätigung"));
    const scoped = within(row as HTMLElement);
    expect(scoped.getByRole("button", { name: "Zur Kenntnis genommen" })).toBeInTheDocument();
    expect(scoped.queryByRole("button", { name: "Um 2 Jahre verlängern" })).toBeNull();
    expect(scoped.getByText(/neu gültig bis/)).toBeInTheDocument();
  });
});
