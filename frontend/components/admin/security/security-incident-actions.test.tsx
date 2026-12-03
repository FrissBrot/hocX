import { fireEvent, render as rtlRender, screen, waitFor, within } from "@testing-library/react";
import { useState, type ReactElement } from "react";
import { beforeEach, describe, expect, it, vi } from "vitest";

const browserApiFetchMock = vi.fn();
const stepUpFetchMock = vi.fn();
vi.mock("@/lib/api/client", () => ({ browserApiFetch: (...args: unknown[]) => browserApiFetchMock(...args) }));
vi.mock("@/lib/admin-step-up", () => ({ stepUpFetch: (...args: unknown[]) => stepUpFetchMock(...args) }));

import { ConfirmProvider } from "@/contexts/confirm-context";
import { ToastProvider } from "@/contexts/toast-context";
import type { IncidentActions, SecurityIncidentDetail } from "@/types/admin-security";

import { IncidentActionsSection, NotifyTenantsPane, RevokeDevicePane, type IncidentPane } from "./security-incident-actions";

/** Seitenleiste mit Unteransichten wie im Popup (security-incident-detail.tsx) */
function Harness({ value, onChanged = vi.fn() }: { value: SecurityIncidentDetail; onChanged?: () => void }) {
  const [pane, setPane] = useState<IncidentPane | null>(null);
  if (pane === "notify") return <NotifyTenantsPane detail={value} onBack={() => setPane(null)} onChanged={onChanged} />;
  if (pane === "revoke") return <RevokeDevicePane detail={value} onBack={() => setPane(null)} onChanged={onChanged} />;
  return <IncidentActionsSection detail={value} onPane={setPane} onChanged={onChanged} />;
}

function render(ui: ReactElement) {
  return rtlRender(<ToastProvider><ConfirmProvider>{ui}</ConfirmProvider></ToastProvider>);
}

function detail(actions: Partial<IncidentActions>, rules: string[] = ["admin_new_device"]): SecurityIncidentDetail {
  return {
    id: 7, rules, actions: { notify_tenants: [], revoke_device: null, end_admin_sessions: false, self_confirm: false, ...actions },
  } as unknown as SecurityIncidentDetail;
}

const tenants = [
  { id: "t-a", name: "Pfadi Falkenstein", failures: 18, accounts: 4, notified_at: null },
  { id: "t-b", name: "Jungwacht Sursee", failures: 9, accounts: 3, notified_at: "2026-11-27T08:00:00Z" },
];

describe("IncidentActionsSection (1.7, 1.12 Seitenleiste des Popups)", () => {
  beforeEach(() => {
    stepUpFetchMock.mockReset();
    stepUpFetchMock.mockResolvedValue({});
    browserApiFetchMock.mockReset();
  });

  it("zeigt ohne mögliche Aktion nichts", () => {
    const { container } = render(<IncidentActionsSection detail={detail({})} onPane={vi.fn()} onChanged={vi.fn()} />);
    expect(container.textContent).toBe("");
  });

  it("informiert gewählte Mandanten mit Passkey; bereits informierte sind nicht vorausgewählt", async () => {
    const onChanged = vi.fn();
    render(<Harness value={detail({ notify_tenants: tenants })} onChanged={onChanged} />);
    fireEvent.click(screen.getByRole("button", { name: "Mandanten informieren" }));
    const dialog = await screen.findByRole("region", { name: "Mandanten informieren" });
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
    // nach dem Senden zurück in die Seitenleiste
    expect(await screen.findByRole("button", { name: "Mandanten informieren" })).toBeInTheDocument();
  });

  it("«Das war ich» und Sessions beenden erst nach Bestätigung", async () => {
    render(<Harness value={detail({ self_confirm: true, end_admin_sessions: true, revoke_device: "passkey" })} onChanged={vi.fn()} />);
    fireEvent.click(screen.getByRole("button", { name: "Admin-Sessions beenden" }));
    const confirmDialog = await screen.findByRole("alertdialog");
    fireEvent.click(within(confirmDialog).getByRole("button", { name: "Abbrechen" }));
    await waitFor(() => expect(screen.queryByRole("alertdialog")).toBeNull());
    expect(stepUpFetchMock).not.toHaveBeenCalled();
    fireEvent.click(screen.getByRole("button", { name: "Das war ich" }));
    fireEvent.click(within(await screen.findByRole("alertdialog")).getByRole("button", { name: "Das war ich" }));
    // 1.12: «Das war ich» ohne Passkey (wirkt nur auf den Vorfall)
    await waitFor(() => expect(browserApiFetchMock).toHaveBeenCalledWith("/api/admin/auth-security/incidents/7/self-confirm", { method: "POST", body: "{}" }));
    expect(stepUpFetchMock).not.toHaveBeenCalled();
  });

  it("eigene Sitzung beenden: Hinweis vorher, danach zur Anmeldung", async () => {
    const assign = vi.fn();
    vi.stubGlobal("location", { ...window.location, assign });
    stepUpFetchMock.mockResolvedValue({ ended: true, self: true });
    render(<Harness value={detail({ end_admin_sessions: true, end_admin_sessions_self: true })} onChanged={vi.fn()} />);
    fireEvent.click(screen.getByRole("button", { name: "Admin-Sessions beenden" }));
    const dialog = await screen.findByRole("alertdialog");
    expect(within(dialog).getByText(/Auch deine jetzige Sitzung endet sofort/)).toBeTruthy();
    fireEvent.click(within(dialog).getByRole("button", { name: "Admin-Sessions beenden" }));
    await waitFor(() => expect(assign).toHaveBeenCalledWith("/admin/login"));
    vi.unstubAllGlobals();
  });

  it("fremde Sitzungen beenden leitet nicht weiter", async () => {
    const assign = vi.fn();
    vi.stubGlobal("location", { ...window.location, assign });
    stepUpFetchMock.mockResolvedValue({ ended: true, self: false });
    const onChanged = vi.fn();
    render(<Harness value={detail({ end_admin_sessions: true, end_admin_sessions_self: false })} onChanged={onChanged} />);
    fireEvent.click(screen.getByRole("button", { name: "Admin-Sessions beenden" }));
    const dialog = await screen.findByRole("alertdialog");
    expect(within(dialog).queryByText(/Auch deine jetzige Sitzung/)).toBeNull();
    fireEvent.click(within(dialog).getByRole("button", { name: "Admin-Sessions beenden" }));
    await waitFor(() => expect(onChanged).toHaveBeenCalled());
    expect(assign).not.toHaveBeenCalled();
    vi.unstubAllGlobals();
  });

  it("«Das war ich» im gebündelten Vorfall: nur die eigene Regel, der Vorfall bleibt offen", async () => {
    browserApiFetchMock.mockResolvedValue({ closed: false });
    render(<Harness value={detail({ self_confirm: true }, ["admin_mfa", "admin_new_device"])} onChanged={vi.fn()} />);
    fireEvent.click(screen.getByRole("button", { name: "Das war ich" }));
    const dialog = await screen.findByRole("alertdialog");
    expect(within(dialog).getByText(/bleibt deshalb offen/)).toBeTruthy();
    fireEvent.click(within(dialog).getByRole("button", { name: "Das war ich" }));
    expect(await screen.findByText("Neues Gerät bestätigt, der Vorfall bleibt offen")).toBeTruthy();
  });

  it("Konto-Vorfall mit Admin gleicher Adresse: Geräte und Passkeys, letzter Passkey nicht sperrbar", async () => {
    browserApiFetchMock.mockResolvedValue({
      kind: "device",
      items: [{ id: "d1", browser: "Firefox · Linux", country: "CH", created_at: "2026-11-01T08:00:00Z", last_seen_at: "2026-11-27T08:00:00Z", seen_in_incident: true }],
      passkeys: [
        { id: "p1", number: 1, label: "YubiKey", created_at: "2026-11-01T08:00:00Z", last_used_at: null, locked: false },
        { id: "p2", number: 2, label: null, created_at: "2026-11-02T08:00:00Z", last_used_at: null, locked: false },
      ],
    });
    render(<Harness value={detail({ revoke_device: "device" })} onChanged={vi.fn()} />);
    fireEvent.click(screen.getByRole("button", { name: "Gerät widerrufen" }));
    const dialog = await screen.findByRole("region", { name: "Gerät widerrufen" });
    expect(await within(dialog).findByText("Passkeys des Plattform-Admins")).toBeTruthy();
    // eigene Bezeichnung nur, wenn die API sie liefert (eigener Passkey); sonst neutrale Nummer
    expect(within(dialog).getByText("YubiKey")).toBeTruthy();
    expect(within(dialog).getByText("Passkey 2")).toBeTruthy();
    expect(within(dialog).getByText("Firefox · Linux")).toBeTruthy();
    fireEvent.click(within(dialog).getAllByRole("button", { name: "Sperren" })[0]);
    const confirmDialog = await screen.findByRole("alertdialog");
    expect(within(confirmDialog).getByText(/Der Passkey wird gesperrt/)).toBeTruthy();
    fireEvent.click(within(confirmDialog).getByRole("button", { name: "Sperren" }));
    await waitFor(() => expect(stepUpFetchMock).toHaveBeenCalledWith("security-incident", "/api/admin/auth-security/incidents/7/revoke-device", {
      method: "POST", body: JSON.stringify({ device_id: "p1" }),
    }));
  });

  it("Unteransicht: «Zurück» führt in die Seitenleiste", async () => {
    render(<Harness value={detail({ notify_tenants: tenants })} />);
    fireEvent.click(screen.getByRole("button", { name: "Mandanten informieren" }));
    const pane = await screen.findByRole("region", { name: "Mandanten informieren" });
    fireEvent.click(within(pane).getByRole("button", { name: /Zurück zum Vorfall/ }));
    expect(await screen.findByRole("button", { name: "Mandanten informieren" })).toBeInTheDocument();
    expect(stepUpFetchMock).not.toHaveBeenCalled();
  });

  it("Gerät widerrufen: lädt die Geräte, widerruft einzeln oder alle", async () => {
    browserApiFetchMock.mockResolvedValue({ kind: "device", items: [
      { id: "d1", browser: "Firefox · Linux", country: "CH", created_at: "2026-11-01T08:00:00Z", last_seen_at: "2026-11-27T08:00:00Z", seen_in_incident: true },
      { id: "d2", browser: null, country: null, created_at: "2026-11-01T08:00:00Z", last_seen_at: "2026-11-20T08:00:00Z", seen_in_incident: false },
    ] });
    render(<Harness value={detail({ revoke_device: "device" })} onChanged={vi.fn()} />);
    fireEvent.click(screen.getByRole("button", { name: "Gerät widerrufen" }));
    const dialog = await screen.findByRole("region", { name: "Gerät widerrufen" });
    expect(await within(dialog).findByText("Im Vorfall gesehen")).toBeTruthy();
    expect(within(dialog).getByText("Unbekannter Browser")).toBeTruthy();
    fireEvent.click(within(dialog).getByRole("button", { name: "Alle widerrufen" }));
    fireEvent.click(within(await screen.findByRole("alertdialog")).getByRole("button", { name: "Alle widerrufen" }));
    await waitFor(() => expect(stepUpFetchMock).toHaveBeenCalledWith("security-incident", "/api/admin/auth-security/incidents/7/revoke-device", {
      method: "POST", body: JSON.stringify({ device_id: null }),
    }));
  });
});
