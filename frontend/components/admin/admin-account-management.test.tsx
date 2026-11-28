import { render, screen, within } from "@testing-library/react";
import { describe, expect, it, vi } from "vitest";

vi.mock("@/lib/api/client", () => ({ browserApiFetch: vi.fn() }));

import { ConfirmProvider } from "@/contexts/confirm-context";
import { ToastProvider } from "@/contexts/toast-context";
import type { PlatformAdminSummary } from "@/types/api";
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
          <AdminAccountManagement initialAdmins={ADMINS} currentAdminId="a1" />
        </ConfirmProvider>
      </ToastProvider>,
    );
    expect(screen.getAllByRole("columnheader").map((cell) => cell.textContent)).toEqual(["Name", "Rolle", "Passkeys", "Letzte Anmeldung", "Status", "Aktionen"]);
    const rows = screen.getAllByRole("row").slice(1);
    expect(within(rows[0]).getByText("timo@example.org")).toBeInTheDocument();
    expect(within(rows[0]).getByText("Du")).toHaveClass("badge");
    expect(within(rows[0]).getByText("Vollzugriff")).toHaveClass("badge-info");
    expect(within(rows[0]).getByText("Aktiv")).toHaveClass("badge-success");
    // Ohne Passkey ist keine Anmeldung möglich: Warnung, Status nie nur über Farbe.
    expect(within(rows[1]).getByText(/Passkey/)).toHaveClass("badge-warning");
    expect(within(rows[1]).getByText("Deaktiviert")).toHaveClass("badge-neutral");
    // Das eigene Konto lässt sich nicht deaktivieren.
    expect(within(rows[0]).getByRole("button", { name: "Deaktivieren" })).toBeDisabled();
  });
});
