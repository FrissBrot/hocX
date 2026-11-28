import { fireEvent, render as rtlRender, screen, waitFor, within } from "@testing-library/react";
import type { ReactElement } from "react";
import { beforeEach, describe, expect, it, vi } from "vitest";

const browserApiFetchMock = vi.fn();
const stepUpFetchMock = vi.fn();
vi.mock("@/lib/api/client", () => ({ browserApiFetch: (...args: unknown[]) => browserApiFetchMock(...args) }));
vi.mock("@/lib/admin-step-up", () => ({ stepUpFetch: (...args: unknown[]) => stepUpFetchMock(...args) }));

import { ConfirmProvider } from "@/contexts/confirm-context";
import { ToastProvider } from "@/contexts/toast-context";
import type { IncidentActions, SecurityIncidentDetail } from "@/types/admin-security";

import { IncidentActionsSection } from "./security-incident-actions";

function render(ui: ReactElement) {
  return rtlRender(<ToastProvider><ConfirmProvider>{ui}</ConfirmProvider></ToastProvider>);
}

function detail(actions: Partial<IncidentActions>): SecurityIncidentDetail {
  return {
    id: 7, actions: { notify_tenants: [], revoke_device: null, end_admin_sessions: false, self_confirm: false, ...actions },
  } as unknown as SecurityIncidentDetail;
}

const tenants = [
  { id: "t-a", name: "Pfadi Falkenstein", failures: 18, accounts: 4, notified_at: null },
  { id: "t-b", name: "Jungwacht Sursee", failures: 9, accounts: 3, notified_at: "2026-11-27T08:00:00Z" },
];

describe("IncidentActionsSection (1.7)", () => {
  beforeEach(() => {
    stepUpFetchMock.mockReset();
    stepUpFetchMock.mockResolvedValue({});
    browserApiFetchMock.mockReset();
  });

  it("zeigt ohne mögliche Aktion nichts", () => {
    const { container } = render(<IncidentActionsSection detail={detail({})} onChanged={vi.fn()} />);
    expect(container.textContent).toBe("");
  });

  it("informiert gewählte Mandanten mit Passkey; bereits informierte sind nicht vorausgewählt", async () => {
    const onChanged = vi.fn();
    render(<IncidentActionsSection detail={detail({ notify_tenants: tenants })} onChanged={onChanged} />);
    fireEvent.click(screen.getByRole("button", { name: "Mandanten informieren" }));
    const dialog = await screen.findByRole("dialog", { name: "Mandanten informieren" });
    const [first, second] = within(dialog).getAllByRole("checkbox") as HTMLInputElement[];
    expect(first.checked).toBe(true);
    expect(second.checked).toBe(false);
    expect(within(dialog).getByText(/Bereits informiert/)).toBeTruthy();
    fireEvent.click(second);
    fireEvent.click(within(dialog).getByRole("button", { name: "2 Mandanten informieren" }));
    await waitFor(() => expect(stepUpFetchMock).toHaveBeenCalledWith("security-incident", "/api/admin/auth-security/incidents/7/notify-tenants", {
      method: "POST", body: JSON.stringify({ tenant_ids: ["t-a", "t-b"] }),
    }));
    await waitFor(() => expect(onChanged).toHaveBeenCalled());
  });

  it("«Das war ich» und Sessions beenden erst nach Bestätigung", async () => {
    render(<IncidentActionsSection detail={detail({ self_confirm: true, end_admin_sessions: true, revoke_device: "passkey" })} onChanged={vi.fn()} />);
    fireEvent.click(screen.getByRole("button", { name: "Admin-Sessions beenden" }));
    const confirmDialog = await screen.findByRole("alertdialog");
    fireEvent.click(within(confirmDialog).getByRole("button", { name: "Abbrechen" }));
    await waitFor(() => expect(screen.queryByRole("alertdialog")).toBeNull());
    expect(stepUpFetchMock).not.toHaveBeenCalled();
    fireEvent.click(screen.getByRole("button", { name: "Das war ich" }));
    fireEvent.click(within(await screen.findByRole("alertdialog")).getByRole("button", { name: "Das war ich" }));
    await waitFor(() => expect(stepUpFetchMock).toHaveBeenCalledWith("security-incident", "/api/admin/auth-security/incidents/7/self-confirm", { method: "POST", body: "{}" }));
  });

  it("Gerät widerrufen: lädt die Geräte, widerruft einzeln oder alle", async () => {
    browserApiFetchMock.mockResolvedValue({ kind: "device", items: [
      { id: "d1", browser: "Firefox · Linux", country: "CH", created_at: "2026-11-01T08:00:00Z", last_seen_at: "2026-11-27T08:00:00Z", seen_in_incident: true },
      { id: "d2", browser: null, country: null, created_at: "2026-11-01T08:00:00Z", last_seen_at: "2026-11-20T08:00:00Z", seen_in_incident: false },
    ] });
    render(<IncidentActionsSection detail={detail({ revoke_device: "device" })} onChanged={vi.fn()} />);
    fireEvent.click(screen.getByRole("button", { name: "Gerät widerrufen" }));
    const dialog = await screen.findByRole("dialog", { name: "Gerät widerrufen" });
    expect(await within(dialog).findByText("Im Vorfall gesehen")).toBeTruthy();
    expect(within(dialog).getByText("Unbekannter Browser")).toBeTruthy();
    fireEvent.click(within(dialog).getByRole("button", { name: "Alle widerrufen" }));
    fireEvent.click(within(await screen.findByRole("alertdialog")).getByRole("button", { name: "Alle widerrufen" }));
    await waitFor(() => expect(stepUpFetchMock).toHaveBeenCalledWith("security-incident", "/api/admin/auth-security/incidents/7/revoke-device", {
      method: "POST", body: JSON.stringify({ device_id: null }),
    }));
  });
});
