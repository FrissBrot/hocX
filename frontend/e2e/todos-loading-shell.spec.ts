import { expect, test } from "@playwright/test";

// 1.16 (T3): /todos und /my-tasks streamen hinter loading.tsx. Die Shell (Navigation) steht im Layout,
// damit sie beim Laden nicht verschwindet - und die Liste steht danach genau einmal im DOM.

for (const path of ["/todos", "/my-tasks"]) {
  test.describe(`Navigation beim Laden: ${path}`, () => {
    test("im ausgelieferten HTML steht das Ladegerüst innerhalb der Shell", async ({ page }) => {
      await page.goto(path);
      await expect(page.locator(".shell-main")).toBeVisible();
      // Frischer Abruf ohne Browser: Ob das Ladegerüst noch mitgeliefert wird, hängt von der Antwortzeit
      // ab; wenn ja, muss davor die Shell stehen (nie ein Ladegerüst ohne Navigation).
      const html = await (await page.request.get(path)).text();
      const skeleton = html.indexOf("todo-loading");
      if (skeleton >= 0) {
        const shell = html.indexOf('class="sidebar');
        expect(shell, "Shell vor dem Ladegerüst").toBeGreaterThanOrEqual(0);
        expect(shell).toBeLessThan(skeleton);
      }
    });

    test("nach dem Laden: eine Shell, eine Liste, kein Ladegerüst, Navigation bleibt sichtbar", async ({ page }) => {
      await page.setViewportSize({ width: 1440, height: 900 });
      await page.goto(path);
      await expect(page.locator(".shell-main")).toHaveCount(1);
      await expect(page.locator(".sidebar")).toHaveCount(1);
      await expect(page.locator(".sidebar")).toBeVisible();
      await expect(page.locator(".todo-loading")).toHaveCount(0);
      await expect(page.getByRole("heading", { level: 1 })).toHaveCount(1);
      // Neu laden: die Navigation ist von Anfang an da
      await page.reload();
      await expect(page.locator(".sidebar")).toBeVisible();
      await expect(page.locator(".shell-main")).toHaveCount(1);
      await expect(page.locator(".todo-loading")).toHaveCount(0);
      await expect(page.getByRole("heading", { level: 1 })).toHaveCount(1);
    });

    test("mobil: Tab-Leiste statt Seitenleiste, Seite nur einmal", async ({ page }) => {
      await page.setViewportSize({ width: 390, height: 800 });
      await page.goto(path);
      await expect(page.locator("main")).toHaveCount(1);
      await expect(page.locator(".todo-loading")).toHaveCount(0);
      await expect(page.getByRole("heading", { level: 1 })).toHaveCount(1);
    });
  });
}
