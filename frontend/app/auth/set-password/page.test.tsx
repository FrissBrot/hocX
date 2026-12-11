import { StrictMode } from "react";
import { fireEvent, render, screen, waitFor } from "@testing-library/react";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

const api = vi.hoisted(() => vi.fn());
const replace = vi.hoisted(() => vi.fn());
vi.mock("@/lib/api/client", async (importOriginal) => {
  const actual = await importOriginal<typeof import("@/lib/api/client")>();
  return { ...actual, browserApiFetch: (url: string, init?: { method?: string; body?: string }) => api(url, init) };
});
// Anmelden lädt das Ziel vollständig neu (Router-Cache, Nachtlauf 2026-12-03)
vi.mock("@/lib/session-caches", async (importOriginal) => ({
  ...(await importOriginal<typeof import("@/lib/session-caches")>()),
  reloadForSession: (path: string) => replace(path),
}));
vi.mock("next/navigation", () => ({ useRouter: () => ({ replace, push: vi.fn() }) }));

import { ConfirmProvider } from "@/contexts/confirm-context";
import { ApiError } from "@/lib/api/client";
import SetPasswordPage from "./page";

// Stark nach lib/password-strength.ts: vier Zeichenarten, kein Name/Wort
const PASSWORD = "Tanne-Kiesel-Wolke-7";

function pending(required: boolean) {
  return {
    status: "setup_required",
    ticket: "ticket-1",
    required,
    user_display_name: "Neu Person",
    user_email: "neu@example.com",
    tenant_name: "Pfadi Test",
    available_methods: [],
    default_factor_type: null,
    default_factor_label: null,
    can_add_totp: true,
    can_add_passkey: true,
    can_skip: !required,
  };
}

let mfaRequired = false;

beforeEach(() => {
  vi.clearAllMocks();
  mfaRequired = false;
  window.history.replaceState(null, "", "/auth/set-password#token=abc123&kind=invite");
  api.mockImplementation((url: string) => {
    if (url.endsWith("/preview")) return Promise.resolve({ purpose: "invite", display_name: "Neu Person", email: "neu@example.com", tenant_name: "Pfadi Test" });
    if (url.endsWith("/account-link/complete")) return Promise.resolve({ purpose: "invite", mfa: pending(mfaRequired), mfa_required: mfaRequired });
    if (url.endsWith("/mfa/setup/skip")) return Promise.resolve({ authenticated: true, bridge_redirect_url: null, mfa: null });
    if (url.endsWith("/mfa/totp/setup/start")) {
      return Promise.resolve({ flow_token: "flow-1", secret: "JBSWY3DPEHPK3PXP", manual_entry_key: "JBSWY3DPEHPK3PXP", provisioning_uri: "otpauth://totp/hocX:neu@example.com?secret=JBSWY3DPEHPK3PXP&issuer=hocX", issuer: "hocX", account_name: "neu@example.com" });
    }
    if (url.endsWith("/mfa/totp/setup/complete")) return Promise.resolve({ authenticated: true, bridge_redirect_url: null, mfa: null });
    return Promise.reject(new Error(`unerwartet: ${url}`));
  });
});

function renderPage() {
  return render(<ConfirmProvider><SetPasswordPage /></ConfirmProvider>);
}

async function setPassword(value = PASSWORD) {
  fireEvent.change(await screen.findByLabelText("Neues Passwort", { selector: "input" }), { target: { value } });
}

it("reads the token from the fragment, removes it from the address bar and sends it only in the body", async () => {
  renderPage();
  expect(await screen.findByRole("heading", { name: "Konto einrichten" })).toBeInTheDocument();
  expect(window.location.hash).toBe("");
  expect(api).toHaveBeenCalledWith("/api/auth/account-link/preview", { method: "POST", body: JSON.stringify({ token: "abc123" }) });
  expect(screen.getByText("Passwort")).toBeInTheDocument();
  expect(screen.getByText("Zweiter Faktor")).toBeInTheDocument();
});

it("shows the live strength and enables saving only for a strong password (one field with «Anzeigen»)", async () => {
  renderPage();
  const password = await screen.findByLabelText("Neues Passwort", { selector: "input" });
  expect(password).toHaveFocus();
  expect(screen.queryByLabelText("Passwort wiederholen")).not.toBeInTheDocument();
  const submit = screen.getByRole("button", { name: "Passwort festlegen" });
  fireEvent.change(password, { target: { value: "kurz" } });
  expect(screen.getByText("Zu kurz")).toBeInTheDocument();
  // Name der Person drückt die Bewertung auf «Schwach»
  fireEvent.change(password, { target: { value: "NeuPerson-2026!" } });
  expect(screen.getByText("Schwach")).toBeInTheDocument();
  expect(screen.getByText(/leicht zu erraten/)).toBeInTheDocument();
  expect(submit).toBeDisabled();
  fireEvent.change(password, { target: { value: PASSWORD } });
  fireEvent.click(screen.getByRole("button", { name: "Anzeigen" }));
  expect(password).toHaveAttribute("type", "text");
  expect(screen.getByText("Sehr stark")).toBeInTheDocument();
  expect(submit).toBeEnabled();
  fireEvent.click(submit);
  expect(await screen.findByRole("heading", { name: "Zweiten Faktor einrichten" })).toBeInTheDocument();
  expect(api).toHaveBeenCalledWith("/api/auth/account-link/complete", { method: "POST", body: JSON.stringify({ token: "abc123", password: PASSWORD }) });
});

it("offers «Später einrichten» without obligation and logs in after confirming", async () => {
  renderPage();
  await setPassword();
  fireEvent.click(screen.getByRole("button", { name: "Passwort festlegen" }));
  fireEvent.click(await screen.findByRole("button", { name: "Später einrichten" }));
  fireEvent.click(await screen.findByRole("button", { name: "Überspringen" }));
  expect(await screen.findByRole("heading", { name: "Alles bereit" })).toBeInTheDocument();
  expect(api).toHaveBeenCalledWith("/api/auth/mfa/setup/skip", { method: "POST", body: JSON.stringify({ ticket: "ticket-1" }) });
  expect(screen.getByText("Nicht eingerichtet")).toBeInTheDocument();
  fireEvent.click(screen.getByRole("button", { name: "Zu hocX" }));
  await waitFor(() => expect(replace).toHaveBeenCalledWith("/"));
});

it("opens the setup wizard after the invitation while the welcome is pending (Einrichtung 1.11)", async () => {
  const base = api.getMockImplementation()!;
  api.mockImplementation((url: string, init?: unknown) =>
    url === "/api/setup/summary" ? Promise.resolve({ mode: "card", welcome_pending: true }) : base(url, init)
  );
  renderPage();
  await setPassword();
  fireEvent.click(screen.getByRole("button", { name: "Passwort festlegen" }));
  fireEvent.click(await screen.findByRole("button", { name: "Später einrichten" }));
  fireEvent.click(await screen.findByRole("button", { name: "Überspringen" }));
  fireEvent.click(await screen.findByRole("button", { name: "Zu hocX" }));
  await waitFor(() => expect(replace).toHaveBeenCalledWith("/setup"));
});

it("hides «Später einrichten» when MFA is mandatory and sets up the authenticator app", async () => {
  mfaRequired = true;
  renderPage();
  await setPassword();
  fireEvent.click(screen.getByRole("button", { name: "Passwort festlegen" }));
  expect(await screen.findByText("Pflicht in Pfadi Test.")).toBeInTheDocument();
  expect(screen.queryByRole("button", { name: "Später einrichten" })).not.toBeInTheDocument();
  fireEvent.click(screen.getByRole("radio", { name: /Authenticator-App/ }));
  fireEvent.click(screen.getByRole("button", { name: "Weiter" }));
  expect(await screen.findByRole("heading", { name: "Authenticator-App einrichten" })).toBeInTheDocument();
  expect(screen.getByRole("link", { name: "In Authenticator-App öffnen" })).toHaveAttribute("href", expect.stringMatching(/^otpauth:\/\/totp\//));
  const submit = screen.getByRole("button", { name: "Aktivieren und anmelden" });
  expect(submit).toBeDisabled();
  fireEvent.change(screen.getByLabelText("Code-Ziffer 1"), { target: { value: "123456" } });
  await waitFor(() => expect(submit).toBeEnabled());
  fireEvent.click(submit);
  expect(await screen.findByRole("heading", { name: "Alles bereit" })).toBeInTheDocument();
  expect(api).toHaveBeenCalledWith("/api/auth/mfa/totp/setup/complete", { method: "POST", body: JSON.stringify({ flow_token: "flow-1", code: "123456", label: null }) });
  expect(screen.getByText("Authenticator-App")).toBeInTheDocument();
});

it("shows an invalid invitation without a token", async () => {
  window.history.replaceState(null, "", "/auth/set-password#kind=invite");
  renderPage();
  expect(await screen.findByRole("heading", { name: "Einladung ungültig" })).toBeInTheDocument();
  expect(api).not.toHaveBeenCalled();
});

it("keeps the token under React StrictMode (effects run twice in development)", async () => {
  render(<StrictMode><ConfirmProvider><SetPasswordPage /></ConfirmProvider></StrictMode>);
  expect(await screen.findByRole("heading", { name: "Konto einrichten" })).toBeInTheDocument();
  expect(await screen.findAllByLabelText("Neues Passwort", { selector: "input" })).toHaveLength(1);
  expect(screen.queryByRole("heading", { name: "Einladung ungültig" })).not.toBeInTheDocument();
  expect(window.location.hash).toBe("");
});

it("shows «Kurz gesperrt» instead of «link invalid» when the preview answers 429", async () => {
  api.mockRejectedValue(new ApiError("Too many requests", "backend", 429, { code: "rate_limited", message: "Too many requests" }));
  renderPage();
  expect(await screen.findByRole("heading", { name: "Kurz gesperrt" })).toBeInTheDocument();
  expect(screen.getByRole("alert")).toHaveTextContent("Zu viele Versuche.");
});

it("ends a password reset at the login without a second step", async () => {
  window.history.replaceState(null, "", "/auth/set-password#token=abc123");
  api.mockImplementation((url: string) =>
    Promise.resolve(url.endsWith("/preview")
      ? { purpose: "password_reset", display_name: "Neu Person", email: "neu@example.com", tenant_name: "Pfadi Test" }
      : { purpose: "password_reset", mfa: null, mfa_required: null }));
  renderPage();
  // Reset (Design «hocX Anmeldung»): ein Feld mit «Anzeigen» statt Wiederholen
  const password = await screen.findByLabelText("Neues Passwort", { selector: "input" });
  expect(screen.queryByLabelText("Passwort wiederholen")).not.toBeInTheDocument();
  expect(screen.getByText("Für Neu Person (neu@example.com)")).toBeInTheDocument();
  expect(password).toHaveAttribute("autocomplete", "new-password");
  const submit = screen.getByRole("button", { name: "Passwort speichern" });
  fireEvent.change(password, { target: { value: "kurz" } });
  expect(submit).toBeDisabled();
  fireEvent.change(password, { target: { value: PASSWORD } });
  fireEvent.click(screen.getByRole("button", { name: "Anzeigen" }));
  expect(password).toHaveAttribute("type", "text");
  fireEvent.click(submit);
  expect(await screen.findByText(/Dein Passwort ist geändert/)).toBeInTheDocument();
  expect(api).toHaveBeenCalledWith("/api/auth/account-link/complete", { method: "POST", body: JSON.stringify({ token: "abc123", password: PASSWORD }) });
  expect(screen.queryByText("Zweiter Faktor")).not.toBeInTheDocument();
  await waitFor(() => expect(screen.getByRole("heading", { name: "Neues Passwort" })).toHaveFocus());
});

it("shows an expired reset link with a way to request a new one", async () => {
  window.history.replaceState(null, "", "/auth/set-password#token=abc123");
  api.mockRejectedValue(new ApiError("invalid", "backend", 404, { code: "link_invalid", message: "invalid" }));
  renderPage();
  expect(await screen.findByRole("heading", { name: "Link ungültig" })).toBeInTheDocument();
  expect(screen.getByRole("link", { name: "Neuen Link anfordern" })).toHaveAttribute("href", "/auth/forgot-password");
});

it("Einladung an eine schon vergebene Adresse: klare Meldung vor der Passwort-Eingabe (1.10)", async () => {
  api.mockImplementation((url: string) =>
    url.endsWith("/preview")
      ? Promise.resolve({ purpose: "invite", display_name: "Neu Person", email: "neu@example.com", tenant_name: "Pfadi Test", email_available: false })
      : Promise.reject(new Error(url)));
  renderPage();
  expect(await screen.findByRole("heading", { name: "Diese Adresse ist schon vergeben" })).toBeInTheDocument();
  expect(screen.queryByLabelText("Neues Passwort")).toBeNull();
  expect(screen.getByRole("alert")).toHaveTextContent("Pfadi Test");
});

describe("Passwort-Manager (1.15)", () => {
  const store = vi.fn().mockResolvedValue(undefined);
  class FakePasswordCredential {
    constructor(public data: { id: string; password: string; name?: string }) {}
  }

  afterEach(() => {
    delete (window as unknown as { PasswordCredential?: unknown }).PasswordCredential;
    Object.defineProperty(navigator, "credentials", { value: undefined, configurable: true });
  });

  it("gibt dem Formular benannte Felder: Benutzername lesbar, neues Passwort", async () => {
    renderPage();
    const password = await screen.findByLabelText("Neues Passwort", { selector: "input" });
    expect(password).toHaveAttribute("name", "new-password");
    expect(password).toHaveAttribute("id", "set-password-new");
    const username = document.getElementById("set-password-username") as HTMLInputElement;
    expect(username).toHaveAttribute("name", "username");
    expect(username).toHaveAttribute("autocomplete", "username");
    expect(username.value).toBe("neu@example.com");
    expect(username.form).toBe(password.form);
  });

  it("wechselt nach dem Speichern die Adresse und bleibt bei «Zurück» im Schritt", async () => {
    renderPage();
    await setPassword();
    fireEvent.click(screen.getByRole("button", { name: "Passwort festlegen" }));
    expect(await screen.findByRole("heading", { name: "Zweiten Faktor einrichten" })).toBeInTheDocument();
    expect(window.location.pathname).toBe("/auth/set-password/faktor");
    window.history.replaceState(null, "", "/auth/set-password");
    window.dispatchEvent(new PopStateEvent("popstate"));
    expect(window.location.pathname).toBe("/auth/set-password/faktor");
    expect(screen.getByRole("heading", { name: "Zweiten Faktor einrichten" })).toBeInTheDocument();
  });

  it("übergibt das Passwort nach Erfolg an den Browser-Passwort-Speicher (Chromium)", async () => {
    (window as unknown as { PasswordCredential: unknown }).PasswordCredential = FakePasswordCredential;
    Object.defineProperty(navigator, "credentials", { value: { store }, configurable: true });
    renderPage();
    await setPassword();
    fireEvent.click(screen.getByRole("button", { name: "Passwort festlegen" }));
    await screen.findByRole("heading", { name: "Zweiten Faktor einrichten" });
    expect(store).toHaveBeenCalledTimes(1);
    expect(store.mock.calls[0][0]).toMatchObject({ data: { id: "neu@example.com", password: PASSWORD, name: "Neu Person" } });
  });

  it("ignoriert Fehler des Passwort-Speichers still", async () => {
    (window as unknown as { PasswordCredential: unknown }).PasswordCredential = FakePasswordCredential;
    Object.defineProperty(navigator, "credentials", { value: { store: vi.fn().mockRejectedValue(new Error("nein")) }, configurable: true });
    renderPage();
    await setPassword();
    fireEvent.click(screen.getByRole("button", { name: "Passwort festlegen" }));
    expect(await screen.findByRole("heading", { name: "Zweiten Faktor einrichten" })).toBeInTheDocument();
  });
});
