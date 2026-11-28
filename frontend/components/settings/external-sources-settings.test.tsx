import { fireEvent, render, screen, waitFor } from "@testing-library/react";
import { beforeEach, describe, expect, it, vi } from "vitest";

const { apiFetch, toast } = vi.hoisted(() => ({ apiFetch: vi.fn(), toast: vi.fn() }));
vi.mock("@/lib/api/client", () => {
  class ApiError extends Error {
    constructor(message: string, public readonly kind: string, public readonly status?: number, public readonly detail?: unknown) {
      super(message);
    }
  }
  return { browserApiFetch: apiFetch, ApiError };
});
vi.mock("@/contexts/toast-context", () => ({ useToast: () => toast }));

import { ApiError } from "@/lib/api/client";

import { ExternalSourcesSettings, type ExternalConnection, type ExternalProvider } from "./external-sources-settings";

const provider: ExternalProvider = {
  key: "ecamp3", enabled: true, host: "app.ecamp3.ch", stored_available: true,
  default_interval_minutes: 180, min_interval_minutes: 60, max_interval_minutes: 1440,
};

function connection(overrides: Partial<ExternalConnection> = {}): ExternalConnection {
  return {
    id: "c1", provider: "ecamp3", display_name: "SoLa 2026", status: "active", auth_mode: "once", instance_host: "app.ecamp3.ch",
    account_label: "leitung@example.org", has_stored_password: false, consent_at: null, sync_interval_minutes: 180, next_sync_at: null,
    last_attempt_at: null, last_success_at: null, last_error_code: null, paused_at: null, created_at: "2026-07-01T10:00:00Z",
    created_by_name: "Anna", is_own: true,
    sources: [{ id: "s1", external_id: "a1b2c3d4e5f6", title: "SoLa 2026", url: null, enabled: true, marker_count: 6, last_success_at: null, last_error_code: null }],
    ...overrides,
  };
}

// Testpasswort zur Laufzeit (SECURITY-RULES 5.1)
const secret = `pw-${Math.random().toString(36).slice(2)}`;

function fillLogin(campUrl?: string) {
  fireEvent.change(screen.getByLabelText("E-Mail bei eCamp"), { target: { value: "leitung@example.org" } });
  fireEvent.change(screen.getByLabelText(/^eCamp-Passwort/), { target: { value: secret } });
  if (campUrl) fireEvent.change(screen.getByLabelText(/^Adresse des Lagers/), { target: { value: campUrl } });
}

describe("ExternalSourcesSettings", () => {
  beforeEach(() => {
    apiFetch.mockReset();
    toast.mockReset();
  });

  it("verbindet «nur einmalig» ohne Zustimmung und schickt das Passwort nur im Body", async () => {
    apiFetch.mockResolvedValue({ connection: connection(), created: 6, updated: 0, deleted: 0, unchanged: 0 });
    render(<ExternalSourcesSettings initialConnections={[]} providers={[provider]} />);
    fireEvent.click(screen.getByRole("button", { name: "eCamp-Lager verbinden" }));
    const submit = screen.getByRole("button", { name: "Verbinden und Programm holen" });
    expect(submit).toBeDisabled();
    fillLogin("https://app.ecamp3.ch/camps/a1b2c3d4e5f6/SoLa26");
    expect(submit).toBeEnabled();
    fireEvent.click(submit);
    await waitFor(() => expect(apiFetch).toHaveBeenCalledTimes(1));
    const [path, init] = apiFetch.mock.calls[0];
    expect(path).toBe("/api/integrations/connections");
    expect(path).not.toContain(secret);
    expect(JSON.parse(init.body)).toMatchObject({ auth_mode: "once", consent: false, password: secret, sync_interval_minutes: null });
    await waitFor(() => expect(screen.getByRole("heading", { name: "SoLa 2026" })).toBeInTheDocument());
    expect(document.body.innerHTML).not.toContain(secret);
  });

  it("verlangt für «Passwort in hocX merken» die ausdrückliche Zustimmung", () => {
    render(<ExternalSourcesSettings initialConnections={[]} providers={[provider]} />);
    fireEvent.click(screen.getByRole("button", { name: "eCamp-Lager verbinden" }));
    fillLogin("https://app.ecamp3.ch/camps/a1b2c3d4e5f6");
    fireEvent.click(screen.getByLabelText("Passwort in hocX merken"));
    const submit = screen.getByRole("button", { name: "Verbinden und Programm holen" });
    expect(submit).toBeDisabled();
    fireEvent.click(screen.getByLabelText(/^Ich bin einverstanden/));
    expect(submit).toBeEnabled();
  });

  it("bietet das Speichern nicht an, wenn die Installation keinen Schlüssel hat", () => {
    render(<ExternalSourcesSettings initialConnections={[]} providers={[{ ...provider, stored_available: false }]} />);
    fireEvent.click(screen.getByRole("button", { name: "eCamp-Lager verbinden" }));
    expect(screen.getByLabelText("Passwort in hocX merken")).toBeDisabled();
  });

  it("fragt bei «nur einmalig» für jeden Abgleich neu nach der Anmeldung und zeigt den Fehlertext zum Code", async () => {
    apiFetch.mockRejectedValue(new ApiError("auth_failed", "validation", 400, { code: "auth_failed", message: "auth_failed" }));
    render(<ExternalSourcesSettings initialConnections={[connection()]} providers={[provider]} />);
    fireEvent.click(screen.getByRole("button", { name: "Jetzt abgleichen" }));
    expect(apiFetch).not.toHaveBeenCalled();
    fireEvent.change(screen.getByLabelText(/^eCamp-Passwort/), { target: { value: secret } });
    fireEvent.click(screen.getAllByRole("button", { name: "Jetzt abgleichen" }).at(-1)!);
    expect(await screen.findByText("eCamp hat die Anmeldung abgelehnt. Prüfe E-Mail und Passwort.")).toBeInTheDocument();
    expect(apiFetch.mock.calls[0][0]).toBe("/api/integrations/connections/c1/sync");
  });

  it("gleicht mit gespeichertem Passwort direkt ab und führt eine pausierte Verbindung zur Passworteingabe", async () => {
    apiFetch.mockResolvedValue({ connection: connection({ auth_mode: "stored", has_stored_password: true }), created: 0, updated: 1, deleted: 0, unchanged: 5 });
    const { unmount } = render(
      <ExternalSourcesSettings initialConnections={[connection({ auth_mode: "stored", has_stored_password: true })]} providers={[provider]} />,
    );
    fireEvent.click(screen.getByRole("button", { name: "Jetzt abgleichen" }));
    await waitFor(() => expect(apiFetch).toHaveBeenCalledWith("/api/integrations/connections/c1/sync", expect.objectContaining({ method: "POST", body: "{}" })));
    unmount();

    apiFetch.mockClear();
    render(
      <ExternalSourcesSettings
        initialConnections={[connection({ auth_mode: "stored", status: "needs_reauth", last_error_code: "auth_failed" })]}
        providers={[provider]}
      />,
    );
    expect(screen.getByRole("alert")).toHaveTextContent("eCamp hat die Anmeldung abgelehnt");
    fireEvent.click(screen.getByRole("button", { name: "Jetzt abgleichen" }));
    expect(apiFetch).not.toHaveBeenCalled();
    expect(screen.getByRole("dialog", { name: "Verbindung bearbeiten" })).toBeInTheDocument();
    expect(screen.getByRole("button", { name: "Speichern" })).toBeDisabled();
  });

  it("trennt mit der Wahl, die Aktivitäten zu behalten oder zu löschen", async () => {
    apiFetch.mockResolvedValue(null);
    render(<ExternalSourcesSettings initialConnections={[connection()]} providers={[provider]} />);
    fireEvent.click(screen.getByRole("button", { name: "Trennen" }));
    fireEvent.click(screen.getByLabelText("Aktivitäten behalten"));
    fireEvent.click(screen.getAllByRole("button", { name: "Trennen" }).at(-1)!);
    await waitFor(() => expect(apiFetch).toHaveBeenCalledWith("/api/integrations/connections/c1?keep_markers=false", { method: "DELETE" }));
    await waitFor(() => expect(screen.queryByRole("heading", { name: "SoLa 2026" })).not.toBeInTheDocument());
  });
});
