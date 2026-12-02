import { expect, test, type Page } from "@playwright/test";
import fs from "node:fs/promises";

import { authFiles } from "./auth";

// «Mein Profil» auf dem Smartphone (1.11, Design «hocX Profil Mobile»): Einstieg mit allen Bereichen,
// Bereiche als Bildschirme mit «‹ Profil», Verbindungen mit Gerät und dem Assistenten «Termine und
// Pendenzen auf dem Gerät» bis «Verbindung erkannt» (Abruf per CalDAV nachgestellt) und «Fertig».
// Tastaturschritte: Bereich per Enter öffnen, Assistent per Tastatur starten und durchgehen.
// Screenshots hell/dunkel bei 390 px (Seitenbreite auch bei 360 geprüft), 1440 px zur Kontrolle.
test.use({ storageState: authFiles.admin });

const DIR = "profile-mobile";
const baseURL = process.env.PLAYWRIGHT_BASE_URL ?? "http://127.0.0.1:13000";
const origin = new URL(baseURL).origin;
const suffix = Date.now().toString(36);
const PROPFIND = '<?xml version="1.0"?><d:propfind xmlns:d="DAV:"><d:prop><d:displayname/></d:prop></d:propfind>';

async function shoot(page: Page, name: string, width: number, fullPage = true) {
  for (const theme of ["light", "dark"] as const) {
    await page.evaluate((value) => document.documentElement.setAttribute("data-theme", value), theme);
    await page.waitForTimeout(150);
    await page.screenshot({ path: `test-results/${DIR}/${name}-${theme}-${width}.png`, fullPage });
  }
  await page.evaluate(() => document.documentElement.setAttribute("data-theme", "light"));
  expect.soft(await page.evaluate(() => document.documentElement.scrollWidth), `${name}: Seitenbreite bei ${width} px`).toBeLessThanOrEqual(width);
}

async function messages(page: Page) {
  const locale = (await page.context().cookies()).find((cookie) => cookie.name === "hocx_locale")?.value ?? "de";
  const read = async (namespace: string) => JSON.parse(await fs.readFile(`messages/${locale}/${namespace}.json`, "utf8"));
  return { nav: await read("nav"), settings: await read("settings"), connections: await read("connections") };
}

test("Smartphone: Einstieg und alle Bereiche (390 px, Tastatur)", async ({ page }) => {
  test.setTimeout(180_000);
  await page.setViewportSize({ width: 390, height: 844 });
  await page.goto("/profile");
  const m = await messages(page);
  const nav = page.getByRole("navigation", { name: m.settings.profilePage.nav.label });
  await expect(nav.getByRole("link")).toHaveCount(5, { timeout: 30_000 });
  await expect(page.getByRole("heading", { level: 1 })).toBeVisible();
  await expect(page.getByRole("button", { name: m.nav.logout })).toBeVisible();
  await page.waitForLoadState("networkidle");
  await shoot(page, "01-einstieg", 390);

  // Per Tastatur in die Benachrichtigungen, zurück über «‹ Profil»
  await nav.getByRole("link", { name: new RegExp(m.nav.profileSections.notifications) }).focus();
  await page.keyboard.press("Enter");
  await expect(page).toHaveURL(/\/profile\/notifications$/);
  await expect(page.getByRole("switch").first()).toBeVisible();
  await shoot(page, "03-benachrichtigungen", 390);
  await page.getByRole("link", { name: m.settings.profilePage.mobile.back }).click();
  await expect(page).toHaveURL(/\/profile$/);

  await nav.getByRole("link", { name: new RegExp(m.settings.profilePage.mobile.accountTitle) }).click();
  await expect(page).toHaveURL(/\/profile\/account$/);
  await expect(page.getByRole("heading", { level: 1, name: m.settings.profilePage.mobile.accountTitle })).toBeVisible();
  const appearance = page.getByRole("radiogroup", { name: m.settings.profilePage.account.appearanceTitle });
  await expect(appearance).toBeVisible();
  await shoot(page, "02-angaben", 390);

  // Sicherheit: Listen statt Tabellen, «Dieses Gerät», Passwort im Dialog, Aktivität als eigene Ansicht
  const sec = JSON.parse(await fs.readFile(`messages/${(await page.context().cookies()).find((c) => c.name === "hocx_locale")?.value ?? "de"}/security.json`, "utf8"));
  await page.goto("/profile/security");
  await expect(page.getByRole("heading", { level: 1, name: m.nav.profileSections.security })).toBeVisible({ timeout: 30_000 });
  await expect(page.getByRole("region", { name: sec.sessions.title }).getByText(sec.sessions.current)).toBeVisible();
  await expect(page.getByRole("table")).toHaveCount(0);
  await page.waitForLoadState("networkidle");
  await shoot(page, "04-sicherheit", 390);
  await page.getByRole("button", { name: new RegExp(sec.passwordChange.title) }).focus();
  await page.keyboard.press("Enter");
  const passwordDialog = page.getByRole("dialog", { name: sec.passwordChange.title });
  await expect(passwordDialog).toBeVisible();
  await shoot(page, "04b-passwort", 390, false);
  await page.keyboard.press("Escape");
  await expect(passwordDialog).toHaveCount(0);
  await page.getByRole("button", { name: new RegExp(sec.activity.title) }).click();
  await expect(page).toHaveURL(/\/profile\/security\?view=activity$/);
  await expect(page.getByRole("heading", { level: 1, name: sec.activity.title })).toBeFocused();
  await expect(page.getByRole("table")).toHaveCount(0);
  await shoot(page, "04c-aktivitaet", 390);
  await page.getByRole("button", { name: sec.mobile.back }).click();
  await expect(page).toHaveURL(/\/profile\/security$/);

  await page.goto("/profile/data");
  await expect(page.getByRole("heading", { level: 1, name: m.nav.profileSections.data })).toBeVisible({ timeout: 30_000 });
  await shoot(page, "05-daten", 390);

  // Auch bei 360 px läuft nichts seitlich über
  await page.setViewportSize({ width: 360, height: 780 });
  for (const path of ["/profile", "/profile/account", "/profile/notifications", "/profile/security", "/profile/connections"]) {
    await page.goto(path);
    await page.waitForLoadState("networkidle");
    expect.soft(await page.evaluate(() => document.documentElement.scrollWidth), `${path} bei 360 px`).toBeLessThanOrEqual(360);
  }
});

test("Smartphone: Gerät einrichten bis «Verbindung erkannt», Gerät ansehen und widerrufen", async ({ page, playwright }) => {
  test.setTimeout(240_000);
  await page.setViewportSize({ width: 390, height: 844 });
  await page.goto("/profile/connections");
  const m = await messages(page);
  const tm = m.connections.mobile;
  const tw = m.connections.reminders.wizard;
  await expect(page.getByRole("heading", { level: 1, name: m.nav.profileSections.connections })).toBeVisible({ timeout: 30_000 });
  await page.waitForLoadState("networkidle");
  await shoot(page, "06-verbindungen", 390);

  // Assistent per Tastatur öffnen
  const setup = page.getByRole("region", { name: tm.setupTitle });
  await setup.getByRole("button", { name: new RegExp(m.connections.reminders.title) }).focus();
  await page.keyboard.press("Enter");
  const dialog = page.getByRole("dialog", { name: m.connections.reminders.entry });
  await expect(dialog).toBeVisible();
  await expect(dialog.getByRole("progressbar")).toHaveAttribute("aria-valuenow", "1");
  const iphone = dialog.getByRole("radio", { name: new RegExp(tw.device.iphone.title) });
  await iphone.focus();
  await page.keyboard.press("Space");
  await expect(iphone).toBeChecked();
  await dialog.getByRole("textbox", { name: new RegExp(tw.nameLabel) }).fill(`E2E Mobil ${suffix}`);
  await shoot(page, "07-assistent-geraet", 390, false);

  await page.keyboard.press("Enter");
  await expect(dialog.getByRole("heading", { name: tw.contentTitle })).toBeFocused();
  await expect(dialog.getByRole("checkbox", { name: new RegExp(`^${tw.content.events.title}`) })).toBeChecked();
  await shoot(page, "08-assistent-inhalt", 390, false);

  await dialog.getByRole("button", { name: tw.create }).click();
  await expect(dialog.getByRole("heading", { name: tw.optionsTitle })).toBeFocused();
  await expect(dialog.getByRole("radio", { name: new RegExp(`^${m.connections.reminders.options.scopeMine}`) })).toBeChecked();
  await shoot(page, "09-assistent-optionen", 390, false);

  const created = page.waitForResponse((response) => response.url().endsWith("/api/caldav-connections") && response.request().method() === "POST");
  await dialog.getByRole("button", { name: tw.setUp }).click();
  const credentials = (await (await created).json()) as { connection: { id: string; username: string; list_url: string }; password: string };
  await expect(dialog.getByText(new RegExp(tw.waiting.split(" …")[0]))).toBeVisible();
  await expect(dialog.getByRole("button", { name: tw.finishLater })).toBeVisible();
  await shoot(page, "10-assistent-einrichten", 390, false);

  // Das Gerät ruft zum ersten Mal ab (CalDAV mit dem Gerätepasswort, wie das iPhone)
  const dav = await playwright.request.newContext({ baseURL, storageState: { cookies: [], origins: [] } });
  const auth = "Basic " + Buffer.from(`${credentials.connection.username}:${credentials.password}`).toString("base64");
  const propfind = await dav.fetch(new URL(credentials.connection.list_url).pathname, { method: "PROPFIND", headers: { Depth: "0", Authorization: auth, "Content-Type": "application/xml" }, data: PROPFIND });
  expect(propfind.status()).toBe(207);
  await dav.dispose();
  await expect(dialog.getByRole("button", { name: tw.create })).toBeVisible({ timeout: 20_000 });
  await shoot(page, "11-assistent-erkannt", 390, false);
  await dialog.getByRole("button", { name: tw.create }).click();
  await expect(dialog.getByRole("heading", { name: tw.doneTitle })).toBeFocused();
  await shoot(page, "12-assistent-fertig", 390, false);
  await dialog.getByRole("button", { name: tw.finish }).click();
  await expect(dialog).toBeHidden();

  // Gerät in «Aktiv», eigene Ansicht mit Zustand und Aktionen
  const active = page.getByRole("region", { name: tm.activeTitle });
  await active.getByRole("link", { name: new RegExp(`E2E Mobil ${suffix}`) }).click();
  await expect(page.getByRole("heading", { level: 1, name: `E2E Mobil ${suffix}` })).toBeVisible();
  await expect(page.getByRole("status").filter({ hasText: m.connections.reminders.status.connected })).toBeVisible();
  await shoot(page, "13-geraet", 390);

  // Widerrufen: Rückfrage als Blatt von unten (nur in dieser Ansicht, nicht die gemeinsame Rückfrage)
  await page.getByRole("button", { name: new RegExp(`^${m.connections.reminders.actions.remove}`) }).click();
  const confirmDialog = page.getByRole("dialog", { name: m.connections.reminders.confirm.removeTitle.replace("{name}", `E2E Mobil ${suffix}`) });
  await expect(confirmDialog).toBeVisible();
  await expect(confirmDialog).toHaveClass(/modal-sheet/);
  await expect(page.getByRole("alertdialog")).toHaveCount(0);
  await shoot(page, "14-widerrufen", 390, false);
  await confirmDialog.getByRole("button", { name: m.connections.reminders.confirm.removeLabel }).click();
  await expect(page).toHaveURL(/\/profile\/connections$/);
  await expect(page.getByRole("link", { name: new RegExp(`E2E Mobil ${suffix}`) })).toHaveCount(0);

  // Aufräumen, falls ein Schritt oben abgebrochen ist
  await page.request.delete(`/api/caldav-connections/${credentials.connection.id}`, { headers: { Origin: origin } });
});

test("Smartphone: Kalender-Abo in zwei Schritten (390 px)", async ({ page }) => {
  test.setTimeout(120_000);
  await page.setViewportSize({ width: 390, height: 844 });
  await page.goto("/profile/connections");
  const m = await messages(page);
  const tm = m.connections.mobile;
  await expect(page.getByRole("heading", { level: 1, name: m.nav.profileSections.connections })).toBeVisible({ timeout: 30_000 });
  // Per Tastatur einsteigen
  await page.getByRole("region", { name: tm.setupTitle }).getByRole("button", { name: new RegExp(`^${tm.calendarTitle}`) }).focus();
  await page.keyboard.press("Enter");
  await expect(page).toHaveURL(/view=calendar-new$/);
  await expect(page.getByRole("progressbar")).toHaveAttribute("aria-valuenow", "1");
  await expect(page.getByRole("switch", { name: new RegExp(`^${m.connections.options.hideDetails}`) })).toBeChecked();
  await shoot(page, "15-abo-inhalt", 390);
  await page.getByRole("button", { name: m.connections.actions.enable }).click();
  await expect(page.getByRole("heading", { level: 1, name: tm.calStep2Title })).toBeFocused({ timeout: 15_000 });
  await expect(page.getByRole("progressbar")).toHaveAttribute("aria-valuenow", "2");
  const appGroup = page.getByRole("radiogroup", { name: tm.calApp });
  await appGroup.getByRole("radio", { name: m.connections.guides.calendar.outlook.label }).click();
  await expect(page.getByRole("link", { name: new RegExp(m.connections.actions.outlook) }).first()).toHaveAttribute("href", /outlook\.live\.com/);
  await appGroup.getByRole("radio", { name: m.connections.guides.calendar.google.label }).click();
  await expect(page.getByRole("link", { name: new RegExp(m.connections.actions.google) }).first()).toHaveAttribute("href", /calendar\.google\.com/);
  await shoot(page, "16-abo-hinzufuegen", 390);
  await page.getByRole("button", { name: tm.optionsDone }).click();
  await expect(page).toHaveURL(/\/profile\/connections$/);
  await expect(page.getByRole("region", { name: tm.activeTitle }).getByRole("link", { name: new RegExp(tm.feed.events) })).toBeVisible();
});

test("Computer: Profilseite unverändert, /profile/account zeigt die Angaben (1440 px)", async ({ page }) => {
  await page.setViewportSize({ width: 1440, height: 900 });
  await page.goto("/profile/account");
  const m = await messages(page);
  const sections = page.getByRole("navigation", { name: m.settings.profilePage.nav.label });
  await expect(sections.getByRole("link", { name: new RegExp(`^${m.nav.profileSections.profile}`) })).toHaveAttribute("aria-current", "page", { timeout: 30_000 });
  await expect(page.getByRole("radiogroup", { name: m.settings.profilePage.account.appearanceTitle })).toBeVisible();
  await page.goto("/profile/connections");
  await page.waitForLoadState("networkidle");
  await shoot(page, "20-verbindungen", 1440);
});
