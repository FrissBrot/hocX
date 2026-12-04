import { expect, test, type Page, type Route, type TestInfo } from "@playwright/test";
import { confirmStepUpDialog, confirmTenantStepUp } from "./step-up";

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

test("Passkey-Pflicht: Einstellung, ohne eigenen Passkey abgelehnt", async ({ page }, testInfo) => {
  test.setTimeout(90_000);
  await confirmTenantStepUp(page.request, ADMIN_EMAIL);
  await page.goto("/users/security");
  await expect(page.getByRole("heading", { name: "Passkey-Pflicht" })).toBeVisible({ timeout: 30_000 });
  await expect(page.getByText("Passkey für diese Rollen verlangen")).toBeVisible();
  await shoot(page, testInfo, "passkey-einstellung");
  const toggle = page.getByRole("switch", { name: /Passkey für alle Logins verlangen/ });
  await toggle.focus();
  await page.keyboard.press("Space");
  const confirm = page.getByRole("alertdialog", { name: "Passkey verlangen?" });
  await expect(confirm).toBeVisible();
  const saved = page.waitForResponse((response) => response.url().endsWith("/api/users/passkey-policy"));
  await confirm.getByRole("button", { name: "Passkey verlangen" }).press("Enter");
  // Das E2E-Admin-Konto hat nur TOTP: die Pflicht darf den Einschaltenden nicht aussperren
  expect((await saved).status()).toBe(409);
  await expect(page.getByText(/Richte zuerst für dein eigenes Konto einen Passkey ein/)).toBeVisible();
  await expect(toggle).not.toBeChecked();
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
    await expect(page.getByText(/verlangt die Anmeldung mit Passkey/)).toBeVisible();
    await page.getByLabel("E-Mail").fill("anna.meier@beispiel.ch");
    await page.getByLabel("Passwort").fill("Sommerlager-2026");
    await page.keyboard.press("Enter");
    await expect(page.getByText(/Deine Organisation verlangt einen Passkey/)).toBeVisible();
    await expect(page.getByRole("radio", { name: /Authenticator/ })).toHaveCount(0);
    await shoot(page, testInfo, "login-passkey-pflicht");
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
