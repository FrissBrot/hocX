import { expect, test, type Page } from "@playwright/test";
import fs from "node:fs/promises";

import { authFiles } from "./auth";
import { confirmTenantStepUp } from "./step-up";

// «Mein Profil» nach dem Design «hocX Benutzerprofil» (2026-11-29): vier Bereiche als eigene Routen,
// Darstellung per Pfeiltaste, Sprachdialog, TOTP-Dialog (nur geöffnet, nichts eingerichtet) und der
// Direktlink ?profile= aus den Mails. Screenshots hell/dunkel bei 1440 und 390 px, je Breite ein
// eigener Durchlauf (ein Grössenwechsel mountet die App-Shell Desktop/Mobil neu).
test.use({ storageState: authFiles.admin });

const DIR = "profile-design";

async function shoot(page: Page, name: string, width: number) {
  for (const theme of ["light", "dark"] as const) {
    await page.evaluate((value) => document.documentElement.setAttribute("data-theme", value), theme);
    await page.waitForTimeout(150);
    await page.screenshot({ path: `test-results/${DIR}/${name}-${theme}-${width}.png`, fullPage: true });
  }
  await page.evaluate(() => document.documentElement.setAttribute("data-theme", "light"));
  expect.soft(await page.evaluate(() => document.documentElement.scrollWidth), `${name}: Seitenbreite bei ${width} px`).toBeLessThanOrEqual(width);
}

async function messages(page: Page) {
  // Texte in der Sprache des Kontos (Cookie hocx_locale)
  const locale = (await page.context().cookies()).find((cookie) => cookie.name === "hocx_locale")?.value ?? "de";
  const read = async (namespace: string) => JSON.parse(await fs.readFile(`messages/${locale}/${namespace}.json`, "utf8"));
  return { nav: await read("nav"), settings: await read("settings"), security: await read("security") };
}

// 390 px: eigener Ablauf «Mein Profil» auf dem Smartphone (profile-mobile.spec.ts, 1.11)
for (const width of [1440]) {
  test(`Profilseite: Bereiche, Darstellung, Sprache, Sicherheit (${width} px)`, async ({ page }) => {
    test.setTimeout(180_000);
    await page.setViewportSize({ width, height: width > 640 ? 900 : 844 });

    // Direktlink aus einer Benachrichtigungs-Mail landet im Bereich Benachrichtigungen
    await page.goto("/?profile=notifications");
    await expect(page).toHaveURL(/\/profile\/notifications$/, { timeout: 30_000 });
    const m = await messages(page);
    const sections = page.getByRole("navigation", { name: m.settings.profilePage.nav.label });
    await expect(sections.getByRole("link", { name: new RegExp(m.nav.profileSections.notifications) })).toHaveAttribute("aria-current", "page");
    await expect(page.getByRole("switch").first()).toBeVisible();
    await shoot(page, "03-benachrichtigungen", width);

    // Per Tastatur in den Bereich Profil
    await sections.getByRole("link", { name: new RegExp(`^${m.nav.profileSections.profile}`) }).focus();
    await page.keyboard.press("Enter");
    await expect(page).toHaveURL(/\/profile$/);
    await expect(page.getByRole("heading", { level: 1 })).toBeVisible();
    await page.waitForLoadState("networkidle");
    await shoot(page, "01-profil", width);

    // Darstellung: Pfeiltaste wählt, Auswahl bleibt in der Gruppe
    const appearance = page.getByRole("radiogroup", { name: m.settings.profilePage.account.appearanceTitle });
    const checked = appearance.locator('[aria-checked="true"]');
    await checked.focus();
    const before = await checked.textContent();
    await page.keyboard.press("ArrowRight");
    await expect(appearance.locator('[aria-checked="true"]')).not.toHaveText(before ?? "");
    await expect(appearance.locator('[aria-checked="true"]')).toBeFocused();
    await page.keyboard.press("ArrowLeft");
    await expect(appearance.locator('[aria-checked="true"]')).toHaveText(before ?? "");

    // Sprachdialog: öffnen, Pfeil wählt, Escape schliesst ohne Speichern
    await page.getByRole("button", { name: m.settings.profilePage.account.languageChangeLabel }).click();
    const languageDialog = page.getByRole("dialog", { name: m.settings.profilePage.language.title });
    await expect(languageDialog).toBeVisible();
    await expect(languageDialog.getByRole("radio")).toHaveCount(4);
    await shoot(page, "02-sprache", width);
    await page.keyboard.press("Escape");
    await expect(languageDialog).toHaveCount(0);

    // Sicherheit: Status, Faktoren, Geräte; TOTP-Dialog nur ansehen
    await page.goto("/profile/security");
    await expect(page.getByRole("heading", { name: m.security.mfaProfile.factorsTitle })).toBeVisible({ timeout: 30_000 });
    await expect(page.getByRole("heading", { name: m.security.sessions.title })).toBeVisible();
    await expect(page.getByText(m.security.sessions.current).first()).toBeVisible();
    await shoot(page, "04-sicherheit", width);
    // Ist die Anmeldung der Testsitzung im vollen Lauf älter als das Step-up-Fenster, fragt der
    // Dialog zuerst «Identität bestätigen»: Sitzung vorab per TOTP bestätigen (step-up.ts).
    await confirmTenantStepUp(page.request, process.env.E2E_USER_EMAIL ?? "admin@hocx.local");
    await page.getByRole("button", { name: m.security.mfaProfile.setUpTotp }).click();
    const totp = page.getByRole("dialog", { name: m.security.mfaProfile.totpDialogTitle });
    await expect(totp.getByRole("button", { name: m.security.mfaProfile.next })).toBeEnabled({ timeout: 15_000 });
    await shoot(page, "05-totp", width);
    await page.keyboard.press("Escape");
    await expect(totp).toHaveCount(0);

    await page.goto("/profile/data");
    await expect(page.getByRole("heading", { name: m.settings.profilePage.data.contentsTitle })).toBeVisible({ timeout: 30_000 });
    await shoot(page, "06-daten", width);

    // Verbindungen (1.9.1): alte Adresse /connections leitet dauerhaft weiter, Anker bleibt erhalten
    await page.goto("/connections#connections-calendar");
    await expect(page).toHaveURL(/\/profile\/connections#connections-calendar$/, { timeout: 30_000 });
    await expect(sections.getByRole("link", { name: new RegExp(m.nav.profileSections.connections) })).toHaveAttribute("aria-current", "page");
    await expect(page.getByRole("heading", { level: 2, name: m.nav.profileSections.connections })).toBeVisible();
    await expect(page.locator("#connections-calendar")).toBeVisible();
    await page.waitForLoadState("networkidle");
    await shoot(page, "07-verbindungen", width);
  });
}
