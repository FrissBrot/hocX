import { fireEvent, render, screen, waitFor } from "@testing-library/react";
import { beforeEach, expect, it, vi } from "vitest";

const api = vi.hoisted(() => vi.fn());
vi.mock("@/lib/api/client", async (importOriginal) => {
  const actual = await importOriginal<typeof import("@/lib/api/client")>();
  return { ...actual, browserApiFetch: (url: string, init?: { method?: string; body?: string }) => api(url, init) };
});
vi.mock("next/navigation", () => ({ useRouter: () => ({ replace: vi.fn(), push: vi.fn(), refresh: vi.fn() }) }));
const maintenanceState = vi.hoisted(() => ({ status: null as unknown }));
vi.mock("@/lib/maintenance", async (importOriginal) => {
  const actual = await importOriginal<typeof import("@/lib/maintenance")>();
  return { ...actual, useMaintenanceStatus: () => ({ status: maintenanceState.status, loaded: true }) };
});
const webauthn = vi.hoisted(() => ({
  browserSupportsPasskeys: vi.fn(() => false),
  createPasskeyCredential: vi.fn(),
  getPasskeyAssertion: vi.fn(),
}));
vi.mock("@/lib/webauthn", () => webauthn);

import { ApiError } from "@/lib/api/client";
import LoginPage from "./page";

const PENDING_TOTP = {
  status: "verification_required",
  ticket: "ticket-1",
  required: false,
  user_display_name: "Test Person",
  user_email: "person@example.com",
  tenant_name: "Pfadi Test",
  available_methods: [{ factor_type: "totp", label: "Auth App" }],
  default_factor_type: "totp",
  default_factor_label: "Auth App",
  can_add_totp: false,
  can_add_passkey: false,
};

beforeEach(() => {
  vi.clearAllMocks();
  maintenanceState.status = null;
  webauthn.browserSupportsPasskeys.mockReturnValue(false);
});

function submitPassword() {
  fireEvent.change(screen.getByLabelText("E-Mail"), { target: { value: "person@example.com" } });
  fireEvent.change(screen.getByLabelText("Passwort"), { target: { value: "ein-langes-passwort" } });
  fireEvent.click(screen.getByRole("button", { name: "Anmelden" }));
}

async function loginUntilTotp() {
  render(<LoginPage />);
  submitPassword();
  const code = await screen.findByLabelText("Code aus der Authenticator-App");
  fireEvent.change(code, { target: { value: "123456" } });
  fireEvent.click(screen.getByRole("button", { name: "Bestätigen" }));
}

it("shows a wrong TOTP code in the UI language instead of the raw backend text", async () => {
  api.mockImplementation((url: string) => {
    if (url === "/api/auth/login") return Promise.resolve({ authenticated: false, mfa: PENDING_TOTP });
    if (url === "/api/auth/mfa/totp/verify") {
      return Promise.reject(new ApiError("ROHER BACKEND-TEXT", "auth", 401, { code: "totp_invalid", message: "ROHER BACKEND-TEXT" }));
    }
    return Promise.resolve(null);
  });

  await loginUntilTotp();

  await waitFor(() => expect(screen.getByRole("alert")).toHaveTextContent("Der Code ist nicht gültig. Bitte prüfe die Uhrzeit deines Geräts und versuche es erneut."));
  expect(screen.queryByText("ROHER BACKEND-TEXT")).not.toBeInTheDocument();
});

it("shows a disabled login in the UI language", async () => {
  api.mockImplementation((url: string) => {
    if (url === "/api/auth/login") {
      return Promise.reject(new ApiError("ROHER BACKEND-TEXT", "auth", 403, { code: "login_disabled", message: "ROHER BACKEND-TEXT" }));
    }
    return Promise.resolve(null);
  });

  render(<LoginPage />);
  submitPassword();

  await waitFor(() => expect(screen.getByRole("alert")).toHaveTextContent("Die Anmeldung ist für dieses Konto deaktiviert."));
});

it("shows a tenant locked for deletion in the UI language instead of the raw backend text", async () => {
  api.mockImplementation((url: string) => {
    if (url === "/api/auth/login") {
      return Promise.reject(new ApiError("ROHER BACKEND-TEXT", "auth", 403, { code: "tenant_locked", message: "ROHER BACKEND-TEXT" }));
    }
    return Promise.resolve(null);
  });

  render(<LoginPage />);
  submitPassword();

  await waitFor(() => expect(screen.getByRole("alert")).toHaveTextContent("Diese Organisation ist gesperrt. Eine Anmeldung ist nicht möglich."));
  expect(screen.queryByText("ROHER BACKEND-TEXT")).not.toBeInTheDocument();
});

it("shows a clear message when sign-in needs an email code but email delivery is down", async () => {
  api.mockImplementation((url: string) => {
    if (url === "/api/auth/login") {
      return Promise.reject(new ApiError("ROHER BACKEND-TEXT", "auth", 503, { code: "auth_email_unavailable", message: "ROHER BACKEND-TEXT" }));
    }
    return Promise.resolve(null);
  });

  render(<LoginPage />);
  submitPassword();

  await waitFor(() => expect(screen.getByRole("alert")).toHaveTextContent("Anmeldung aktuell nicht möglich, wende dich an deinen Administrator."));
  expect(screen.queryByText("ROHER BACKEND-TEXT")).not.toBeInTheDocument();
});

it("falls back silently to the focused passkey button when the automatic start is not allowed", async () => {
  webauthn.browserSupportsPasskeys.mockReturnValue(true);
  webauthn.getPasskeyAssertion.mockRejectedValueOnce(new DOMException("Gesture required", "NotAllowedError"));
  api.mockImplementation((url: string) => {
    if (url === "/api/auth/login") {
      return Promise.resolve({
        authenticated: false,
        mfa: {
          ...PENDING_TOTP,
          available_methods: [{ factor_type: "webauthn", label: "Passkey" }],
          default_factor_type: "webauthn",
          default_factor_label: "Passkey",
        },
      });
    }
    if (url === "/api/auth/mfa/passkeys/assertion/start") return Promise.resolve({ flow_token: "flow-1", public_key: {} });
    return Promise.resolve(null);
  });

  render(<LoginPage />);
  submitPassword();

  const button = await screen.findByRole("button", { name: "Passkey verwenden" });
  await waitFor(() => expect(button).toHaveFocus());
  expect(webauthn.getPasskeyAssertion).toHaveBeenCalledTimes(1);
  expect(screen.queryByRole("alert")).not.toBeInTheDocument();
});

it("answers wrong email and wrong password with the same message and marks both fields", async () => {
  api.mockImplementation((url: string) => {
    if (url === "/api/auth/login") {
      return Promise.reject(new ApiError("Invalid", "auth", 401, { code: "invalid_credentials", message: "Invalid" }));
    }
    return Promise.resolve(null);
  });
  render(<LoginPage />);
  expect(screen.getByLabelText("E-Mail")).toHaveFocus();
  submitPassword();
  await waitFor(() => expect(screen.getByRole("alert")).toHaveTextContent("E-Mail oder Passwort stimmt nicht."));
  expect(screen.getByLabelText("E-Mail")).toHaveAttribute("aria-invalid", "true");
  expect(screen.getByLabelText("Passwort")).toHaveAttribute("aria-invalid", "true");
});

it("shows and hides the password with a pressed toggle", () => {
  api.mockResolvedValue(null);
  render(<LoginPage />);
  const field = screen.getByLabelText("Passwort");
  expect(field).toHaveAttribute("type", "password");
  expect(field).toHaveAttribute("autocomplete", "current-password");
  const toggle = screen.getByRole("button", { name: "Anzeigen" });
  fireEvent.click(toggle);
  expect(field).toHaveAttribute("type", "text");
  expect(screen.getByRole("button", { name: "Verbergen" })).toHaveAttribute("aria-pressed", "true");
});

it("uses one code field for paste and autofill and submits with Enter", async () => {
  api.mockImplementation((url: string) => {
    if (url === "/api/auth/login") return Promise.resolve({ authenticated: false, mfa: PENDING_TOTP });
    if (url === "/api/auth/mfa/totp/verify") return Promise.resolve({ authenticated: true, bridge_redirect_url: null, mfa: null });
    return Promise.resolve(null);
  });
  render(<LoginPage />);
  submitPassword();
  const code = await screen.findByLabelText("Code aus der Authenticator-App");
  await waitFor(() => expect(code).toHaveFocus());
  expect(code).toHaveAttribute("autocomplete", "one-time-code");
  expect(code).toHaveAttribute("inputmode", "numeric");
  expect(screen.getByRole("button", { name: "Bestätigen" })).toBeDisabled();
  // Eingefügt mit Leerzeichen/Bindestrich: nur die Ziffern zählen
  fireEvent.change(code, { target: { value: "12 34-56" } });
  expect(code).toHaveValue("123456");
  fireEvent.submit(code.closest("form")!);
  await waitFor(() => expect(api).toHaveBeenCalledWith("/api/auth/mfa/totp/verify", { method: "POST", body: JSON.stringify({ ticket: "ticket-1", code: "123456" }) }));
  // Konto, mit dem angemeldet wird, steht oben neben «Zurück»
  expect(screen.getByText("person@example.com")).toBeInTheDocument();
});

it("lets the person pick a method when none is preferred and goes back to the password step", async () => {
  webauthn.browserSupportsPasskeys.mockReturnValue(true);
  api.mockImplementation((url: string) => {
    if (url === "/api/auth/login") {
      return Promise.resolve({
        authenticated: false,
        mfa: {
          ...PENDING_TOTP,
          available_methods: [{ factor_type: "totp", label: "App" }, { factor_type: "webauthn", label: "Passkey" }],
          default_factor_type: null,
          default_factor_label: null,
        },
      });
    }
    return Promise.resolve(null);
  });
  render(<LoginPage />);
  submitPassword();
  const heading = await screen.findByRole("heading", { name: "Wie möchtest du bestätigen?" });
  await waitFor(() => expect(heading).toHaveFocus());
  fireEvent.click(screen.getByRole("button", { name: /Code aus der App/ }));
  expect(await screen.findByLabelText("Code aus der Authenticator-App")).toBeInTheDocument();
  fireEvent.click(screen.getByRole("button", { name: "Andere Methode wählen" }));
  fireEvent.click(await screen.findByRole("button", { name: /Zurück/ }));
  // Selbst geöffnete Auswahl: «Zurück» führt zur vorherigen Methode
  expect(await screen.findByLabelText("Code aus der Authenticator-App")).toBeInTheDocument();
  fireEvent.click(screen.getByRole("button", { name: /Zurück/ }));
  expect(await screen.findByRole("heading", { name: "Anmelden" })).toBeInTheDocument();
  expect(webauthn.getPasskeyAssertion).not.toHaveBeenCalled();
});

it("secures the account: grace period, «Später einrichten» and connecting the authenticator app", async () => {
  api.mockImplementation((url: string) => {
    if (url === "/api/auth/login") {
      return Promise.resolve({
        authenticated: false,
        mfa: {
          ...PENDING_TOTP,
          status: "setup_required",
          available_methods: [],
          default_factor_type: null,
          default_factor_label: null,
          can_add_totp: true,
          can_add_passkey: true,
          required_by_tenant: true,
          can_skip: true,
          grace_until: "2026-12-05T12:00:00Z",
        },
      });
    }
    if (url === "/api/auth/mfa/totp/setup/start") {
      return Promise.resolve({ flow_token: "flow-1", secret: "JBSWY3DPEHPK3PXP", manual_entry_key: "JBSW Y3DP EHPK 3PXP", provisioning_uri: "otpauth://totp/hocX:person%40example.com?secret=JBSWY3DPEHPK3PXP&issuer=hocX", issuer: "hocX", account_name: "person@example.com" });
    }
    if (url === "/api/auth/mfa/totp/setup/complete") return Promise.resolve({ authenticated: true, bridge_redirect_url: null, mfa: null });
    return Promise.resolve(null);
  });
  render(<LoginPage />);
  submitPassword();
  expect(await screen.findByRole("heading", { name: "Konto absichern" })).toBeInTheDocument();
  expect(screen.getByText(/Pfadi Test verlangt bei der Anmeldung einen zweiten Schritt/)).toBeInTheDocument();
  expect(screen.getByText(/Du kannst das bis .* aufschieben/)).toBeInTheDocument();
  expect(screen.getByRole("button", { name: "Später einrichten" })).toBeInTheDocument();
  // Ohne Passkey-Unterstützung im Browser ist die Authenticator-App vorgewählt
  expect(screen.getByRole("radio", { name: /Passkey/ })).toBeDisabled();
  expect(screen.getByRole("radio", { name: /Authenticator-App/ })).toBeChecked();
  fireEvent.click(screen.getByRole("button", { name: "Weiter" }));
  expect(await screen.findByRole("heading", { name: "Authenticator-App verbinden" })).toBeInTheDocument();
  expect(screen.getByRole("link", { name: "In Authenticator-App öffnen" })).toHaveAttribute("href", expect.stringMatching(/^otpauth:\/\/totp\//));
  const [showKey] = screen.getAllByRole("button", { name: "Schlüssel anzeigen" });
  expect(showKey).toHaveAttribute("aria-expanded", "false");
  fireEvent.click(showKey);
  expect(screen.getByText("JBSW Y3DP EHPK 3PXP")).toBeInTheDocument();
  fireEvent.change(screen.getByLabelText("Code aus der App"), { target: { value: "654321" } });
  fireEvent.click(screen.getByRole("button", { name: "Aktivieren und anmelden" }));
  await waitFor(() => expect(api).toHaveBeenCalledWith("/api/auth/mfa/totp/setup/complete", { method: "POST", body: JSON.stringify({ flow_token: "flow-1", code: "654321", label: null }) }));
});

it("skips the setup only through the backend and hides «Später einrichten» when it is mandatory", async () => {
  let canSkip = true;
  api.mockImplementation((url: string) => {
    if (url === "/api/auth/login") {
      return Promise.resolve({
        authenticated: false,
        mfa: { ...PENDING_TOTP, status: "setup_required", available_methods: [], default_factor_type: null, can_add_totp: true, can_add_passkey: false, can_skip: canSkip, grace_until: null },
      });
    }
    if (url === "/api/auth/mfa/setup/skip") return Promise.resolve({ authenticated: true, bridge_redirect_url: null, mfa: null });
    return Promise.resolve(null);
  });
  const view = render(<LoginPage />);
  submitPassword();
  fireEvent.click(await screen.findByRole("button", { name: "Später einrichten" }));
  await waitFor(() => expect(api).toHaveBeenCalledWith("/api/auth/mfa/setup/skip", { method: "POST", body: JSON.stringify({ ticket: "ticket-1" }) }));
  view.unmount();

  canSkip = false;
  render(<LoginPage />);
  submitPassword();
  expect(await screen.findByRole("heading", { name: "Konto absichern" })).toBeInTheDocument();
  expect(screen.queryByRole("button", { name: "Später einrichten" })).not.toBeInTheDocument();
});

it("confirms an unusual sign-in with the email code and can resend it", async () => {
  api.mockImplementation((url: string) => {
    if (url === "/api/auth/login") {
      return Promise.resolve({ authenticated: false, mfa: { ...PENDING_TOTP, status: "email_verification_required", available_methods: [], default_factor_type: null } });
    }
    if (url === "/api/auth/challenge/email/resend") return Promise.resolve({ status: "sent" });
    if (url === "/api/auth/challenge/email/verify") {
      return Promise.reject(new ApiError("x", "auth", 400, { code: "email_code_invalid", message: "x" }));
    }
    return Promise.resolve(null);
  });
  render(<LoginPage />);
  submitPassword();
  expect(await screen.findByRole("heading", { name: "Bestätige, dass du es bist" })).toBeInTheDocument();
  fireEvent.click(screen.getByRole("button", { name: "Neuen Code senden" }));
  expect(await screen.findByRole("status")).toHaveTextContent("Ein neuer Code ist unterwegs.");
  const code = screen.getByLabelText("Code aus der E-Mail");
  fireEvent.change(code, { target: { value: "111111" } });
  fireEvent.click(screen.getByRole("button", { name: "Bestätigen" }));
  await waitFor(() => expect(screen.getByRole("alert")).toHaveTextContent("Der Code ist nicht gültig."));
  expect(code).toHaveAttribute("aria-invalid", "true");
});

it("shows no form during full maintenance", () => {
  api.mockResolvedValue(null);
  maintenanceState.status = {
    active: true, partial: false, kind: "maintenance", block_scope: "all", reason_code: "manual", messages: {}, affected_features: [], started_at: null,
    estimate_state: null, estimated_end_at: null, remaining_low_seconds: null, remaining_high_seconds: null, upcoming: [], updated_at: "2026-12-02T10:00:00Z",
  };
  render(<LoginPage />);
  expect(screen.getByRole("heading", { name: "Anmelden" })).toBeInTheDocument();
  expect(screen.queryByLabelText("E-Mail")).not.toBeInTheDocument();
  expect(screen.queryByRole("button", { name: "Anmelden" })).not.toBeInTheDocument();
});
