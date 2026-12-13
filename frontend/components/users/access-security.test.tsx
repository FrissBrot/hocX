import { fireEvent, render, screen, waitFor, within } from "@testing-library/react";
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
import type { ClassificationPolicy, RoleRead, TenantMfaPolicy } from "@/types/api";

const POLICY: TenantMfaPolicy = {
  require_mfa: false, logins_total: 4, logins_without_mfa: 1,
  require_passkey: false, passkey_role_ids: [], passkey_logins_total: 0, passkey_logins_without: 0,
  capable_admins: 2,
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

it("zeigt den Stand als drei Kacheln aus den vorhandenen Feldern (1.16)", () => {
  render(<AccessSecurity initialPolicy={{ ...POLICY, passkey_role_ids: ["r-kassier"], passkey_logins_total: 3, passkey_logins_without: 1 }} roles={ROLES} />);
  const tiles = screen.getByRole("region", { name: "Stand der Anmeldung" });
  expect(within(tiles).getByText("Nur für Admins")).toBeInTheDocument();
  expect(within(tiles).getByText("3 von 4 Logins eingerichtet")).toBeInTheDocument();
  expect(within(tiles).getByText("Für 1 Rolle")).toBeInTheDocument();
  expect(within(tiles).getByText("2 von 3 betroffenen haben einen")).toBeInTheDocument();
  expect(within(tiles).getByText("Notfallzugang gesichert")).toBeInTheDocument();
});

it("verlangt den Passkey für alle Logins erst nach Rückfrage und speichert (1.13)", async () => {
  browserApiFetchMock.mockResolvedValue({ ...POLICY, require_passkey: true, passkey_logins_total: 4, passkey_logins_without: 3 });
  render(<AccessSecurity initialPolicy={POLICY} roles={ROLES} />);
  const group = screen.getByRole("radiogroup", { name: "Passkey verlangen für" });
  const admins = within(group).getByRole("radio", { name: "Nur Admins" });
  expect(admins).toHaveAttribute("aria-checked", "true");
  // Tastatur: nur die gewählte Option ist im Tab-Fluss, Pfeil nach rechts wählt die nächste
  expect(admins).toHaveAttribute("tabindex", "0");
  fireEvent.click(within(group).getByRole("radio", { name: "Alle Logins" }));
  await waitFor(() => expect(browserApiFetchMock).toHaveBeenCalled());
  expect(confirmMock).toHaveBeenCalledWith(expect.objectContaining({ title: "Passkey für alle Logins verlangen?" }));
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
  fireEvent.click(screen.getByRole("radio", { name: "Alle Logins" }));
  await waitFor(() => expect(confirmMock).toHaveBeenCalled());
  expect(browserApiFetchMock).not.toHaveBeenCalled();
});

it("«Bestimmte Rollen» ohne gespeicherte Rolle zeigt nur die Auswahl und speichert nichts", () => {
  render(<AccessSecurity initialPolicy={POLICY} roles={ROLES} />);
  expect(screen.queryByText("Passkey für diese Rollen verlangen")).not.toBeInTheDocument();
  const admins = screen.getByRole("radio", { name: "Nur Admins" });
  admins.focus();
  fireEvent.keyDown(admins, { key: "ArrowRight" });
  expect(screen.getByRole("radio", { name: "Bestimmte Rollen" })).toHaveAttribute("aria-checked", "true");
  expect(screen.getByText("Passkey für diese Rollen verlangen")).toBeInTheDocument();
  expect(browserApiFetchMock).not.toHaveBeenCalled();
});

it("«Nur Admins» nach gespeicherten Rollen setzt die Rollen zurück", async () => {
  browserApiFetchMock.mockResolvedValue(POLICY);
  render(<AccessSecurity initialPolicy={{ ...POLICY, passkey_role_ids: ["r-kassier"] }} roles={ROLES} />);
  expect(screen.getByText("Passkey für diese Rollen verlangen")).toBeInTheDocument();
  fireEvent.click(screen.getByRole("radio", { name: "Nur Admins" }));
  await waitFor(() => expect(browserApiFetchMock).toHaveBeenCalledWith("/api/users/passkey-policy", expect.objectContaining({
    body: JSON.stringify({ require_passkey: false, role_ids: [] }),
  })));
  // Lockern über die Auswahl nur nach Rückfrage (Pfeiltasten wählen sofort)
  expect(confirmMock).toHaveBeenCalledWith(expect.objectContaining({ title: "Passkey-Pflicht lockern?" }));
});

it("Lockern von «Alle Logins» per Pfeiltaste: abgelehnte Rückfrage speichert nichts", async () => {
  confirmMock.mockResolvedValueOnce(false);
  render(<AccessSecurity initialPolicy={{ ...POLICY, require_passkey: true }} roles={ROLES} />);
  const all = screen.getByRole("radio", { name: "Alle Logins" });
  all.focus();
  fireEvent.keyDown(all, { key: "ArrowRight" });
  await waitFor(() => expect(confirmMock).toHaveBeenCalledWith(expect.objectContaining({ title: "Passkey-Pflicht lockern?" })));
  expect(browserApiFetchMock).not.toHaveBeenCalled();
  expect(screen.getByRole("radio", { name: "Alle Logins" })).toHaveAttribute("aria-checked", "true");
});

it("zweiter Faktor für alle: Rückfrage nennt, wer schon einen hat", async () => {
  browserApiFetchMock.mockResolvedValue({ ...POLICY, require_mfa: true });
  render(<AccessSecurity initialPolicy={POLICY} roles={ROLES} />);
  expect(screen.getByRole("progressbar", { name: "Logins mit zweitem Faktor" })).toBeInTheDocument();
  fireEvent.click(screen.getByRole("switch", { name: "Zweiter Faktor für alle Logins" }));
  await waitFor(() => expect(browserApiFetchMock).toHaveBeenCalled());
  expect(confirmMock).toHaveBeenCalledWith(expect.objectContaining({
    title: "Zweiten Faktor für alle verlangen?",
    message: expect.stringContaining("3 Logins haben schon einen und merken nichts."),
  }));
  expect(await screen.findByRole("alert")).toHaveTextContent(/1 von 4 Logins hat noch kein MFA/);
});

it("eine Admin-Person: Hinweis mit Weg zu «Wer hat Zugriff», laufende Rücksetzungen mit Aktion", async () => {
  browserApiFetchMock.mockResolvedValue(POLICY);
  render(<AccessSecurity initialPolicy={{
    ...POLICY, capable_admins: 1,
    passkey_resets: [{ user_id: "u-1", display_name: "Nico Bär", link_pending: true, support_reset_due_at: null }],
  }} roles={ROLES} />);
  expect(screen.getByRole("link", { name: "Zweite Person bestimmen" })).toHaveAttribute("href", "/users");
  expect(screen.getByText("Zweite Person empfohlen")).toBeInTheDocument();
  fireEvent.click(screen.getByRole("button", { name: "Link neu senden" }));
  await waitFor(() => expect(browserApiFetchMock).toHaveBeenCalledWith("/api/users/u-1/mfa/passkey-reset-link", { method: "POST" }));
});

it("Karte «Protokolle»: Abweichungen eingeklappt ohne Einträge, offen mit Einträgen", async () => {
  const classification = { sensitive_internal_allowed: false } as ClassificationPolicy;
  browserApiFetchMock.mockResolvedValueOnce([]);
  const { unmount } = render(<AccessSecurity initialPolicy={POLICY} roles={ROLES} initialFourEyes={true} classificationPolicy={classification} />);
  expect(screen.getByRole("heading", { name: "Protokolle" })).toBeInTheDocument();
  expect(screen.getByRole("switch", { name: "Vier-Augen-Prinzip" })).toBeChecked();
  expect(screen.getByRole("switch", { name: "Bussen und Ein- und Austritte dürfen «Intern» bleiben" })).not.toBeChecked();
  await waitFor(() => expect(document.querySelector("details")).not.toBeNull());
  await waitFor(() => expect(browserApiFetchMock).toHaveBeenCalledWith("/api/classification/deviations"));
  expect(document.querySelector("details")?.open).toBe(false);
  unmount();
  browserApiFetchMock.mockResolvedValueOnce([{
    protocol_id: "p-1", protocol_number: "24", title: "Vorstandssitzung", protocol_date: "2026-11-12",
    level: 1, content_level: 2, cause: "exception",
  }]);
  render(<AccessSecurity initialPolicy={POLICY} roles={ROLES} initialFourEyes={null} classificationPolicy={classification} />);
  expect(await screen.findByText("24 – Vorstandssitzung")).toBeInTheDocument();
  await waitFor(() => expect(document.querySelector("details")?.open).toBe(true));
  expect(screen.queryByRole("switch", { name: "Vier-Augen-Prinzip" })).not.toBeInTheDocument();
});

it("ohne settings.manage keine Karte «Protokolle»", () => {
  render(<AccessSecurity initialPolicy={POLICY} roles={ROLES} />);
  expect(screen.queryByRole("heading", { name: "Protokolle" })).not.toBeInTheDocument();
});
