import { expect, request as playwrightRequest, test, type Page } from "@playwright/test";

import { authFiles, platformAdminSpecPasskeyFile } from "./auth";
import { SoftPasskey, confirmedAdminPost } from "./soft-passkey";

// Einstellungen › Organisation (hocX 1.12, Design «hocX Organisationsprofil»):
// - Profil nur noch mit Stammdaten (ohne Währung, Spezialfelder und Kanton), «Ungespeicherte
//   Änderungen» per Tastatur,
// - Einstellungen › Finanzen (Währung, settings.manage + Feature finance),
// - Einstellungen › Termine (Spezialfelder, Schalter «Sichtbar» per Tastatur, Ctrl+K, Zahnrad im Kalender),
// - verifizierter Name nur lesend (Plattform-Admin verifiziert vorübergehend, danach entzogen),
//   Namensänderung per API mit 409 abgelehnt.
// Screenshots Light/Dark bei 1440 und 390 px unter test-results/org-settings-*.png.

test.use({ storageState: authFiles.admin });
test.describe.configure({ mode: "serial" });

const THEMES = ["light", "dark"] as const;
const WIDTHS = [1440, 390] as const;

async function shot(page: Page, name: string, theme: string, width: number) {
  await page.screenshot({ path: `test-results/org-settings-${name}-${theme}-${width}.png`, fullPage: true });
}

for (const theme of THEMES) {
  for (const width of WIDTHS) {
    test(`Profil, Finanzen und Termine (${theme}, ${width} px)`, async ({ browser }) => {
      test.setTimeout(120_000);
      const context = await browser.newContext({ colorScheme: theme, viewport: { width, height: width > 640 ? 900 : 844 }, storageState: authFiles.admin });
      const page = await context.newPage();
      try {
        // ── Profil: nur Stammdaten ──
        await page.goto("/tenant-settings");
        await expect(page.getByLabel("Name der Organisation")).toBeVisible({ timeout: 30_000 });
        await expect(page.getByText("Sprache der Organisation", { exact: true }).first()).toBeVisible();
        await expect(page.getByText("Kanton", { exact: true })).toHaveCount(0);
        await expect(page.getByRole("heading", { name: "Währung" })).toHaveCount(0);
        await expect(page.getByRole("heading", { name: "Spezialfelder der Termine" })).toHaveCount(0);
        await shot(page, "profil", theme, width);

        // ── Finanzen ──
        await page.goto("/tenant-settings/finance");
        await expect(page.getByRole("heading", { name: "Währung", level: 2 })).toBeVisible({ timeout: 30_000 });
        const currency = page.locator("#currencies input");
        await expect(currency).toBeVisible({ timeout: 30_000 });
        await expect(page.getByRole("button", { name: "Speichern", exact: true })).toBeDisabled();
        await shot(page, "finanzen", theme, width);

        // ── Termine ──
        await page.goto("/tenant-settings/events");
        await expect(page.getByRole("heading", { name: "Spezialfelder der Termine" })).toBeVisible({ timeout: 30_000 });
        await expect(page.getByRole("switch", { name: "Spezial 1 sichtbar" })).toBeVisible();
        await shot(page, "termine", theme, width);
      } finally {
        await context.close();
      }
    });
  }
}

test("Tastatur: Profil zeigt ungespeicherte Änderungen, Termine-Schalter mit Leertaste", async ({ page }) => {
  test.setTimeout(120_000);
  await page.setViewportSize({ width: 1440, height: 900 });
  await page.goto("/tenant-settings");
  const name = page.getByLabel("Name der Organisation");
  await expect(name).toBeVisible({ timeout: 30_000 });
  test.skip(await page.getByTestId("tenant-name-text").count() > 0, "Demo-Organisation ist verifiziert (anderer Lauf)");
  await name.focus();
  await page.keyboard.press("End");
  await page.keyboard.type(" X");
  await expect(page.getByText("Ungespeicherte Änderungen")).toBeVisible();
  await expect(page.getByRole("button", { name: "Speichern", exact: true })).toBeEnabled();
  // Nichts speichern: neu laden verwirft

  await page.goto("/tenant-settings/events");
  const toggle = page.getByRole("switch", { name: "Spezial 3 sichtbar" });
  await expect(toggle).toBeVisible({ timeout: 30_000 });
  const before = await toggle.isChecked();
  await toggle.focus();
  await page.keyboard.press("Space");
  await expect(toggle).toBeChecked({ checked: !before });
  await expect(page.getByText("Ungespeicherte Änderungen")).toBeVisible();
  // Tab vom Schalter erreicht die nächste Zeile (eigener Name)
  await page.keyboard.press("Tab");
  await expect(page.getByRole("textbox", { name: "Eigener Name für Spezial Text 1" })).toBeFocused();
});

test("Termin-Konfiguration am neuen Ort: Ctrl+K und Zahnrad im Kalender", async ({ page }) => {
  test.setTimeout(120_000);
  await page.setViewportSize({ width: 1440, height: 900 });
  await page.goto("/");
  await page.keyboard.press("Control+k");
  const dialog = page.getByRole("dialog", { name: "Suchen" });
  // fill statt keyboard.type: Umlaute über die Tastaturemulation gehen verloren
  await dialog.getByRole("combobox").fill("Felder für Termine");
  // Titel wortgleich mit der Überschrift der Seite, der frühere Name bleibt Suchbegriff
  await expect(dialog.getByRole("option", { name: /Spezialfelder der Termine/ }).first()).toBeVisible();
  await page.keyboard.press("Enter");
  await expect(page).toHaveURL(/\/tenant-settings\/events#event-fields$/, { timeout: 30_000 });

  await page.keyboard.press("Control+k");
  await dialog.getByRole("combobox").fill("Währung");
  await expect(dialog.getByRole("option", { name: /Währung/ }).first()).toBeVisible();
  await page.keyboard.press("Enter");
  await expect(page).toHaveURL(/\/tenant-settings\/finance#currencies$/, { timeout: 30_000 });

  // Kalender: Zahnrad in der Kopfzeile führt zu Einstellungen › Termine
  await page.goto("/events");
  const gear = page.locator('a[href="/tenant-settings/events"]').first();
  await expect(gear).toBeVisible({ timeout: 30_000 });
  await gear.focus();
  await page.keyboard.press("Enter");
  await expect(page).toHaveURL(/\/tenant-settings\/events$/, { timeout: 30_000 });
});

test("Ohne settings.manage keine Finanzen- und Termine-Einstellungen", async ({ browser }) => {
  const context = await browser.newContext({ storageState: authFiles.writer });
  const page = await context.newPage();
  try {
    for (const path of ["/tenant-settings/finance", "/tenant-settings/events"]) {
      await page.goto(path);
      await expect(page).not.toHaveURL(new RegExp(`${path}$`), { timeout: 30_000 });
    }
  } finally {
    await context.close();
  }
});

test("Verifizierter Name: nur lesend mit Hinweis, Änderung per API abgelehnt", async ({ page, request }) => {
  test.setTimeout(120_000);
  const baseURL = process.env.PLAYWRIGHT_BASE_URL ?? "http://127.0.0.1:13000";
  const origin = new URL(baseURL).origin;
  const sessionInfo: { current_tenant: { id: string } } = await (await request.get("/api/auth/session")).json();
  const tenants: { id: string; name: string; identity_verified?: boolean }[] = await (await request.get("/api/tenants")).json();
  const tenant = tenants.find((item) => item.id === sessionInfo.current_tenant.id)!;
  test.skip(tenant.identity_verified === true, "Demo-Organisation ist bereits verifiziert");
  const admin = await playwrightRequest.newContext({ baseURL, storageState: authFiles.platformAdmin, extraHTTPHeaders: { Origin: origin } });
  // Bestätigen/Entziehen nur mit Passkey (B-08, tenant-verification)
  const passkey = await SoftPasskey.load(platformAdminSpecPasskeyFile("org-settings"));
  expect(passkey, "Software-Passkey aus auth.setup.ts fehlt").toBeTruthy();
  const approved = await confirmedAdminPost(admin, passkey!, origin, "tenant-verification", `/api/admin/tenants/${tenant.id}/identity-verification/approve`, { expected_name: tenant.name });
  expect(approved.ok(), await approved.text()).toBeTruthy();
  try {
    for (const theme of THEMES) {
      for (const width of WIDTHS) {
        await page.emulateMedia({ colorScheme: theme });
        await page.setViewportSize({ width, height: width > 640 ? 900 : 844 });
        await page.goto("/tenant-settings");
        // 1.14: Name als Text mit Abzeichen (kein Eingabefeld), Hinweis als Beschreibung
        const name = page.getByTestId("tenant-name-text");
        await expect(name).toBeVisible({ timeout: 30_000 });
        await expect(name).toContainText(tenant.name);
        await expect(name).toHaveAccessibleDescription(/Verifizierter Name/);
        await expect(page.getByRole("textbox", { name: "Name der Organisation" })).toHaveCount(0);
        await expect(page.getByText("Von hocX verifiziert")).toBeVisible();
        await expect(page.getByText("Verifizierter Name – Änderung nur über den Support.")).toBeVisible();
        await expect(page.getByRole("link", { name: "Support kontaktieren" })).toHaveAttribute("href", /^mailto:/);
        await shot(page, "verifiziert", theme, width);
      }
    }
    // Tippen ändert nichts (kein Eingabefeld); der Support-Link bleibt per Tastatur erreichbar
    const name = page.getByTestId("tenant-name-text");
    await name.click();
    await page.keyboard.type("XYZ");
    await expect(name).not.toContainText("XYZ");
    const support = page.getByRole("link", { name: "Support kontaktieren" });
    await support.focus();
    await expect(support).toBeFocused();

    // Serverseitig: Namensänderung 409 mit Code, gleicher Name erlaubt
    const tenantPath = `/api/tenants/${tenant.id}`;
    const rejected = await request.patch(tenantPath, { multipart: { name: `${tenant.name} Neu` } });
    expect(rejected.status()).toBe(409);
    expect((await rejected.json()).detail.code).toBe("tenant_name_verified");
    const same = await request.patch(tenantPath, { multipart: { name: tenant.name } });
    expect(same.ok(), await same.text()).toBeTruthy();
  } finally {
    await confirmedAdminPost(admin, passkey!, origin, "tenant-verification", `/api/admin/tenants/${tenant.id}/identity-verification/revoke`, {});
    await admin.dispose();
  }
});
