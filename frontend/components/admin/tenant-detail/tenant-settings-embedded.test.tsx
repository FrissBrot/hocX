import { fireEvent, render, screen, waitFor, within } from "@testing-library/react";
import { beforeEach, describe, expect, it, vi } from "vitest";

const browserApiFetchMock = vi.fn();
vi.mock("@/lib/api/client", () => ({
  browserApiFetch: (...args: unknown[]) => browserApiFetchMock(...args),
}));

import { ConfirmProvider } from "@/contexts/confirm-context";
import { ToastProvider } from "@/contexts/toast-context";
import { AdminTenantSettingsModal } from "@/components/admin/admin-tenant-settings-modal";
import { TenantStatusBadges } from "@/components/admin/tenant-detail/tenant-status-badges";
import type { AdminTenantSummary } from "@/types/api";

const TENANT = {
  id: "7f3a0000-0000-4000-8000-000000000001",
  name: "Verein X",
  profile_image_path: null,
  profile_image_url: null,
  participant_count: 3,
  user_count: 2,
  created_at: "2026-01-01T00:00:00Z",
  storage_used_bytes: 0,
  storage_quota_bytes: null,
  enabled_features: [],
  read_only_features: ["finance"],
  addon_features: [],
  plan_code: null,
  plan_name: null,
  billing_cycle: "monthly",
  user_limit_override: null,
  effective_user_limit: null,
  plan_storage_bytes: null,
  package_storage_bytes: 0,
  effective_storage_quota_bytes: null,
  assigned_storage_packages: [],
  discount_percent: 0,
  billing_note: null,
  billing_start_date: null,
  contract_ends_on: null,
  show_on_website: false,
  identity_verified_at: null,
} as unknown as AdminTenantSummary;

function Providers({ children }: { children: React.ReactNode }) {
  return (
    <ToastProvider>
      <ConfirmProvider>{children}</ConfirmProvider>
    </ToastProvider>
  );
}

describe("Mandanten-Detailseite: eingebettete Einstellungen", () => {
  beforeEach(() => {
    browserApiFetchMock.mockReset();
    browserApiFetchMock.mockResolvedValue([]);
  });

  it("zeigt Stammdaten ohne Dialog und lädt keine (auditierte) Benutzerliste", async () => {
    render(<Providers><AdminTenantSettingsModal open onClose={() => undefined} tenant={TENANT} onSaved={() => undefined} embeddedTab="stammdaten" /></Providers>);
    expect(screen.queryByRole("dialog")).not.toBeInTheDocument();
    expect(screen.getByDisplayValue("Verein X")).toBeInTheDocument();
    await waitFor(() => expect(browserApiFetchMock).not.toHaveBeenCalledWith(expect.stringContaining("/users")));
  });

  it("sperrt Formular und Speichern für support (readOnly)", () => {
    render(<Providers><AdminTenantSettingsModal open onClose={() => undefined} tenant={TENANT} onSaved={() => undefined} embeddedTab="stammdaten" readOnly /></Providers>);
    expect(screen.getByDisplayValue("Verein X")).toBeDisabled();
    for (const button of screen.getAllByRole("button")) {
      if (button.getAttribute("type") === "submit") expect(button).toBeDisabled();
    }
  });

  it("zeigt die Benutzer als Tabelle mit E-Mail-Zweitzeile, Login-Status und Suche", async () => {
    const role = (key: string) => [{ id: `r-${key}`, name: null, system_key: key }];
    browserApiFetchMock.mockImplementation((path: string) =>
      Promise.resolve(
        path.endsWith("/users")
          ? [
              { user_id: "u1", display_name: "Sara Keller", email: "sara@example.org", roles: role("admin"), login_enabled: true, is_active: true },
              { user_id: "u2", display_name: "Noah Meier", email: "noah@example.org", roles: role("reader"), login_enabled: false, is_active: true },
              { user_id: "u3", display_name: "Mia Zbinden", email: null, roles: role("writer"), login_enabled: false, is_active: false },
            ]
          : [],
      ),
    );
    render(<Providers><AdminTenantSettingsModal open onClose={() => undefined} tenant={TENANT} onSaved={() => undefined} embeddedTab="benutzer" /></Providers>);

    expect(await screen.findByText("Sara Keller")).toBeInTheDocument();
    expect(screen.getAllByRole("columnheader").map((cell) => cell.textContent)).toEqual(["Name", "Rolle", "Login", "MFA", "Aktion"]);
    const rows = screen.getAllByRole("row").slice(1);
    expect(within(rows[0]).getByText("sara@example.org")).toBeInTheDocument();
    expect(within(rows[0]).getByText("Aktiv")).toHaveClass("badge-success");
    expect(within(rows[1]).getByText("Login deaktiviert")).toBeInTheDocument();
    expect(within(rows[2]).getByText("Konto inaktiv")).toBeInTheDocument();
    // Zeilenaktionen haben einen eindeutigen Namen (mehrere «Löschen» in einer Tabelle).
    expect(screen.getByRole("button", { name: "Mia Zbinden löschen" })).toBeInTheDocument();
    expect(screen.getByText("3 von 3 Benutzern")).toBeInTheDocument();

    fireEvent.change(screen.getByPlaceholderText("Name oder E-Mail"), { target: { value: "noah@" } });
    expect(screen.getAllByRole("row").slice(1)).toHaveLength(1);
    expect(screen.getByText("1 von 3 Benutzern")).toBeInTheDocument();
    fireEvent.change(screen.getByPlaceholderText("Name oder E-Mail"), { target: { value: "niemand" } });
    expect(screen.getByText("Keine Benutzer für diese Suche.")).toBeInTheDocument();
  });

  it("zeigt abgeleitete Status als Text-Badges", () => {
    render(<TenantStatusBadges tenant={TENANT} />);
    expect(screen.getByText("Nur-Lesen")).toBeInTheDocument();
    expect(screen.getByText("Nicht verifiziert")).toBeInTheDocument();
    expect(screen.queryByText("Aktiv")).not.toBeInTheDocument();
  });
});
