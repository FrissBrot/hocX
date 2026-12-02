import { randomBytes } from "node:crypto";
import { expect, request as playwrightRequest, test, type Page, type Route } from "@playwright/test";
import { authFiles } from "./auth";
import { confirmTenantStepUp } from "./step-up";

// Anmeldung nach Design «hocX Anmeldung» (1.11, components/auth/signin.tsx).
//
// 1. Echter Ablauf gegen den Stack, nur mit der Tastatur: falsche Adresse → dieselbe Meldung wie ein
//    falsches Passwort (kein Konto-Orakel), danach Anmeldung mit einem frischen Konto per Enter.
// 2. Alle Schritte mit beantworteten /api/auth/…-Aufrufen (zweiter Faktor, Einrichtung, E-Mail-Code,
//    Reset, Wartung lassen sich im Stack nicht gezielt auslösen): Tastatur (Autofokus, Enter,
//    Code einfügen) und Screenshots Light/Dark bei 1440 und 390 px unter test-results/login-*.png.
//    Die Sicherheitslogik dahinter prüfen die Backend-Tests (test_auth*, test_mfa*).

const SECRET = "JBSWY3DPEHPK3PXP";
const json = (route: Route, status: number, body: unknown) => route.fulfill({ status, contentType: "application/json", body: JSON.stringify(body) });

test("Anmeldung nur mit der Tastatur, gleiche Meldung für unbekannte Adresse", async ({ browser }) => {
  const admin = await playwrightRequest.newContext({ baseURL: process.env.PLAYWRIGHT_BASE_URL, storageState: authFiles.admin });
  await confirmTenantStepUp(admin, process.env.E2E_USER_EMAIL ?? "admin@hocx.local");
  const roles: { id: string; system_key: string | null }[] = await (await admin.get("/api/roles")).json();
  const reader = roles.find((role) => role.system_key === "reader");
  expect(reader).toBeTruthy();
  const suffix = `${Date.now()}-${randomBytes(3).toString("hex")}`;
  const email = `login-${suffix}@example.invalid`;
  const password = `Anmeldung-${randomBytes(12).toString("base64url")}-7q`;
  const created = await admin.post("/api/users", {
    data: { first_name: "Login", last_name: "Test", display_name: `Login Test ${suffix}`, email, password, login_enabled: true, role_ids: [reader!.id] },
  });
  expect(created.status(), await created.text()).toBe(201);
  await admin.dispose();

  const context = await browser.newContext({ storageState: { cookies: [], origins: [] } });
  const page = await context.newPage();
  await page.goto("/login");
  const emailField = page.getByLabel("E-Mail");
  await expect(emailField).toBeFocused();

  // Unbekannte Adresse: dieselbe Meldung wie bei falschem Passwort
  await page.keyboard.type(`niemand-${suffix}@example.invalid`);
  await page.getByLabel("Passwort").focus();
  await page.keyboard.type("irgendwas-falsches-1");
  await page.keyboard.press("Enter");
  await expect(page.locator(".signin-alert[role=alert]")).toHaveText("E-Mail oder Passwort stimmt nicht. Prüfe deine Eingabe und versuche es noch einmal.");
  await expect(emailField).toHaveAttribute("aria-invalid", "true");

  // Tab-Reihenfolge: E-Mail → (Passwort vergessen?) → Passwort → Anzeigen → Anmelden
  await emailField.focus();
  await page.keyboard.press("ControlOrMeta+A");
  await page.keyboard.type(email);
  await page.keyboard.press("Tab");
  if (await page.getByRole("link", { name: "Passwort vergessen?" }).isVisible()) await page.keyboard.press("Tab");
  await expect(page.getByLabel("Passwort")).toBeFocused();
  await page.keyboard.press("ControlOrMeta+A");
  await page.keyboard.type(password);
  await page.keyboard.press("Tab");
  await expect(page.getByRole("button", { name: "Anzeigen" })).toBeFocused();
  await page.keyboard.press("Space");
  await expect(page.getByLabel("Passwort")).toHaveAttribute("type", "text");
  await page.keyboard.press("Tab");
  await expect(page.getByRole("button", { name: "Anmelden" })).toBeFocused();
  await page.keyboard.press("Enter");
  await expect(page).not.toHaveURL(/\/login/, { timeout: 15_000 });
  await context.close();
});

type Pending = Record<string, unknown>;
const BASE_PENDING: Pending = {
  ticket: "e2e-ticket", required: true, user_display_name: "Anna Meier", user_email: "anna.meier@beispiel.ch", tenant_name: "Musterverein Seeland",
  default_factor_label: null, can_add_totp: true, can_add_passkey: true,
};
const PENDING: Record<string, Pending> = {
  passkey: { ...BASE_PENDING, status: "verification_required", available_methods: [{ factor_type: "webauthn", label: "Laptop" }, { factor_type: "totp", label: "App" }], default_factor_type: "webauthn" },
  totp: { ...BASE_PENDING, status: "verification_required", available_methods: [{ factor_type: "totp", label: "App" }, { factor_type: "webauthn", label: "Laptop" }], default_factor_type: "totp" },
  email: { ...BASE_PENDING, status: "email_verification_required", available_methods: [], default_factor_type: null },
  setup: { ...BASE_PENDING, status: "setup_required", required_by_tenant: true, available_methods: [], default_factor_type: null, can_skip: true, grace_until: "2026-12-05T21:00:00Z" },
};

async function mockLogin(page: Page, pending: Pending | null, options: { tenant?: boolean } = {}) {
  await page.route("**/api/auth/session", (route) => json(route, 200, { authenticated: false }));
  await page.route("**/api/auth/password-reset/available", (route) => json(route, 200, { enabled: true }));
  if (options.tenant) {
    await page.route("**/api/auth/tenant-by-domain**", (route) => json(route, 200, { tenant_id: 1, tenant_name: "Musterverein Seeland", profile_image_url: null }));
  }
  await page.route("**/api/auth/login", (route) =>
    pending ? json(route, 200, { authenticated: false, mfa: pending }) : json(route, 401, { detail: { code: "invalid_credentials", message: "Invalid" } }));
  // Passkey: der Gerätedialog wird im Test sofort «abgebrochen» - die Seite fällt still auf den Knopf zurück
  await page.addInitScript(() => {
    navigator.credentials.get = () => Promise.reject(new DOMException("abgebrochen", "NotAllowedError"));
  });
  await page.route("**/api/auth/mfa/passkeys/assertion/start", (route) => json(route, 200, { flow_token: "e2e-flow", public_key: { challenge: "AAAA", allowCredentials: [] } }));
  await page.route("**/api/auth/mfa/totp/setup/start", (route) =>
    json(route, 200, { flow_token: "e2e-flow", secret: SECRET, manual_entry_key: "JBSW Y3DP EHPK 3PXP", issuer: "hocX", account_name: "anna.meier@beispiel.ch", provisioning_uri: `otpauth://totp/hocX:anna?secret=${SECRET}&issuer=hocX` }));
  await page.route("**/api/auth/mfa/totp/verify", (route) => json(route, 400, { detail: { code: "totp_invalid", message: "x" } }));
}

async function submitPassword(page: Page) {
  await page.getByLabel("E-Mail").fill("anna.meier@beispiel.ch");
  await page.getByLabel("Passwort").fill("Sommerlager-2026");
  await page.keyboard.press("Enter");
}

const VIEWPORTS = [
  { name: "1440", width: 1440, height: 1000 },
  { name: "390", width: 390, height: 844 },
] as const;
const THEMES = ["light", "dark"] as const;

for (const theme of THEMES) {
  for (const viewport of VIEWPORTS) {
    test(`Anmeldung: alle Schritte (${theme}, ${viewport.name})`, async ({ browser }) => {
      test.setTimeout(120_000);
      const context = await browser.newContext({ colorScheme: theme, viewport, storageState: { cookies: [], origins: [] } });
      const shot = (page: Page, name: string) => page.screenshot({ path: `test-results/login-${name}-${theme}-${viewport.name}.png`, fullPage: true });
      const mobile = viewport.width < 640;

      // Anmelden: ohne und mit Organisation, Fehler
      let page = await context.newPage();
      await mockLogin(page, null);
      await page.goto("/login");
      await expect(page.getByRole("heading", { name: "Anmelden" })).toBeVisible();
      await expect(page.getByLabel("E-Mail")).toBeFocused();
      await shot(page, "anmelden");
      await submitPassword(page);
      await expect(page.locator(".signin-alert[role=alert]")).toContainText("E-Mail oder Passwort stimmt nicht.");
      await shot(page, "anmelden-fehler");
      await page.close();

      page = await context.newPage();
      await mockLogin(page, null, { tenant: true });
      await page.goto("/login?from=verein.example.invalid");
      await expect(page.getByText("Musterverein Seeland")).toBeVisible();
      await shot(page, "anmelden-organisation");
      await page.close();

      // Passkey bevorzugt → Methode wählen → Code aus der App (Einfügen, Enter)
      page = await context.newPage();
      await mockLogin(page, PENDING.passkey);
      await page.goto("/login");
      await submitPassword(page);
      await expect(page.getByRole("heading", { name: "Mit Passkey bestätigen" })).toBeVisible();
      await expect(page.getByText("anna.meier@beispiel.ch")).toBeVisible();
      // Automatischer Start abgebrochen: kein Fehler, Fokus auf «Passkey verwenden»
      await expect(page.getByRole("button", { name: "Passkey verwenden" })).toBeFocused();
      await expect(page.locator(".signin-alert[role=alert]")).toHaveCount(0);
      await shot(page, "passkey");
      await page.getByRole("button", { name: "Andere Methode wählen" }).click();
      await expect(page.getByRole("heading", { name: "Wie möchtest du bestätigen?" })).toBeFocused();
      await shot(page, "methode");
      // Vom Titel aus: Tab → Passkey → Code aus der App
      await page.keyboard.press("Tab");
      await expect(page.getByRole("button", { name: /Passkey/ })).toBeFocused();
      await page.keyboard.press("Tab");
      await expect(page.getByRole("button", { name: /Code aus der App/ })).toBeFocused();
      await page.keyboard.press("Enter");
      const code = page.getByLabel("Code aus der Authenticator-App");
      await expect(code).toBeFocused();
      await expect(code).toHaveAttribute("autocomplete", "one-time-code");
      await shot(page, "code-app");
      await page.keyboard.insertText("482 913");
      await expect(code).toHaveValue("482913");
      await page.keyboard.press("Enter");
      await expect(page.locator(".signin-alert[role=alert]")).toContainText("Der Code ist nicht gültig.");
      await shot(page, "code-app-fehler");
      await page.close();

      // Code per E-Mail
      page = await context.newPage();
      await mockLogin(page, PENDING.email);
      await page.goto("/login");
      await submitPassword(page);
      await expect(page.getByRole("heading", { name: "Bestätige, dass du es bist" })).toBeVisible();
      await expect(page.getByLabel("Code aus der E-Mail")).toBeFocused();
      await page.keyboard.insertText("48");
      await shot(page, "code-email");
      await page.close();

      // Konto absichern (mit Aufschub) → App verbinden
      page = await context.newPage();
      await mockLogin(page, PENDING.setup);
      await page.goto("/login");
      await submitPassword(page);
      await expect(page.getByRole("heading", { name: "Konto absichern" })).toBeFocused();
      await expect(page.getByRole("button", { name: "Später einrichten" })).toBeVisible();
      await shot(page, "absichern");
      await page.getByRole("radio", { name: /Authenticator-App/ }).check();
      await page.getByRole("button", { name: "Weiter" }).click();
      await expect(page.getByRole("heading", { name: "Authenticator-App verbinden" })).toBeVisible();
      if (mobile) {
        await expect(page.getByRole("link", { name: "In Authenticator-App öffnen" })).toBeVisible();
        await expect(page.getByRole("img", { name: /QR/ })).toBeHidden();
      } else {
        await expect(page.getByRole("link", { name: "In Authenticator-App öffnen" })).toBeHidden();
      }
      await page.getByRole("button", { name: "Schlüssel anzeigen" }).filter({ visible: true }).click();
      await expect(page.getByText("JBSW Y3DP EHPK 3PXP")).toBeVisible();
      await shot(page, "app-verbinden");
      await page.close();

      // Passwort vergessen → Link gesendet
      page = await context.newPage();
      await page.route("**/api/auth/password-reset/available", (route) => json(route, 200, { enabled: true }));
      await page.route("**/api/auth/password-reset/request", (route) => json(route, 200, { status: "ok" }));
      await page.goto("/auth/forgot-password");
      await expect(page.getByLabel("E-Mail")).toBeFocused();
      await shot(page, "passwort-vergessen");
      await page.keyboard.type("anna.meier@beispiel.ch");
      await page.keyboard.press("Enter");
      await expect(page.getByRole("heading", { name: "Schau in dein Postfach" })).toBeFocused();
      await shot(page, "link-gesendet");
      await page.close();

      // Neues Passwort (Reset-Link)
      page = await context.newPage();
      await page.route("**/api/auth/account-link/preview", (route) =>
        json(route, 200, { purpose: "password_reset", display_name: "Anna Meier", email: "anna.meier@beispiel.ch", tenant_name: "Musterverein Seeland" }));
      await page.goto("/auth/set-password#token=e2e-token");
      const newPassword = page.locator("input").and(page.getByLabel("Neues Passwort"));
      await expect(newPassword).toBeFocused();
      await page.keyboard.type("Tanne-Kiesel-Wolke-7");
      await expect(page.getByRole("button", { name: "Passwort speichern" })).toBeEnabled();
      await shot(page, "neues-passwort");
      await page.close();

      // Wartung
      page = await context.newPage();
      await page.route("**/api/public/maintenance-status", (route) =>
        json(route, 200, {
          active: true, partial: false, kind: "maintenance", block_scope: "all", reason_code: "manual", messages: {}, affected_features: [], started_at: null,
          estimate_state: null, estimated_end_at: null, remaining_low_seconds: null, remaining_high_seconds: null, upcoming: [], updated_at: new Date().toISOString(),
        }));
      await page.route("**/api/auth/session", (route) => json(route, 200, { authenticated: false }));
      await page.goto("/login");
      await expect(page.getByRole("heading", { name: "Anmelden" })).toBeVisible();
      await expect(page.getByLabel("E-Mail")).toHaveCount(0);
      await shot(page, "wartung");
      await page.close();

      await context.close();
    });
  }
}
