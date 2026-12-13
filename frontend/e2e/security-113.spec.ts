import { expect, test, type Page, type Route, type TestInfo } from "@playwright/test";
import { confirmStepUpDialog, confirmTenantStepUp } from "./step-up";
import { addVirtualAuthenticator } from "./webauthn";

// Sicherheit Teil 1 (hocX 1.13, Bedrohungsmodell TM-01..03):
// 1. Faktor im Vorgang: eine frisch bestätigte Sitzung genügt nicht, um einen Faktor hinzuzufügen -
//    der Dialog «Identität bestätigen» kommt trotzdem und bestätigt genau diese Anfrage (Tastatur).
// 2. Passkey-Pflicht: Einstellung unter Logins & Rollen › Sicherheit (echt gegen den Stack: ohne
//    eigenen Passkey abgelehnt), Login mit Passkey-Pflicht (beantwortete /api/auth-Aufrufe, der
//    Stack hat keinen Software-Passkey für Mandantenkonten).
// 3. «Das war ich nicht»: Seite aus der Mail an die bisherige Adresse (beantwortet: der E2E-Stack
//    hat keinen Mailversand). Die Logik prüfen die Backend-Tests test_action_confirm.py,
//    test_passkey_policy.py und test_email_change_hold.py.
// Screenshots Light/Dark bei 1440 und 390 px im Testergebnis.

const ADMIN_EMAIL = process.env.E2E_USER_EMAIL ?? "admin@hocx.local";
const json = (route: Route, status: number, body: unknown) => route.fulfill({ status, contentType: "application/json", body: JSON.stringify(body) });

async function shoot(page: Page, testInfo: TestInfo, name: string) {
  for (const width of [1440, 390]) {
    await page.setViewportSize({ width, height: width === 390 ? 844 : 900 });
    for (const theme of ["light", "dark"] as const) {
      await page.evaluate((value) => document.documentElement.setAttribute("data-theme", value), theme);
      await page.screenshot({ path: testInfo.outputPath(`${name}-${width}-${theme}.png`), fullPage: true });
    }
  }
  await page.setViewportSize({ width: 1440, height: 900 });
  await page.evaluate(() => document.documentElement.setAttribute("data-theme", "light"));
}

test("Faktor hinzufügen verlangt die Bestätigung genau dieser Aktion, auch bei frischer Sitzung", async ({ page }, testInfo) => {
  test.setTimeout(120_000);
  // Sitzung frisch bestätigt: bis 1.12 hätte das genügt
  await confirmTenantStepUp(page.request, ADMIN_EMAIL);
  await page.goto("/profile/security");
  const setUp = page.getByRole("button", { name: "TOTP einrichten" });
  await expect(setUp).toBeEnabled({ timeout: 30_000 });
  await setUp.focus();
  await expect(setUp).toBeFocused();
  const started = page.waitForResponse((response) => response.url().endsWith("/api/users/me/mfa/totp/start"));
  await page.keyboard.press("Enter");
  expect((await started).status()).toBe(403);
  const stepUp = page.getByRole("dialog", { name: "Identität bestätigen" });
  await expect(stepUp.getByText(/genau diese Aktion/)).toBeVisible();
  await shoot(page, testInfo, "faktor-im-vorgang");
  const retried = page.waitForResponse((response) =>
    response.url().endsWith("/api/users/me/mfa/totp/start") && Boolean(response.request().headers()["x-hocx-confirm"]));
  await confirmStepUpDialog(page, ADMIN_EMAIL);
  expect((await retried).ok()).toBeTruthy();
  await expect(page.getByRole("dialog", { name: "Authenticator-App einrichten" })).toBeVisible();
  await page.keyboard.press("Escape");
});

test("Passkey-Pflicht: für Admins fest, Einstellung für weitere Rollen", async ({ page }, testInfo) => {
  test.setTimeout(90_000);
  // Seit 1.15 meldet sich das E2E-Admin-Konto mit (Software-)Passkey an (tenant-passkey.ts). Den
  // Schalter «alle Logins» hier nicht einschalten: er gälte für alle Demo-Konten der anderen Specs.
  await confirmTenantStepUp(page.request, ADMIN_EMAIL);
  await page.goto("/users/security");
  await expect(page.getByRole("heading", { name: "Passkey-Pflicht" })).toBeVisible({ timeout: 30_000 });
  await expect(page.getByText("Passkey bei Administrationsrechten")).toBeVisible();
  await expect(page.getByText(/meldet sich immer mit Passkey an/)).toBeVisible();
  // 1.16: Umfang als Auswahl «Nur Admins / Bestimmte Rollen / Alle Logins» (Radio-Gruppe, Pfeiltasten).
  // «Bestimmte Rollen» ohne gespeicherte Rolle zeigt nur die Auswahl, gespeichert wird nichts.
  const scope = page.getByRole("radiogroup", { name: "Passkey verlangen für" });
  await expect(scope.getByRole("radio", { name: "Nur Admins" })).toHaveAttribute("aria-checked", "true");
  await scope.getByRole("radio", { name: "Nur Admins" }).focus();
  await page.keyboard.press("ArrowRight");
  await expect(scope.getByRole("radio", { name: "Bestimmte Rollen" })).toHaveAttribute("aria-checked", "true");
  await expect(page.getByText("Passkey für diese Rollen verlangen")).toBeVisible();
  await expect(page.getByRole("region", { name: "Stand der Anmeldung" })).toBeVisible();
  await shoot(page, testInfo, "passkey-einstellung");
});

test.describe("ohne Anmeldung", () => {
  test.use({ storageState: { cookies: [], origins: [] } });

  test("Login mit Passkey-Pflicht: Einrichtung nur mit Passkey", async ({ page }, testInfo) => {
    await page.route("**/api/auth/session", (route) => json(route, 200, { authenticated: false }));
    await page.route("**/api/auth/password-reset/available", (route) => json(route, 200, { enabled: true }));
    await page.route("**/api/auth/login", (route) => json(route, 200, { authenticated: false, mfa: {
      status: "setup_required", ticket: "e2e-ticket", required: true, user_display_name: "Anna Meier", user_email: "anna.meier@beispiel.ch",
      tenant_name: "Musterverein Seeland", available_methods: [], default_factor_type: null, default_factor_label: null,
      can_add_totp: false, can_add_passkey: true, passkey_required: true,
    } }));
    await page.goto("/login?reason=passkey_required");
    await expect(page.getByText(/Für dein Konto gilt die Passkey-Pflicht/)).toBeVisible();
    await page.getByLabel("E-Mail").fill("anna.meier@beispiel.ch");
    await page.getByLabel("Passwort").fill("Sommerlager-2026");
    await page.keyboard.press("Enter");
    await expect(page.getByText(/Für dein Konto ist ein Passkey Pflicht/)).toBeVisible();
    await expect(page.getByRole("radio", { name: /Authenticator/ })).toHaveCount(0);
    await shoot(page, testInfo, "login-passkey-pflicht");
  });

  test("Passkey-Pflicht 1.15: Einrichtung mit virtuellem Authenticator, Einrichtungslink, danach zweiter Passkey", async ({ page }, testInfo) => {
    // Echte WebAuthn-Zeremonie im Browser (virtueller CDP-Authenticator); die Antworten des Backends
    // sind beantwortet (der Stack hat kein frisches Admin-Konto ohne Faktor). Geprüft: Link aus der
    // Mail (#passkey-reset) wandert nur in den Request-Body, nach der Einrichtung ins Profil.
    const removeAuthenticator = await addVirtualAuthenticator(page);
    let setupBody = "";
    let credentialType = "";
    await page.route("**/api/auth/session", (route) => json(route, 200, { authenticated: false }));
    await page.route("**/api/auth/password-reset/available", (route) => json(route, 200, { enabled: true }));
    await page.route("**/api/auth/login", (route) => json(route, 200, { authenticated: false, mfa: {
      status: "setup_required", ticket: "e2e-ticket", required: true, user_display_name: "Anna Meier", user_email: "anna.meier@beispiel.ch",
      tenant_name: "Musterverein Seeland", available_methods: [], default_factor_type: null, default_factor_label: null,
      can_add_totp: false, can_add_passkey: true, passkey_required: true,
    } }));
    await page.route("**/api/auth/mfa/passkeys/setup/start", (route) => {
      setupBody = route.request().postData() ?? "";
      const rpId = new URL(page.url()).hostname;
      return json(route, 200, { flow_token: "e2e-flow", public_key: {
        challenge: "ZTJlLWNoYWxsZW5nZS0xMjM0NTY3ODkwMTIzNDU2", rp: { name: "hocX", id: rpId },
        user: { id: "MQ", name: "anna.meier@beispiel.ch", displayName: "Anna Meier" },
        pubKeyCredParams: [{ type: "public-key", alg: -7 }], timeout: 60000, attestation: "none",
        authenticatorSelection: { residentKey: "preferred", userVerification: "required" }, excludeCredentials: [],
      } });
    });
    await page.route("**/api/auth/mfa/passkeys/setup/complete", (route) => {
      credentialType = (JSON.parse(route.request().postData() ?? "{}") as { credential?: { type?: string } }).credential?.type ?? "";
      return json(route, 200, { authenticated: true });
    });
    await page.route("**/profile/security", (route) => route.fulfill({ status: 200, contentType: "text/html", body: "<h1>Profil</h1>" }));
    // WebAuthn verlangt eine Domain als RP-ID (keine IP): wie admin-passkey.spec.ts über localhost
    const localhostBase = (process.env.PLAYWRIGHT_BASE_URL ?? "http://127.0.0.1:13000").replace("127.0.0.1", "localhost");
    await page.goto(`${localhostBase}/login#passkey-reset=e2e-reset-token`);
    await expect(page.getByText(/richtest du deinen neuen Passkey ein/)).toBeVisible();
    await expect(page).toHaveURL(/\/login$/); // Token sofort aus der Adresszeile
    await page.getByLabel("E-Mail").fill("anna.meier@beispiel.ch");
    await page.getByLabel("Passwort").fill("Sommerlager-2026");
    await page.keyboard.press("Enter");
    await expect(page.getByText(/Für dein Konto ist ein Passkey Pflicht/)).toBeVisible();
    await shoot(page, testInfo, "login-passkey-einrichtung");
    await page.getByRole("button", { name: "Weiter" }).click();
    await page.waitForURL(/\/profile\/security/);
    expect(JSON.parse(setupBody)).toEqual({ ticket: "e2e-ticket", reset_token: "e2e-reset-token" });
    expect(credentialType).toBe("public-key");
    await removeAuthenticator();
  });

  test("«Das war ich nicht» bricht die Adressänderung ab (Tastatur)", async ({ page }, testInfo) => {
    let body = "";
    await page.route("**/api/auth/email-change/veto", (route) => {
      body = route.request().postData() ?? "";
      return json(route, 200, { result: "cancelled" });
    });
    await page.goto("/auth/email-change-veto#token=e2e-veto");
    await expect(page.getByRole("heading", { name: "Änderung der Login-E-Mail abbrechen" })).toBeVisible();
    await expect(page).toHaveURL(/\/auth\/email-change-veto$/); // Token sofort aus der Adresszeile
    await shoot(page, testInfo, "veto-bereit");
    const button = page.getByRole("button", { name: /Das war ich nicht/ });
    for (let i = 0; i < 10 && !(await button.evaluate((element) => element === document.activeElement)); i += 1) {
      await page.keyboard.press("Tab");
    }
    await expect(button).toBeFocused();
    await page.keyboard.press("Enter");
    await expect(page.getByRole("heading", { name: "Änderung abgebrochen" })).toBeVisible();
    expect(JSON.parse(body)).toEqual({ token: "e2e-veto" });
    await shoot(page, testInfo, "veto-abgebrochen");
  });

  test("«Das war ich nicht» entfernt einen neuen Faktor (Tastatur)", async ({ page }, testInfo) => {
    let body = "";
    await page.route("**/api/auth/factor-veto", (route) => {
      body = route.request().postData() ?? "";
      return json(route, 200, { result: "removed" });
    });
    await page.goto("/auth/factor-veto#token=e2e-factor");
    await expect(page.getByRole("heading", { name: "Zweiten Faktor entfernen" })).toBeVisible();
    await expect(page).toHaveURL(/\/auth\/factor-veto$/);
    const button = page.getByRole("button", { name: /Das war ich nicht/ });
    for (let i = 0; i < 10 && !(await button.evaluate((element) => element === document.activeElement)); i += 1) {
      await page.keyboard.press("Tab");
    }
    await expect(button).toBeFocused();
    await shoot(page, testInfo, "faktor-veto-bereit");
    await page.keyboard.press("Enter");
    await expect(page.getByRole("heading", { name: "Faktor entfernt" })).toBeVisible();
    expect(JSON.parse(body)).toEqual({ token: "e2e-factor" });
    await shoot(page, testInfo, "faktor-veto-entfernt");
  });
});
