import { test, expect, type Locator, type Page } from "@playwright/test";
import { authFiles } from "./auth";
import { messages, origin } from "./setup-page";

// Übersicht mit Widgets (Dashboard-System 1.12): je Rolle Schwerpunkt und Widgets, Anpassen nur
// mit der Tastatur (Leitung), Schnellaktionen im «+» der unteren Navigation (390 px).
// Texte aus den Katalogen der Sprache des Kontos. Screenshots hell/dunkel, 1440/390 nach
// test-results/dashboard-shots.
const SHOTS = "test-results/dashboard-shots";

type Messages = Record<string, any>; // eslint-disable-line @typescript-eslint/no-explicit-any

function fill(template: string, values: Record<string, string>): string {
  return Object.entries(values).reduce((text, [key, value]) => text.replace(`{${key}}`, value), template);
}

async function texts(page: Page) {
  const [d, common, mobile] = await Promise.all([messages(page, "dashboard"), messages(page, "common"), messages(page, "mobile")]);
  const w = (id: string) => (d as Messages).widgets[id].title as string;
  return { d: d as Messages, common: common as Messages, mobile: mobile as Messages, w };
}

async function shot(page: Page, name: string, ready?: Locator) {
  // Keine seitliche Scrollleiste (390 px): Inhalt darf nicht breiter als das Fenster sein
  expect(await page.evaluate(() => document.documentElement.scrollWidth)).toBeLessThanOrEqual(page.viewportSize()?.width ?? 0);
  for (const theme of ["light", "dark"] as const) {
    await page.evaluate((value) => document.documentElement.setAttribute("data-theme", value), theme);
    if (ready) await expect(ready).toBeVisible();
    await page.waitForTimeout(150);
    await page.screenshot({ path: `${SHOTS}/${name}-${page.viewportSize()?.width}-${theme}.png`, fullPage: true });
  }
}

async function noPermissionKeys(page: Page) {
  // Keine Technik in der Oberfläche: nie ein Berechtigungsschlüssel im sichtbaren Text
  const text = await page.locator("#main-content").innerText();
  expect(text).not.toMatch(/\b(meetings|finances|fines|files|submissions|settings|access|security|todos|reports)\.[a-z_]+\b/);
}

async function openHome(page: Page, width: number) {
  await page.setViewportSize({ width, height: width < 900 ? 844 : 900 });
  await page.goto("/");
  await expect(page.locator(".dash-page")).toBeVisible({ timeout: 60_000 });
  await page.waitForLoadState("networkidle");
}

async function resetLayout(page: Page, focus?: string) {
  // Testdaten aufräumen: Standard des Schwerpunkts (Layout-Version aus GET /api/dashboard)
  const data = (await (await page.request.get("/api/dashboard")).json()) as { focus: string; foci: string[]; layout_version: number };
  const response = await page.request.put("/api/users/me/dashboard", {
    headers: { Origin: origin },
    data: { focus: focus ?? data.foci[0], widgets: null, reset: true, version: data.layout_version },
  });
  expect(response.status(), await response.text()).toBe(200);
}

const titles = (page: Page) => page.locator(".dash-grid .dash-widget-title");

test.describe("Übersicht · Mitglied", () => {
  test.use({ storageState: authFiles.reader });

  test("Schwerpunkt Mitglied ohne fremde Widgets", async ({ page }) => {
    test.setTimeout(120_000);
    await openHome(page, 1440);
    const { d, mobile, w } = await texts(page);
    await expect(page.getByRole("heading", { name: w("session") })).toBeVisible();
    await expect(page.getByRole("heading", { name: w("todos") })).toBeVisible();
    await expect(page.getByRole("heading", { name: w("org") })).toHaveCount(0);
    await expect(page.getByRole("heading", { name: w("access") })).toHaveCount(0);
    await expect(page.getByRole("tablist", { name: d.focusLabel })).toHaveCount(0);
    await noPermissionKeys(page);
    await shot(page, "mitglied");
    await openHome(page, 390);
    // Ohne Schnellaktionen kein «+» in der unteren Navigation
    await expect(page.getByRole("button", { name: mobile.tabs.quickActions })).toHaveCount(0);
    await shot(page, "mitglied");
  });
});

test.describe("Übersicht · Leitung", () => {
  test.use({ storageState: authFiles.writer });

  test("Anpassen nur mit der Tastatur und Schnellaktionen unten auf dem Smartphone", async ({ page }) => {
    test.setTimeout(180_000);
    await resetLayout(page);
    await openHome(page, 1440);
    const { d, common, mobile, w } = await texts(page);
    await expect(page.getByRole("heading", { name: w("session") })).toBeVisible();
    await expect(page.getByRole("heading", { name: w("drafts") })).toBeVisible();
    await expect(page.getByRole("button", { name: new RegExp(d.quickActions.new_protocol) }).first()).toBeVisible();
    await noPermissionKeys(page);
    await shot(page, "leitung");

    // Tastatur: «Anpassen» fokussieren und mit Enter öffnen
    await page.getByRole("button", { name: d.customize.button, exact: true }).focus();
    await page.keyboard.press("Enter");
    const done = page.getByRole("button", { name: d.customize.done, exact: true });
    await expect(done).toHaveAttribute("aria-pressed", "true");
    await expect(page.getByRole("heading", { name: d.customize.addTitle })).toBeVisible();
    await shot(page, "leitung-anpassen");

    // «Meine Pendenzen» per Enter nach vorne, «Termine & Fristen» per Leertaste ausblenden
    const steps = (await titles(page).allInnerTexts()).indexOf(w("todos"));
    expect(steps).toBeGreaterThan(0);
    await page.getByRole("button", { name: fill(common.keyboard.moveUp, { name: w("todos") }) }).focus();
    for (let step = 0; step < steps; step += 1) {
      await page.keyboard.press("Enter");
      // Der Fokus bleibt auf dem Knopf der verschobenen Zeile (ReorderButtons)
      await expect(page.locator(":focus")).toHaveAttribute("aria-label", new RegExp(w("todos")));
    }
    await page.getByRole("button", { name: fill(d.customize.hide, { title: w("agenda") }) }).focus();
    await page.keyboard.press("Space");
    await expect(page.getByRole("button", { name: fill(d.customize.add, { title: w("agenda") }) })).toBeVisible();

    // Speichern mit Enter auf «Fertig»
    await done.focus();
    await page.keyboard.press("Enter");
    await expect(page.getByRole("button", { name: d.customize.button, exact: true })).toBeVisible();
    await expect(titles(page).first()).toHaveText(w("todos"));
    await expect(page.getByRole("heading", { name: w("agenda") })).toHaveCount(0);

    // Bleibt nach dem Neuladen (persönliches Layout)
    await page.reload();
    await expect(titles(page).first()).toHaveText(w("todos"));

    // Smartphone: eine Spalte, Schnellaktionen im «+» der bestehenden unteren Navigation
    await openHome(page, 390);
    const quick = page.getByRole("button", { name: mobile.tabs.quickActions });
    await expect(quick).toBeVisible();
    await expect(page.locator(".mobile-tabbar")).toHaveCount(1);
    await quick.focus();
    await page.keyboard.press("Enter");
    await expect(page.getByRole("menuitem", { name: d.quickActions.new_protocol })).toBeVisible();
    await page.keyboard.press("Escape");
    await shot(page, "leitung");

    // Anpassen auf dem Smartphone: Liste im Sheet, Standard wiederherstellen
    await page.getByRole("button", { name: d.customize.button, exact: true }).click();
    const sheet = page.getByRole("dialog", { name: d.customize.mobileTitle });
    await expect(sheet).toBeVisible();
    await shot(page, "leitung-anpassen", sheet);
    await sheet.getByRole("button", { name: d.customize.reset }).click();
    await page.getByRole("button", { name: d.customize.reset }).last().click();
    await expect(sheet).toHaveCount(0);
    await expect(page.getByRole("heading", { name: w("agenda") })).toBeVisible();
    await resetLayout(page);
  });
});

test.describe("Übersicht · Admin", () => {
  test.use({ storageState: authFiles.admin });

  test("Schwerpunkt Verwaltung mit Organisation und Umschalter", async ({ page }) => {
    test.setTimeout(120_000);
    await resetLayout(page, "admin");
    await openHome(page, 1440);
    const { d, mobile, w } = await texts(page);
    await expect(page.getByRole("heading", { name: w("org") })).toBeVisible();
    await expect(page.getByRole("heading", { name: w("access") })).toBeVisible();
    const focus = page.getByRole("tablist", { name: d.focusLabel });
    await expect(focus).toBeVisible();
    const admin = focus.getByRole("tab", { name: d.focus.admin });
    await expect(admin).toHaveAttribute("aria-selected", "true");
    await noPermissionKeys(page);
    await shot(page, "admin");

    // Schwerpunkt per Tastatur wechseln (Pfeil rechts) und zurück
    await admin.focus();
    await page.keyboard.press("ArrowRight");
    await expect(focus.getByRole("tab").nth(1)).toHaveAttribute("aria-selected", "true", { timeout: 15_000 });
    await page.waitForLoadState("networkidle");
    await shot(page, "admin-schwerpunkt-2");
    await focus.getByRole("tab", { name: d.focus.admin }).click();
    await expect(focus.getByRole("tab", { name: d.focus.admin })).toHaveAttribute("aria-selected", "true", { timeout: 15_000 });

    await openHome(page, 390);
    await expect(page.getByRole("button", { name: mobile.tabs.quickActions })).toBeVisible();
    await shot(page, "admin");
    await resetLayout(page, "admin");
  });
});
