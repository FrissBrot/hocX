import { test, expect, APIRequestContext, Page } from "@playwright/test";

// Jahreszyklus (1.11): Hauptzyklus per Tastatur wechseln, Jahreszyklus aus einer Vorlage anlegen.
// Screenshots Light/Dark bei 1440 und 390 px (test-results/cycles-*.png).

type Cycle = { id: string; name: string; is_primary?: boolean };

async function api(request: APIRequestContext, method: "get" | "post" | "delete", path: string, data?: unknown) {
  const response = await request[method](path, data === undefined ? undefined : { data });
  expect(response.ok(), `${method.toUpperCase()} ${path}: ${await response.text()}`).toBeTruthy();
  return response.status() === 204 ? null : response.json();
}

async function shoot(page: Page, name: string) {
  for (const theme of ["light", "dark"] as const) {
    await page.evaluate((value) => { document.documentElement.dataset.theme = value; }, theme);
    await page.waitForTimeout(400);
    await page.screenshot({ path: `test-results/cycles-${name}-${theme}.png`, fullPage: true });
  }
  await page.evaluate(() => { document.documentElement.dataset.theme = "light"; });
}

test("Hauptzyklus wechseln und Jahreszyklus aus Vorlage anlegen (Tastatur)", async ({ page, request }) => {
  test.setTimeout(180_000);
  const suffix = Date.now();
  const before: Cycle[] = await api(request, "get", "/api/cycle-configs");
  const originalPrimary = before.find((cycle) => cycle.is_primary) ?? null;
  const first: Cycle = await api(request, "post", "/api/cycle-configs", { name: `E2E A ${suffix}`, reset_month: 7, reset_day: 31 });
  const second: Cycle = await api(request, "post", "/api/cycle-configs", { name: `E2E B ${suffix}`, reset_month: 12, reset_day: 31 });
  const created: string[] = [first.id, second.id];
  try {
    await page.setViewportSize({ width: 1440, height: 900 });
    await page.goto("/cycles");
    await expect(page.getByRole("heading", { name: "Jahreszyklus", level: 1 })).toBeVisible();

    // B per Tastatur zum Hauptzyklus machen
    const card = page.locator(".responsibility-card", { hasText: `E2E B ${suffix}` });
    const makePrimary = card.getByRole("button", { name: "Als Hauptzyklus festlegen" });
    await makePrimary.focus();
    await page.keyboard.press("Enter");
    await expect(page.locator(".responsibility-card").first()).toContainText(`E2E B ${suffix}`);
    await expect(page.locator(".responsibility-card").first().getByText("Hauptzyklus")).toBeVisible();
    const afterSwitch: Cycle[] = await api(request, "get", "/api/cycle-configs");
    expect(afterSwitch.filter((cycle) => cycle.is_primary).map((cycle) => cycle.id)).toEqual([second.id]);
    await shoot(page, "list-1440");

    // Hauptzyklus löschen ist gesperrt, solange es andere gibt
    await page.locator(".responsibility-card").first().getByRole("button", { name: "Löschen" }).click();
    await expect(page.getByText(/Lege zuerst einen anderen als Hauptzyklus fest/)).toBeVisible();

    // Neuer Jahreszyklus aus der Vorlage «Saison» - Radio-Gruppe mit Pfeiltasten
    await page.getByRole("button", { name: /Neuer Jahreszyklus/ }).click();
    const calendar = page.getByRole("radio", { name: /Kalenderjahr/ });
    await calendar.focus();
    await page.keyboard.press("ArrowDown");
    await page.keyboard.press("ArrowDown");
    await expect(page.getByRole("radio", { name: /Saison/ })).toBeChecked();
    const name = page.locator(".card form input:not([type])").first();
    await expect(name).toHaveValue("Saison");
    await name.fill(`E2E Saison ${suffix}`);
    await shoot(page, "create-1440");
    const response = page.waitForResponse((r) => r.url().endsWith("/api/cycle-configs") && r.request().method() === "POST");
    await name.press("Enter");
    const saison: Cycle & { reset_month: number; reset_day: number } = await (await response).json();
    created.push(saison.id);
    expect([saison.reset_month, saison.reset_day, saison.is_primary]).toEqual([6, 30, false]);
    await expect(page.locator(".responsibility-card", { hasText: `E2E Saison ${suffix}` })).toBeVisible();

    await page.setViewportSize({ width: 390, height: 844 });
    await page.reload();
    await expect(page.getByText(`E2E B ${suffix}`)).toBeVisible({ timeout: 60_000 });
    await shoot(page, "list-390");
  } finally {
    // Ursprünglichen Hauptzyklus wiederherstellen, sonst einen eigenen Rest zuletzt löschen
    if (originalPrimary) await request.post(`/api/cycle-configs/${originalPrimary.id}/primary`).catch(() => {});
    const now: Cycle[] = await (await request.get("/api/cycle-configs")).json();
    const ours = now.filter((cycle) => created.includes(cycle.id)).sort((a, b) => Number(Boolean(a.is_primary)) - Number(Boolean(b.is_primary)));
    for (const cycle of ours) await request.delete(`/api/cycle-configs/${cycle.id}`).catch(() => {});
  }
});
