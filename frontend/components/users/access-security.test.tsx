import { fireEvent, render, screen, waitFor } from "@testing-library/react";
import { beforeEach, expect, it, vi } from "vitest";

const browserApiFetchMock = vi.hoisted(() => vi.fn());
const showToastMock = vi.hoisted(() => vi.fn());
const confirmMock = vi.hoisted(() => vi.fn(async () => true));
vi.mock("@/lib/api/client", async (importOriginal) => {
  const actual = await importOriginal<typeof import("@/lib/api/client")>();
  return { ...actual, browserApiFetch: (...args: unknown[]) => browserApiFetchMock(...args) };
});
vi.mock("@/contexts/toast-context", () => ({ useToast: () => showToastMock }));
vi.mock("@/contexts/confirm-context", () => ({ useConfirm: () => confirmMock }));

import { AccessSecurity } from "./access-security";
import type { RoleRead, TenantMfaPolicy } from "@/types/api";

const POLICY: TenantMfaPolicy = {
  require_mfa: false, logins_total: 4, logins_without_mfa: 1,
  require_passkey: false, passkey_role_ids: [], passkey_logins_total: 0, passkey_logins_without: 0,
};
const ROLES = [
  { id: "r-admin", name: null, system_key: "admin", permissions: [], user_count: 1, locked: true },
  { id: "r-kassier", name: null, system_key: "kassier", permissions: [], user_count: 2, locked: false },
] as unknown as RoleRead[];

beforeEach(() => {
  browserApiFetchMock.mockReset();
  showToastMock.mockReset();
  confirmMock.mockClear();
});

it("verlangt den Passkey für alle Logins erst nach Rückfrage und speichert (1.13)", async () => {
  browserApiFetchMock.mockResolvedValue({ ...POLICY, require_passkey: true, passkey_logins_total: 4, passkey_logins_without: 3 });
  render(<AccessSecurity initialPolicy={POLICY} roles={ROLES} />);
  const toggle = screen.getByRole("switch", { name: /Passkey für alle Logins verlangen/ });
  // Tastatur: Schalter ist fokussierbar
  toggle.focus();
  expect(document.activeElement).toBe(toggle);
  fireEvent.click(toggle);
  await waitFor(() => expect(browserApiFetchMock).toHaveBeenCalled());
  expect(confirmMock).toHaveBeenCalled();
  expect(browserApiFetchMock).toHaveBeenCalledWith("/api/users/passkey-policy", expect.objectContaining({
    method: "PUT", body: JSON.stringify({ require_passkey: true, role_ids: [] }),
  }));
  expect(await screen.findByText(/3 von 4 betroffenen Logins/)).toBeInTheDocument();
  // Rollenauswahl entfällt, solange alle Logins betroffen sind
  expect(screen.queryByText("Passkey für diese Rollen verlangen")).not.toBeInTheDocument();
});

it("abgelehnte Rückfrage speichert nichts", async () => {
  confirmMock.mockResolvedValueOnce(false);
  render(<AccessSecurity initialPolicy={POLICY} roles={ROLES} />);
  fireEvent.click(screen.getByRole("switch", { name: /Passkey für alle Logins verlangen/ }));
  await waitFor(() => expect(confirmMock).toHaveBeenCalled());
  expect(browserApiFetchMock).not.toHaveBeenCalled();
});

it("zeigt die Rollenauswahl, solange nicht alle Logins betroffen sind", () => {
  render(<AccessSecurity initialPolicy={{ ...POLICY, passkey_role_ids: ["r-kassier"] }} roles={ROLES} />);
  expect(screen.getByText("Passkey für diese Rollen verlangen")).toBeInTheDocument();
});
