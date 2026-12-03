import { test, expect } from "@playwright/test";
import { authFiles } from "./auth";
import { fill, noPermissionKeys, openHome, resetLayout, shot, texts, titles } from "./dashboard-page";

// Übersicht mit Widgets (Dashboard-System 1.12): je Rolle Schwerpunkt und Widgets, Anpassen nur
// mit der Tastatur (Leitung), Schnellaktionen im «+» der unteren Navigation (390 px).
// Texte aus den Katalogen der Sprache des Kontos. Screenshots hell/dunkel, 1440/390 nach
// test-results/dashboard-shots. Der Admin-Teil steht in setup-settings.spec.ts: er ändert
// Schwerpunkt und Layout desselben Admins wie die Einrichtungskarte (Dateien laufen parallel).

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
