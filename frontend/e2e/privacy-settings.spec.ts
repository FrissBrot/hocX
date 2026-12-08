import { expect, test, type Page } from "@playwright/test";
import fs from "node:fs/promises";

import { loadNamespace } from "../i18n/load-messages";
import { authFiles } from "./auth";

// Einstellungen › «Datenschutz» nach dem Design 2026-11-30: vier Bereiche als Übersichtskarten, die
// zugleich Reiter sind (Pfeiltasten, ?tab= in der Adresse), alte Seite /tenant-settings/retention
// leitet in den Bereich «Aufbewahrung», Frist per Tastatur schalten und speichern, Hinweis-Vorschau
// und Rückfrage vor dem Gesamtexport (nur geöffnet, kein Export bestellt). Screenshots hell/dunkel
// bei 1440 und 390 px.
test.use({ storageState: authFiles.admin });

const DIR = "privacy-design";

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
  const locale = (await page.context().cookies()).find((cookie) => cookie.name === "hocx_locale")?.value ?? "de";
  return loadNamespace(`messages/${locale}`, "tenantSettings") as any; // eslint-disable-line @typescript-eslint/no-explicit-any
}

for (const width of [1440, 390]) {
  test(`Datenschutz: Bereiche, Aufbewahrung, Hinweis-Vorschau, Export-Rückfrage (${width} px)`, async ({ page }) => {
    test.setTimeout(180_000);
    await page.setViewportSize({ width, height: width > 640 ? 900 : 844 });

    await page.goto("/tenant-settings/privacy?tab=contract");
    const m = await messages(page);
    const p = m.privacy;
    const overview = page.getByRole("tablist", { name: p.overview.label });
    await expect(overview).toBeVisible({ timeout: 30_000 });
    const tab = (id: string) => overview.locator(`[role="tab"][data-tab="${id}"]`);
    await expect(overview.getByRole("tab")).toHaveCount(4);
    await expect(tab("contract")).toHaveAttribute("aria-selected", "true");
    await shoot(page, "01-vertrag", width);

    // Hinweis-Vorschau: Link eintragen (nicht speichern), Vorschau zeigt ihn, Escape schliesst
    await page.getByLabel(p.noticeUrl).fill("https://verein.example.ch/datenschutz");
    await page.getByRole("button", { name: p.noticePreview }).click();
    const preview = page.getByRole("dialog", { name: p.noticePreviewTitle });
    await expect(preview.getByRole("link", { name: p.noticePreviewLink })).toHaveAttribute("href", "https://verein.example.ch/datenschutz");
    await shoot(page, "02-hinweis-vorschau", width);
    await page.keyboard.press("Escape");
    await expect(preview).toHaveCount(0);

    // Tastatur: ein Tab-Halt, Pfeil rechts wählt «Sichtbarkeit» und schreibt ?tab=
    await tab("contract").focus();
    await page.keyboard.press("ArrowRight");
    await expect(tab("visibility")).toHaveAttribute("aria-selected", "true");
    await expect(tab("visibility")).toBeFocused();
    await expect(page).toHaveURL(/\?tab=visibility$/);
    await expect(page.getByRole("heading", { name: p.statisticsWhoTitle })).toBeVisible();
    await shoot(page, "03-sichtbarkeit", width);

    // Alte Route der Aufbewahrung landet im Bereich
    await page.goto("/tenant-settings/retention");
    await expect(page).toHaveURL(/\/tenant-settings\/privacy\?tab=retention$/, { timeout: 30_000 });
    await expect(tab("retention")).toHaveAttribute("aria-selected", "true");
    // Smartphone: die App-Shell mountet nach dem Laden einmal um (Desktop → Mobil), erst danach schalten
    await page.waitForLoadState("networkidle").catch(() => undefined);
    const gallery = page.getByRole("switch", { name: m.retention.rules.unlinked_gallery_years.label });
    const save = page.getByRole("button", { name: m.retention.save, exact: true });
    const wasOn = await gallery.isChecked();
    // Per Tastatur schalten (Leertaste), speichern, Stand bleibt nach dem Neuladen
    await gallery.press("Space");
    await expect(gallery).toBeChecked({ checked: !wasOn });
    await save.click();
    await expect(page.getByText(m.retention.saved).first()).toBeVisible();
    await shoot(page, "04-aufbewahrung", width);
    await page.reload();
    // Smartphone: die App-Shell mountet nach dem Laden einmal um (Desktop → Mobil), erst danach tippen
    await page.waitForLoadState("networkidle").catch(() => undefined);
    await expect(gallery).toBeChecked({ checked: !wasOn });
    // Zurück auf den Ausgangszustand (andere Specs/Läufe)
    await gallery.press("Space");
    await expect(gallery).toBeChecked({ checked: wasOn });
    await save.click();
    await expect(page.getByText(m.retention.saved).first()).toBeVisible();

    // Gesamtexport: Rückfrage öffnen, aber nichts bestellen
    await tab("retention").focus();
    await page.keyboard.press("End");
    await expect(tab("export")).toHaveAttribute("aria-selected", "true");
    await page.getByLabel(new RegExp(p.export.password)).fill("ein-langes-e2e-passwort");
    await page.getByLabel(new RegExp(p.export.repeat)).fill("ein-langes-e2e-passwort");
    // 1.12.1: beide Passwortfelder auf einer Linie (Desktop) bzw. untereinander (Smartphone);
    // der Hinweis «Mindestens 12 Zeichen …» steht unter beiden Feldern und verschiebt keines
    const passwordBox = await page.getByLabel(new RegExp(p.export.password)).boundingBox();
    const repeatBox = await page.getByLabel(new RegExp(p.export.repeat)).boundingBox();
    expect(passwordBox && repeatBox).toBeTruthy();
    if (width > 640) {
      expect(Math.abs(passwordBox!.y - repeatBox!.y), "Passwortfelder auf derselben Höhe").toBeLessThanOrEqual(1);
      expect(Math.abs(passwordBox!.height - repeatBox!.height)).toBeLessThanOrEqual(1);
      expect(repeatBox!.x).toBeGreaterThan(passwordBox!.x + passwordBox!.width);
      const labelTops = await page.locator("#privacy-export .password-pair .field-label").evaluateAll((nodes) => nodes.map((node) => node.getBoundingClientRect().top));
      expect(Math.abs(labelTops[0] - labelTops[1]), "Labels oben bündig").toBeLessThanOrEqual(1);
    } else {
      expect(repeatBox!.y, "Passwortfelder untereinander").toBeGreaterThan(passwordBox!.y + passwordBox!.height);
      expect(Math.abs(passwordBox!.x - repeatBox!.x)).toBeLessThanOrEqual(1);
    }
    const passwordHelp = page.locator("#privacy-export .password-pair-help").first();
    await expect(passwordHelp).toBeVisible();
    expect((await passwordHelp.boundingBox())!.y).toBeGreaterThan(Math.max(passwordBox!.y + passwordBox!.height, repeatBox!.y + repeatBox!.height));
    const exportForm = page.locator("#privacy-export .password-pair").locator("xpath=ancestor::form[1]");
    for (const theme of ["light", "dark"] as const) {
      await page.evaluate((value) => document.documentElement.setAttribute("data-theme", value), theme);
      await page.waitForTimeout(150);
      await exportForm.screenshot({ path: `test-results/${DIR}/05b-export-passwoerter-${theme}-${width}.png` });
    }
    await page.evaluate(() => document.documentElement.setAttribute("data-theme", "light"));
    await shoot(page, "05-export", width);
    const start = page.getByRole("button", { name: p.export.start });
    if (await start.isEnabled()) {
      await start.click();
      const confirm = page.getByRole("dialog", { name: p.export.confirmTitle });
      await expect(confirm).toBeVisible();
      await shoot(page, "06-export-rueckfrage", width);
      await page.keyboard.press("Escape");
      await expect(confirm).toHaveCount(0);
    }
  });
}
