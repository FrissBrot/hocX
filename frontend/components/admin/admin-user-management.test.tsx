import { fireEvent, render, screen, waitFor, within } from "@testing-library/react";
import { beforeEach, describe, expect, it, vi } from "vitest";

const browserApiFetchMock = vi.fn();
vi.mock("@/lib/api/client", () => ({
  browserApiFetch: (...args: unknown[]) => browserApiFetchMock(...args),
}));

const replaceMock = vi.fn();
vi.mock("next/navigation", () => ({
  usePathname: () => "/admin/users",
  useRouter: () => ({ replace: replaceMock, push: vi.fn() }),
  useSearchParams: () => new URLSearchParams(""),
}));

import { ConfirmProvider } from "@/contexts/confirm-context";
import { ToastProvider } from "@/contexts/toast-context";
import { serverTableStateFromParams, serverTableUrlQuery } from "@/lib/admin/use-server-table";
import type { AdminUserPage, UserSummary } from "@/types/api";
import { AdminUserManagement, USER_TABLE } from "./admin-user-management";

const TENANT = "0193a1b2-0000-7000-8000-000000000001";

function user(overrides: Partial<UserSummary>): UserSummary {
  return {
    id: "u1", first_name: "Anna", last_name: "Muster", display_name: "Anna Muster", email: "anna@example.org", preferred_language: "de",
    is_active: true, external_identity_json: {}, tenant_id: TENANT, tenant_name: "Alpha Verein",
    roles: [{ id: "r1", name: null, system_key: "admin" }], login_enabled: true, mfa_enabled: true,
    created_at: "2026-01-01T00:00:00Z", updated_at: "2026-01-01T00:00:00Z",
    ...overrides,
  } as UserSummary;
}

const PAGE: AdminUserPage = {
  total: 3,
  items: [
    user({}),
    user({ id: "u2", display_name: "Ben Beispiel", email: "ben@example.org", mfa_enabled: false }),
    user({ id: "u3", display_name: "Cleo Test", email: null, login_enabled: false, mfa_enabled: false, is_active: false }),
  ],
};

function renderUsers(page: AdminUserPage = PAGE) {
  return render(
    <ToastProvider>
      <ConfirmProvider>
        <AdminUserManagement initialPage={page} />
      </ConfirmProvider>
    </ToastProvider>,
  );
}

describe("AdminUserManagement", () => {
  beforeEach(() => {
    window.localStorage.clear();
    browserApiFetchMock.mockReset();
    browserApiFetchMock.mockResolvedValue(PAGE);
    replaceMock.mockReset();
  });

  it("zeigt E-Mail als Zweitzeile, den Mandanten als Link sowie Login und MFA als Badge", () => {
    renderUsers();
    const rows = screen.getAllByRole("row").slice(1);
    expect(within(rows[0]).getByText("anna@example.org")).toBeInTheDocument();
    expect(within(rows[0]).getByRole("link", { name: "Alpha Verein" })).toHaveAttribute("href", `/admin/tenants/${TENANT}/users`);
    expect(within(rows[0]).getAllByText("Aktiv", { selector: ".badge" })).toHaveLength(2);
    expect(within(rows[1]).getByText("Kein Faktor")).toHaveClass("badge-warning");
    expect(within(rows[2]).getByText("Konto inaktiv")).toBeInTheDocument();
    expect(within(rows[2]).getByText("Kein Faktor")).toHaveClass("badge-neutral");
    // Die Zeile bleibt per Tastatur über den Namen erreichbar.
    expect(within(rows[0]).getByRole("button", { name: "Anna Muster" })).toHaveClass("table-row-link");
  });

  it("zeigt letzte Anmeldung, Art der Faktoren und den Status «Eingeladen»", () => {
    renderUsers({
      total: 3,
      items: [
        { ...user({}), last_login_at: "2026-11-28T15:02:00Z", mfa_passkey_count: 2, mfa_totp: true },
        { ...user({ id: "u2", display_name: "Ben Beispiel", mfa_enabled: true }), last_login_at: null, mfa_passkey_count: 0, mfa_totp: true },
        { ...user({ id: "u3", display_name: "Noah Neu", login_enabled: false, mfa_enabled: false }), invite_pending: true },
      ],
    });
    expect(screen.getByRole("columnheader", { name: "Letzte Anmeldung" })).toBeInTheDocument();
    const rows = screen.getAllByRole("row").slice(1);
    expect(within(rows[0]).getByText("2 Passkeys + TOTP")).toHaveClass("badge-success");
    expect(within(rows[0]).getByText(/28\.11\.2026/)).toBeInTheDocument();
    expect(within(rows[1]).getByText("TOTP")).toBeInTheDocument();
    expect(within(rows[1]).getAllByRole("cell")[5]).toHaveTextContent("–");
    expect(within(rows[2]).getByText("Eingeladen")).toHaveClass("badge-info");
  });

  it("bleibt bei «Aktiv», wenn der Server keine Faktor-Art liefert", () => {
    renderUsers();
    expect(within(screen.getAllByRole("row")[1]).getAllByText("Aktiv", { selector: ".badge" })).toHaveLength(2);
  });

  it("filtert nach Rolle und MFA über Codes", async () => {
    renderUsers();
    fireEvent.change(screen.getByLabelText("MFA"), { target: { value: "off" } });
    await waitFor(() => expect(browserApiFetchMock).toHaveBeenCalledWith(expect.stringContaining("mfa=off"), expect.anything()));
    fireEvent.change(screen.getByLabelText("Rolle"), { target: { value: "kassier" } });
    await waitFor(() => expect(browserApiFetchMock).toHaveBeenCalledWith(expect.stringContaining("role=kassier"), expect.anything()));
  });

  it("schreibt nur IDs und Codes in die URL, nie den Suchbegriff", () => {
    const state = serverTableStateFromParams(new URLSearchParams(`tenant_id=${TENANT}&role=admin&mfa=maybe&q=anna`), USER_TABLE);
    expect(state.filters).toEqual({ tenant_id: TENANT, role: "admin", mfa: "", q: "" });
    const url = serverTableUrlQuery({ ...state, filters: { ...state.filters, q: "anna@example.org", mfa: "on" } }, USER_TABLE).toString();
    expect(url).toContain("mfa=on");
    expect(url).not.toContain("anna");
  });

  it("zeigt bei gesetztem Filter einen eigenen leeren Zustand", async () => {
    browserApiFetchMock.mockResolvedValue({ items: [], total: 0 });
    renderUsers({ items: [], total: 0 });
    expect(screen.getByText("Keine Teilnehmer gefunden.")).toBeInTheDocument();
    fireEvent.change(screen.getByLabelText("MFA"), { target: { value: "on" } });
    expect(await screen.findByText("Keine Konten für diese Auswahl.")).toBeInTheDocument();
  });
});
