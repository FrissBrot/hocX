import { render, screen } from "@testing-library/react";
import { describe, expect, it, vi } from "vitest";

// Einstellungen › Sicherheit zeigt die Werte des Backends (Audit B-06), nie feste Annahmen der Oberfläche.
const security = {
  admin_login: { password: true, passkey_required: true, totp_allowed: false },
  admin_session_ttl_hours: 8,
  step_up_flow_minutes: 10,
  step_up_actions: [
    { method: "POST", path: "/api/admin/cloud-imports/{job_id}/cancel", purpose: "cloud-import-cancel" },
    { method: "DELETE", path: "/api/admin/tenants/{tenant_id}", purpose: "tenant-delete" },
    { method: "POST", path: "/api/admin/kuenftig", purpose: "future-purpose" },
  ],
};

vi.mock("@/components/admin/security/use-admin-resource", () => ({
  useAdminResource: () => ({ data: security, loading: false, forbidden: false, failed: false, reload: () => {} }),
}));

import { AdminSettingsSecurityView } from "./admin-settings-views";

describe("AdminSettingsSecurityView", () => {
  it("zeigt Gültigkeit und Sitzungsdauer aus der Konfiguration", () => {
    render(<AdminSettingsSecurityView />);
    expect(screen.getByText("Gültigkeit einer Bestätigung").closest("div")!.textContent).toContain("10 Minuten");
    expect(screen.getByText("Sitzungsdauer").closest("div")!.textContent).toContain("8 Stunden");
  });

  it("listet jede bestätigungspflichtige Anfrage aus dem Inventar, auch unbekannte Zwecke", () => {
    render(<AdminSettingsSecurityView />);
    expect(screen.getByText("Datei-Import notfallmässig abbrechen")).toBeTruthy();
    expect(screen.getByText("POST /api/admin/cloud-imports/{job_id}/cancel")).toBeTruthy();
    expect(screen.getByText("DELETE /api/admin/tenants/{tenant_id}")).toBeTruthy();
    // Unbekannter Zweck (neuer Backend-Zweck ohne Übersetzung): Code statt fehlender Übersetzung
    expect(screen.getAllByText("future-purpose").length).toBeGreaterThan(0);
  });
});
