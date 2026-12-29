import { render, screen, within } from "@testing-library/react";
import { describe, expect, it, vi } from "vitest";

vi.mock("@/lib/api/client", () => ({ browserApiFetch: vi.fn() }));

import { ConfirmProvider } from "@/contexts/confirm-context";
import { ToastProvider } from "@/contexts/toast-context";
import type { PlatformAdminSummary } from "@/types/api";
import { PLATFORM_ROLE_PERMISSIONS } from "@/lib/admin/platform-roles.generated";
import { AdminAccountManagement } from "./admin-account-management";

const ADMINS = [
  { id: "a1", email: "timo@example.org", display_name: "Timo Wenger", role: "owner", is_active: true, passkey_count: 3, last_login_at: "2026-11-28T08:12:00Z" },
  { id: "a2", email: "support@example.org", display_name: "Support Extern", role: "support", is_active: false, passkey_count: 0, last_login_at: null },
] as unknown as PlatformAdminSummary[];

describe("AdminAccountManagement", () => {
  it("zeigt E-Mail als Zweitzeile sowie Rolle, Passkeys und Status als Text-Badges", () => {
    render(
      <ToastProvider>
        <ConfirmProvider>
          <AdminAccountManagement initialAdmins={ADMINS} currentAdminId="a1" permissions={PLATFORM_ROLE_PERMISSIONS.owner} />
        </ConfirmProvider>
      </ToastProvider>,
    );
    expect(screen.getAllByRole("columnheader").map((cell) => cell.textContent)).toEqual(["Name", "Rolle", "Passkeys", "Letzte Anmeldung", "Status", "Aktionen"]);
    const rows = screen.getAllByRole("row").slice(1);
    expect(within(rows[0]).getByText("timo@example.org")).toBeInTheDocument();
    expect(within(rows[0]).getByText("Du")).toHaveClass("badge");
    expect(within(rows[0]).getByText("Owner")).toHaveClass("badge-info");
    // bisheriger Wert «support» erscheint als «Nur lesen» (Übernahme 1.20)
    expect(within(rows[1]).getByText("Nur lesen")).toHaveClass("badge");
    expect(within(rows[0]).getByText("Aktiv")).toHaveClass("badge-success");
    // Ohne Passkey ist keine Anmeldung möglich: Warnung, Status nie nur über Farbe.
    expect(within(rows[1]).getByText(/Passkey/)).toHaveClass("badge-warning");
    expect(within(rows[1]).getByText("Deaktiviert")).toHaveClass("badge-neutral");
    // Das eigene Konto lässt sich nicht deaktivieren.
    expect(within(rows[0]).getByRole("button", { name: "Deaktivieren" })).toBeDisabled();
    // Die eigene Rolle ändert eine andere Owner-Person
    expect(within(rows[0]).getByRole("button", { name: "Rolle ändern" })).toBeDisabled();
    expect(within(rows[1]).getByRole("button", { name: "Rolle ändern" })).toBeEnabled();
  });

  it("vergibt nur Rollen nach unten und ohne Verwaltungsrecht gar nichts", () => {
    render(
      <ToastProvider>
        <ConfirmProvider>
          <AdminAccountManagement initialAdmins={ADMINS} currentAdminId="a1" permissions={PLATFORM_ROLE_PERMISSIONS.readonly} />
        </ConfirmProvider>
      </ToastProvider>,
    );
    expect(screen.getByRole("button", { name: "Neuer Admin" })).toBeDisabled();
    for (const button of screen.getAllByRole("button", { name: "Rolle ändern" })) expect(button).toBeDisabled();
  });
});
