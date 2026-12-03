import { test, expect, type Page } from "@playwright/test";
import { authFiles } from "./auth";

// Design c4b6e59fe9a5 «Einstellungen Symbole»: jeder Menüpunkt der Einstellungs-Unternavigation hat
// ein eigenes, dekoratives Symbol (aria-hidden), der Linkname bleibt der zugängliche Name.
// Dazu Aufnahmen Light/Dark 1440/390 für den Abgleich mit dem Design.
test.use({ storageState: authFiles.admin });

const PREFIX = process.env.DESIGN_SHOT_PREFIX ?? "settings-icons";

async function shots(page: Page, name: string) {
  for (const width of [1440, 390]) {
    await page.setViewportSize({ width, height: width > 600 ? 1000 : 844 });
    await page.waitForTimeout(600);
    for (const theme of ["light", "dark"] as const) {
      await page.evaluate((value) => document.documentElement.setAttribute("data-theme", value), theme);
      // Farbübergänge (--dur-*) abwarten, sonst zeigt das Dunkel-Bild halb helle Flächen
      await page.waitForTimeout(500);
      await page.screenshot({ path: `test-results/${PREFIX}-${name}-${theme}-${width}.png` });
    }
    await page.evaluate(() => document.documentElement.setAttribute("data-theme", "light"));
  }
}

test("Einstellungs-Navigation: eigenes Symbol je Menüpunkt, per Tastatur erreichbar", async ({ page }) => {
  await page.setViewportSize({ width: 1440, height: 1000 });
  await page.goto("/tenant-settings");
  const subnav = page.locator("nav.settings-subnav");
  await expect(subnav).toBeVisible();
  const links = subnav.locator("a.settings-subnav-link");
  const count = await links.count();
  expect(count).toBeGreaterThan(10);
  // Jeder Link hat genau ein dekoratives Symbol; keine zwei Links teilen dasselbe Symbol.
  const markups = new Map<string, string[]>();
  for (let i = 0; i < count; i += 1) {
    const link = links.nth(i);
    const icon = link.locator("svg.settings-subnav-icon");
    await expect(icon).toHaveCount(1);
    await expect(icon).toHaveAttribute("aria-hidden", "true");
    const markup = await icon.innerHTML();
    const label = (await link.innerText()).trim();
    markups.set(markup, [...(markups.get(markup) ?? []), label]);
  }
  expect([...markups.values()].filter((labels) => labels.length > 1)).toEqual([]);
  await expect(subnav.getByRole("link", { name: "Profil", exact: true })).toHaveAttribute("aria-current", "page");
  // Tastatur: Fokus auf «Abo & Nutzung», Enter öffnet die Seite
  const abo = subnav.getByRole("link", { name: "Abo & Nutzung" });
  await abo.focus();
  await page.keyboard.press("Enter");
  await expect(page).toHaveURL(/\/tenant-settings\/abo/);
  await expect(subnav.locator('.settings-subnav-link-active[href="/tenant-settings/abo"] svg')).toBeVisible();
});

test("Einstellungen Symbole: Aufnahmen", async ({ page }) => {
  test.setTimeout(180_000);
  for (const [name, url] of [["settings", "/settings"], ["tenant-settings", "/tenant-settings"], ["claude", "/tenant-settings/claude"]] as const) {
    await page.goto(url);
    await expect(page.locator("h1").first()).toBeVisible();
    await shots(page, name);
  }
});
