import { fireEvent, render, screen, waitFor } from "@testing-library/react";
import { beforeEach, describe, expect, it, vi } from "vitest";

const browserApiFetchMock = vi.fn();
const showToastMock = vi.fn();
const confirmMock = vi.fn();

vi.mock("@/lib/api/client", () => ({
  browserApiFetch: (...args: unknown[]) => browserApiFetchMock(...args),
}));

// Passkey-Bestätigung (lib/admin-step-up.ts) eigens getestet - hier direkt durchreichen
const stepUpPurposes: string[] = [];
vi.mock("@/lib/admin-step-up", () => ({
  stepUpFetch: (purpose: string, ...args: unknown[]) => {
    stepUpPurposes.push(purpose);
    return browserApiFetchMock(...args);
  },
}));

vi.mock("@/contexts/toast-context", () => ({
  useToast: () => showToastMock,
}));

vi.mock("@/contexts/confirm-context", () => ({
  useConfirm: () => confirmMock,
}));

import { AdminNtfySettings, AdminStatusEndpoint, ntfyFailing } from "./admin-notification-settings";
import { NotificationSettings } from "@/types/api";

function makeSettings(overrides: Partial<NotificationSettings> = {}): NotificationSettings {
  return {
    ntfy_enabled: true,
    ntfy_server_url: "https://ntfy.example",
    ntfy_topic: "hocx-alerts",
    ntfy_token_set: true,
    admin_url: null,
    reminder_hours: 6,
    status_token: null,
    status_token_set: false,
    status_token_hint: null,
    status_url: null,
    last_sent_at: null,
    last_send_error: null,
    last_send_error_at: null,
    ...overrides,
  };
}

describe("AdminNtfySettings / AdminStatusEndpoint", () => {
  beforeEach(() => {
    browserApiFetchMock.mockReset();
    showToastMock.mockReset();
    confirmMock.mockReset();
    stepUpPurposes.length = 0;
  });

  it("speichert ohne Token, solange keins eingegeben wurde (gespeichertes bleibt)", async () => {
    browserApiFetchMock.mockResolvedValue(makeSettings({ ntfy_topic: "neu" }));
    const onChange = vi.fn();
    render(<AdminNtfySettings settings={makeSettings()} onSettingsChange={onChange} />);

    fireEvent.change(screen.getByDisplayValue("hocx-alerts"), { target: { value: "neu" } });
    fireEvent.click(screen.getByRole("button", { name: "Speichern" }));

    await waitFor(() => expect(browserApiFetchMock).toHaveBeenCalled());
    const [path, init] = browserApiFetchMock.mock.calls[0];
    expect(path).toBe("/api/admin/notifications");
    expect(stepUpPurposes).toContain("platform-settings");
    expect(JSON.parse(init.body)).toMatchObject({ ntfy_topic: "neu", ntfy_token: null, ntfy_enabled: true });
    expect(showToastMock).toHaveBeenCalledWith("Einstellungen gespeichert.", "success");
    expect(onChange).toHaveBeenCalledWith(expect.objectContaining({ ntfy_topic: "neu" }));
  });

  it("schaltet Benachrichtigungen mit dem Schalter (Leertaste/Klick) und speichert den Zustand", async () => {
    browserApiFetchMock.mockResolvedValue(makeSettings({ ntfy_enabled: false }));
    render(<AdminNtfySettings settings={makeSettings()} onSettingsChange={vi.fn()} />);

    const toggle = screen.getByRole("switch", { name: "Benachrichtigungen aktiv" });
    expect(toggle).toBeChecked();
    fireEvent.click(toggle);
    expect(toggle).not.toBeChecked();
    fireEvent.click(screen.getByRole("button", { name: "Speichern" }));
    await waitFor(() => expect(browserApiFetchMock).toHaveBeenCalled());
    expect(JSON.parse(browserApiFetchMock.mock.calls[0][1].body)).toMatchObject({ ntfy_enabled: false });
  });

  it("Testnachricht erst nach dem Speichern und mit Fehlermeldung vom Server", async () => {
    browserApiFetchMock
      .mockResolvedValueOnce({ ok: false, error: "ntfy antwortete mit HTTP 403" })
      .mockResolvedValueOnce(makeSettings());
    render(<AdminNtfySettings settings={makeSettings()} onSettingsChange={vi.fn()} />);

    const testButton = screen.getByRole("button", { name: "Testnachricht senden" });
    fireEvent.change(screen.getByDisplayValue("hocx-alerts"), { target: { value: "x" } });
    expect(testButton).toBeDisabled();
    fireEvent.change(screen.getByDisplayValue("x"), { target: { value: "hocx-alerts" } });
    fireEvent.click(testButton);

    await waitFor(() => expect(showToastMock).toHaveBeenCalledWith("Testnachricht fehlgeschlagen: ntfy antwortete mit HTTP 403", "error"));
  });

  it("zeigt einen fehlgeschlagenen Versand als Hinweis mit «Token ersetzen» (Fokus ins Tokenfeld)", () => {
    const failing = makeSettings({ last_send_error: "HTTP 401 Unauthorized", last_send_error_at: "2026-11-29T15:04:00Z", last_sent_at: "2026-11-29T13:02:00Z" });
    expect(ntfyFailing(failing)).toBe(true);
    expect(ntfyFailing({ ...failing, last_sent_at: "2026-11-29T16:00:00Z" })).toBe(false);
    render(<AdminNtfySettings settings={failing} onSettingsChange={vi.fn()} />);

    expect(screen.getByText(/Letzter Versand fehlgeschlagen/)).toBeTruthy();
    expect(screen.getByText(/HTTP 401 Unauthorized/)).toBeTruthy();
    fireEvent.click(screen.getByRole("button", { name: "Token ersetzen" }));
    expect(document.activeElement).toBe(screen.getByLabelText(/^Zugangstoken/));
  });

  it("fragt vor dem Entfernen des Tokens nach (Passkey erst danach)", async () => {
    confirmMock.mockResolvedValue(false);
    render(<AdminNtfySettings settings={makeSettings()} onSettingsChange={vi.fn()} />);
    fireEvent.click(screen.getByRole("button", { name: "Token entfernen" }));
    await waitFor(() => expect(confirmMock).toHaveBeenCalledWith(expect.objectContaining({ title: "Zugangstoken für ntfy entfernen?", tone: "danger" })));
    expect(browserApiFetchMock).not.toHaveBeenCalled();
  });

  it("zeigt die Status-URL und fragt vor dem Erneuern des Tokens nach", async () => {
    confirmMock.mockResolvedValue(false);
    render(
      <AdminStatusEndpoint
        settings={makeSettings({ status_token: "tok", status_token_set: true, status_token_hint: "…tok", status_url: "https://hocx.example/api/system-status/summary?token=tok" })}
        onSettingsChange={vi.fn()}
        response={null}
      />,
    );

    expect(screen.getByText("https://hocx.example/api/system-status/summary?token=tok")).toBeInTheDocument();
    fireEvent.click(screen.getByRole("button", { name: "Neues Token erzeugen" }));

    await waitFor(() => expect(confirmMock).toHaveBeenCalled());
    expect(browserApiFetchMock).not.toHaveBeenCalled();
  });

  it("zeigt einen gesetzten Token nach dem Neuladen nur maskiert, dazu die aktuelle Antwort", () => {
    render(
      <AdminStatusEndpoint
        settings={makeSettings({ status_token_set: true, status_token_hint: "ab12" })}
        onSettingsChange={vi.fn()}
        response={{ httpStatus: 503, body: { status: "critical", critical: 1, warnings: 0, collected_at: null } }}
      />,
    );
    expect(screen.queryByText(/summary\?token=tok/)).toBeNull();
    expect(screen.getByText("…/api/system-status/summary?token=••••ab12")).toBeTruthy();
    expect(screen.getByText(/HTTP\/1.1 503 Service Unavailable/)).toBeTruthy();
  });
});
