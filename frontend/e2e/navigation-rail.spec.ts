import { expect, test } from "@playwright/test";

// Einklappbare Symbolschiene (1.14): Zustand pro Browser, unter 1280 px automatisch, Gruppen als Menü.

test.describe("Navigation: Symbolschiene", () => {
  test("breit: Knopf klappt ein, Zustand bleibt nach Neuladen, Gruppe öffnet als Menü", async ({ page }) => {
    await page.setViewportSize({ width: 1440, height: 900 });
    await page.goto("/todos");
    const toggle = page.locator(".mobile-nav-toggle");
    await expect(toggle).toHaveAttribute("aria-expanded", "true");
    await expect(page.locator("html")).toHaveAttribute("data-nav-rail", "0");

    await toggle.click();
    await expect(toggle).toHaveAttribute("aria-expanded", "false");
    await expect(page.locator("html")).toHaveAttribute("data-nav-rail", "1");
    expect((await page.locator(".sidebar").boundingBox())?.width).toBeLessThanOrEqual(64);
    await page.screenshot({ path: "test-results/nav-rail-1440.png" });

    // Gruppe per Symbol: Menü mit den Einträgen
    const group = page.locator(".nav-group-label").first();
    await group.focus();
    await page.keyboard.press("Enter");
    await expect(group).toHaveAttribute("aria-expanded", "true");
    await expect(page.getByRole("menu").getByRole("menuitem").first()).toBeFocused();
    await page.keyboard.press("Escape");
    await expect(page.getByRole("menu")).toHaveCount(0);

    // Nach Neuladen: eingeklappt, schon beim ersten Paint (Attribut aus dem Inline-Skript)
    await page.reload();
    await expect(page.locator("html")).toHaveAttribute("data-nav-rail", "1");
    await page.locator(".mobile-nav-toggle").click();
    await expect(page.locator(".mobile-nav-toggle")).toHaveAttribute("aria-expanded", "true");
    await page.evaluate(() => window.localStorage.removeItem("hocx-nav-collapsed"));
  });

  for (const width of [1280, 1024]) {
    test(`${width} px: Schiene, ausklappen als Überlagerung (Escape und Klick daneben schliessen)`, async ({ page }) => {
      await page.setViewportSize({ width, height: 800 });
      await page.goto("/todos");
      const sidebar = page.locator(".sidebar");
      const toggle = page.locator(".mobile-nav-toggle");
      const narrow = width < 1280;
      await expect(page.locator("html")).toHaveAttribute("data-nav-rail", narrow ? "1" : "0");
      if (!narrow) return;
      const mainBefore = await page.locator(".shell-main").boundingBox();
      await toggle.click();
      await expect(sidebar).toHaveClass(/sidebar-open/);
      await expect(toggle).toHaveAttribute("aria-expanded", "true");
      // Inhalt springt nicht
      expect((await page.locator(".shell-main").boundingBox())?.x).toBe(mainBefore?.x);
      await page.screenshot({ path: `test-results/nav-rail-${width}-open.png` });
      await page.keyboard.press("Escape");
      await expect(sidebar).not.toHaveClass(/sidebar-open/);
      await toggle.click();
      await page.locator(".sidebar-overlay").click({ position: { x: width - 40, y: 400 } });
      await expect(sidebar).not.toHaveClass(/sidebar-open/);
    });
  }
});
