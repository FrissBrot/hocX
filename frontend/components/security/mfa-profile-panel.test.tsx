// Profil › Sicherheit › MFA: Die Standardmethode kam als fertiger deutscher Text aus dem Backend
// (`preferred_factor_label`: «Authenticator-App», «2 Authenticator-Apps») und stand so auch in
// der englischen, französischen und italienischen Oberfläche.
import fs from "node:fs";
import path from "node:path";

import { fireEvent, render, screen, waitFor, within } from "@testing-library/react";
import { expect, it, vi } from "vitest";

const api = vi.hoisted(() => vi.fn());
vi.mock("@/lib/api/client", () => ({ browserApiFetch: (url: string, init?: unknown) => api(url, init) }));
vi.mock("@/contexts/toast-context", () => ({ useToast: () => vi.fn() }));
vi.mock("@/contexts/confirm-context", () => ({ useConfirm: () => vi.fn() }));
vi.mock("next-intl", async (importOriginal) => {
  const actual = await importOriginal<typeof import("next-intl")>();
  const dir = path.join(process.cwd(), "messages", "en");
  const messages = Object.fromEntries(
    fs.readdirSync(dir).filter((file) => file.endsWith(".json")).map((file) => [file.replace(/\.json$/, ""), JSON.parse(fs.readFileSync(path.join(dir, file), "utf8"))]),
  );
  return { ...actual, useTranslations: (namespace?: string) => actual.createTranslator({ locale: "en", messages, namespace }), useLocale: () => "en" };
});

import { MfaProfilePanel } from "./mfa-profile-panel";

it("shows the default method in the UI language, not the German backend label", async () => {
  api.mockResolvedValue({
    required: false,
    has_factors: true,
    can_add_passkey_here: true,
    preferred_factor_type: "totp",
    preferred_factor_label: "2 Authenticator-Apps",
    factors: [
      { id: "f1", factor_type: "totp", label: "Phone", created_at: "2026-11-01T08:00:00Z", last_used_at: null },
      { id: "f2", factor_type: "totp", label: "Tablet", created_at: "2026-11-02T08:00:00Z", last_used_at: null },
    ],
  });
  render(<MfaProfilePanel open />);
  expect(await screen.findByText("Login default: TOTP")).toBeInTheDocument();
  expect(screen.queryByText(/Authenticator-Apps?/)).toBeNull();
});

it("names factors without a custom label by their translated type (no stored German default, 1.7)", async () => {
  api.mockResolvedValue({
    required: false,
    has_factors: true,
    can_add_passkey_here: true,
    preferred_factor_type: "webauthn",
    preferred_factor_label: null,
    factors: [
      { id: "f1", factor_type: "totp", label: null, created_at: "2026-11-01T08:00:00Z", last_used_at: null },
      { id: "f2", factor_type: "webauthn", label: "", created_at: "2026-11-02T08:00:00Z", last_used_at: null },
      { id: "f3", factor_type: "webauthn", label: "YubiKey", created_at: "2026-11-03T08:00:00Z", last_used_at: null },
    ],
  });
  render(<MfaProfilePanel open />);
  expect(await screen.findByText("Authenticator app")).toBeInTheDocument();
  expect(screen.getByText("YubiKey")).toBeInTheDocument();
  // Typ-Pille «Passkey» plus der übersetzte Name des unbenannten Passkeys
  expect(screen.getAllByText("Passkey").length).toBeGreaterThanOrEqual(2);
  expect(screen.queryByText(/für /)).toBeNull();
});

it("sets up TOTP in three steps and can make it the login default", async () => {
  const overview = { required: true, has_factors: false, can_add_passkey_here: false, preferred_factor_type: null, preferred_factor_label: null, factors: [] };
  const withTotp = { ...overview, has_factors: true, factors: [{ id: "f1", factor_type: "totp", label: "Phone", created_at: "2026-11-01T08:00:00Z", last_used_at: null }] };
  api.mockImplementation((url: string) => {
    if (url.endsWith("/totp/start")) return Promise.resolve({ flow_token: "flow", secret: "S", manual_entry_key: "JBSW Y3DP", provisioning_uri: "otpauth://totp/hocx", issuer: "hocX", account_name: "a" });
    if (url.endsWith("/totp/complete")) return Promise.resolve(withTotp);
    if (url.endsWith("/preferred-method")) return Promise.resolve({ ...withTotp, preferred_factor_type: "totp" });
    return Promise.resolve(overview);
  });
  render(<MfaProfilePanel open />);
  expect(await screen.findByText("No second factor")).toBeInTheDocument();
  // Ohne Passkey-Möglichkeit auf dieser Domain: kein Passkey-Knopf, dafür der Hinweis
  expect(screen.queryByRole("button", { name: "Add passkey" })).toBeNull();
  fireEvent.click(screen.getByRole("button", { name: "Set up TOTP" }));
  const dialog = await screen.findByRole("dialog", { name: "Set up authenticator app" });
  expect(await within(dialog).findByText("JBSW Y3DP")).toBeInTheDocument();
  expect(within(dialog).getByText("1. Connect app").closest("li")).toHaveAttribute("aria-current", "step");
  fireEvent.click(within(dialog).getByRole("button", { name: "Next" }));
  const confirmButton = within(dialog).getByRole("button", { name: "Confirm" });
  expect(confirmButton).toBeDisabled();
  fireEvent.change(within(dialog).getByLabelText("Six-digit code from the app"), { target: { value: "12 34 56" } });
  fireEvent.click(within(dialog).getByRole("checkbox", { name: "Set as login default" }));
  fireEvent.click(confirmButton);
  expect(await within(dialog).findByText("Authenticator app set up")).toBeInTheDocument();
  const complete = api.mock.calls.find(([url]) => String(url).endsWith("/totp/complete"));
  expect(JSON.parse((complete![1] as { body: string }).body)).toMatchObject({ flow_token: "flow", code: "123456" });
  expect(api).toHaveBeenCalledWith("/api/users/me/mfa/preferred-method", expect.objectContaining({ method: "PATCH" }));
  fireEvent.click(within(dialog).getByRole("button", { name: "Done" }));
  await waitFor(() => expect(screen.queryByRole("dialog")).toBeNull());
  // Letzter Pflicht-Faktor: Entfernen gesperrt
  expect(screen.getByRole("button", { name: "Remove Phone" })).toBeDisabled();
});

it("offers the login default only for configured methods", async () => {
  api.mockResolvedValue({
    required: false,
    has_factors: true,
    can_add_passkey_here: true,
    preferred_factor_type: "totp",
    preferred_factor_label: null,
    factors: [{ id: "f1", factor_type: "totp", label: "Phone", created_at: "2026-11-01T08:00:00Z", last_used_at: null }],
  });
  render(<MfaProfilePanel open />);
  const group = await screen.findByRole("radiogroup", { name: "Login default" });
  expect(within(group).getByRole("radio", { name: /TOTP/ })).toHaveAttribute("aria-checked", "true");
  expect(within(group).getByRole("radio", { name: /Passkey/ })).toBeDisabled();
  expect(screen.getByRole("button", { name: "Add passkey" })).toHaveClass("button-primary");
});

it("shows the 24-hour protection period of a new factor (1.13, TM-14)", async () => {
  api.mockResolvedValue({
    required: false,
    has_factors: true,
    can_add_passkey_here: true,
    preferred_factor_type: "totp",
    preferred_factor_label: null,
    factors: [
      { id: "f1", factor_type: "totp", label: "Phone", created_at: "2026-11-01T08:00:00Z", last_used_at: null },
      { id: "f2", factor_type: "webauthn", label: "New", created_at: "2026-12-04T08:00:00Z", last_used_at: null, cooldown_until: "2099-12-05T08:00:00Z" },
    ],
  });
  render(<MfaProfilePanel open />);
  expect(await screen.findByText(/can't remove other factors or change your login email/)).toBeInTheDocument();
});
