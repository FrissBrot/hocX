import { test, expect } from "@playwright/test";

// Landing Page v2 (Design «hocX Landing Page v2»): Inhalte aus den öffentlichen Endpunkten
// (Abos, Kunden), Neuigkeiten aus website/content, Bedienung per Tastatur (Produkt-Tour, Fragen),
// Seite «Neuigkeiten». Legt Screenshots (Light/Dark, 1440 und 390 px) ab.

test("Landing Page: Daten aus dem Katalog und Bedienung per Tastatur", async ({ page }) => {
  test.setTimeout(180_000);
  const comparison = await (await page.request.get("/api/public/plan-comparison")).json();
  const customers: { name: string }[] = await (await page.request.get("/api/public/customers")).json();
  const count = await page.request.get("/api/public/customers/count");
  expect(count.ok()).toBe(true);
  expect(Object.keys(await count.json())).toEqual(["organizations_at_least"]);

  await page.setViewportSize({ width: 1440, height: 1000 });
  await page.goto("/website");
  await expect(page.getByRole("heading", { level: 1 })).toBeVisible({ timeout: 60_000 });

  // Abos genau wie im Katalog, Kunden genau wie freigegeben
  const pricing = page.locator("#preise");
  for (const plan of comparison.plans) await expect(pricing.getByRole("heading", { name: plan.name, exact: true })).toBeVisible();
  for (const customer of customers) await expect(page.getByRole("region", { name: "Im Einsatz bei" }).getByText(customer.name, { exact: true })).toBeVisible();

  // Produkt-Tour: ein Tab-Halt, Pfeiltasten wechseln den Bereich
  const firstTab = page.getByRole("tab").first();
  await firstTab.focus();
  await page.keyboard.press("ArrowRight");
  await expect(page.getByRole("tab", { name: "Pendenzen" })).toHaveAttribute("aria-selected", "true");
  await expect(page.getByRole("tab", { name: "Pendenzen" })).toBeFocused();

  // Fragen: per Tastatur auf- und zuklappen
  const question = page.locator(".ws-faq-question").nth(1);
  await question.focus();
  await page.keyboard.press("Enter");
  await expect(page.locator(".ws-faq-item").nth(1)).toHaveAttribute("open", "");

  // Neuigkeiten
  await page.getByRole("link", { name: "Alle Neuigkeiten →" }).click();
  await expect(page).toHaveURL(/\/website\/changes$/);
  await expect(page.getByRole("heading", { level: 1, name: "Neue Funktionen in hocX" })).toBeVisible();
  await expect(page.locator(".ws-release").first()).toBeVisible();
});

test("Landing Page: Screenshots Light/Dark, 1440 und 390 px", async ({ page }) => {
  test.setTimeout(240_000);
  for (const theme of ["light", "dark"]) {
    for (const width of [1440, 390]) {
      await page.setViewportSize({ width, height: 1000 });
      await page.goto("/website");
      await page.evaluate((value) => localStorage.setItem("hocx-theme", value), theme);
      await page.reload();
      await expect(page.getByRole("heading", { level: 1 })).toBeVisible({ timeout: 60_000 });
      // keine waagrechte Scrollleiste
      expect(await page.evaluate(() => document.documentElement.scrollWidth <= window.innerWidth)).toBe(true);
      await page.screenshot({ path: `test-results/website-v2-${theme}-${width}.png`, fullPage: true });
      await page.goto("/website/changes");
      await expect(page.getByRole("heading", { level: 1 })).toBeVisible();
      await page.screenshot({ path: `test-results/website-v2-changes-${theme}-${width}.png`, fullPage: true });
    }
  }
});
