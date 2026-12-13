import { expect, test } from "@playwright/test";

// Zugriff › Sicherheit (Design 1.16 «eine Seite, zwei Karten»): Stand-Kacheln, Stufen der Anmeldung,
// Karte «Protokolle». Nur lesend (keine Einstellung ändern: sie gälte für alle Demo-Konten der
// anderen Specs). Bilder: SECURITY_SHOTS_DIR, sonst test-results/access-security.
const SHOTS = process.env.SECURITY_SHOTS_DIR ?? "test-results/access-security";

for (const width of [1440, 390]) {
  test(`Sicherheit ${width}px: Stand, Stufen, Protokolle, Tastatur`, async ({ page }) => {
    test.setTimeout(90_000);
    await page.setViewportSize({ width, height: 1000 });
    await page.goto("/users/security");
    await expect(page.getByRole("heading", { name: "Sicherheit", level: 1 })).toBeVisible({ timeout: 30_000 });
    const tiles = page.getByRole("region", { name: "Stand der Anmeldung" });
    await expect(tiles.getByText("Zweiter Faktor")).toBeVisible();
    await expect(page.getByRole("heading", { name: "Anmeldung" })).toBeVisible();
    await expect(page.getByRole("heading", { name: "Protokolle" })).toBeVisible();
    await expect(page.getByRole("switch", { name: "Vier-Augen-Prinzip" })).toBeVisible();
    await expect(page.getByText("Abweichungen", { exact: true })).toBeVisible();

    // Tastatur: Abweichungen per Enter auf- und zuklappen
    const summary = page.locator("summary.access-security-deviations-summary");
    const details = page.locator("details.access-security-deviations");
    const wasOpen = await details.evaluate((element) => (element as HTMLDetailsElement).open);
    await summary.focus();
    await page.keyboard.press("Enter");
    await expect.poll(() => details.evaluate((element) => (element as HTMLDetailsElement).open)).toBe(!wasOpen);
    if (!wasOpen) {
      await page.keyboard.press("Enter");
      await expect.poll(() => details.evaluate((element) => (element as HTMLDetailsElement).open)).toBe(false);
    }

    for (const theme of ["light", "dark"] as const) {
      await page.evaluate((value) => document.documentElement.setAttribute("data-theme", value), theme);
      await page.waitForTimeout(150);
      await page.screenshot({ path: `${SHOTS}/sicherheit-${width}-${theme}.png`, fullPage: true });
    }
    expect(await page.evaluate(() => document.documentElement.scrollWidth)).toBeLessThanOrEqual(width);
  });
}
