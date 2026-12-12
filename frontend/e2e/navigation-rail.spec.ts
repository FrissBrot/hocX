import { expect, test, type APIRequestContext } from "@playwright/test";

// Einklappbare Symbolschiene (1.14): Zustand pro Browser, unter 1280 px automatisch, Gruppen als Menü.

test.describe("Navigation: Symbolschiene", () => {
  test("breit: Knopf klappt ein, Zustand bleibt nach Neuladen, Gruppe öffnet als Menü", async ({ page }) => {
    await page.setViewportSize({ width: 1440, height: 900 });
    await page.goto("/todos");
    const toggle = page.locator(".mobile-nav-toggle");
    await expect(toggle).toBeVisible();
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
      // /todos streamt hinter einem Ladegerüst (loading.tsx, ohne Shell): erst messen, wenn die Seite
      // mit der Shell steht - vorher liegt .shell-main im versteckten Streaming-Block (boundingBox null)
      await expect(page.locator(".shell-main")).toBeVisible();
      const mainBefore = await page.locator(".shell-main").boundingBox();
      expect(mainBefore).not.toBeNull();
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

  // Querreview 1.14 Fund 9: die ausgeklappte Navigation liegt über Sticky-Leisten (--z-sidebar > --z-sticky),
  // jeder Link ist an seiner Stelle wirklich anklickbar
  test("1024 px: ausgeklappte Navigation liegt über dem Inhalt", async ({ page }) => {
    await page.setViewportSize({ width: 1024, height: 800 });
    await page.goto("/settings");
    await page.locator(".mobile-nav-toggle").click();
    await expect(page.locator(".sidebar")).toHaveClass(/sidebar-open/);
    const covered = await page.evaluate(() =>
      Array.from(document.querySelectorAll<HTMLElement>(".sidebar.sidebar-open .nav-link")).filter((link) => {
        const box = link.getBoundingClientRect();
        if (box.width === 0 || box.bottom > window.innerHeight) return false;
        const hit = document.elementFromPoint(box.left + box.width / 2, box.top + box.height / 2);
        return !hit || !link.contains(hit);
      }).length
    );
    expect(covered).toBe(0);
  });

  // Querreview 1.14 Fund 5: im Schreibmodus (901-1720 px) ist .sidebar-slot nur eine Hülle; vorher war
  // sie ein zusätzliches Grid-Kind von .shell und schob den Editor um eine Zeile nach unten
  test("Schreibmodus 1440 px: Inhalt beginnt oben in der Shell", async ({ page, request }) => {
    const protocol = await emptyProtocol(request);
    await page.setViewportSize({ width: 1440, height: 900 });
    await page.goto(`/protocols/${protocol.id}`);
    await expect(page.locator(".app-frame-writing")).toBeVisible();
    await expect(page.locator(".sidebar-slot")).toHaveCSS("display", "contents");
    const gap = await page.evaluate(() => {
      const shell = document.querySelector<HTMLElement>(".app-frame-writing .shell");
      const main = document.querySelector<HTMLElement>(".app-frame-writing .shell-main");
      if (!shell || !main) return null;
      return main.getBoundingClientRect().top - shell.getBoundingClientRect().top - parseFloat(getComputedStyle(shell).paddingTop);
    });
    expect(gap).not.toBeNull();
    expect(Math.abs(gap ?? 99)).toBeLessThan(1);
  });
});

async function emptyProtocol(request: APIRequestContext) {
  const suffix = `${Date.now()}-${Math.round(Math.random() * 1e6)}`;
  const post = async (path: string, data: unknown) => {
    const response = await request.post(path, { data });
    expect(response.ok(), `POST ${path}: ${await response.text()}`).toBeTruthy();
    return response.json();
  };
  const template = await post("/api/templates", { name: `E2E Schiene ${suffix}`, protocol_number_pattern: "N-{n}", title_pattern: "Schiene {dd.mm.yyyy}", auto_create_next_protocol: false });
  return post("/api/protocols/from-template", { template_id: template.id, protocol_date: new Date().toISOString().slice(0, 10), title: `E2E Schiene ${suffix}` });
}

