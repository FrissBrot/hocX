import { test, expect, type Page } from "@playwright/test";
import { authFiles } from "./auth";
import { SHOTS, shot, texts } from "./dashboard-page";

// 1.12.2: Scheiterte GET /api/dashboard beim Seitenaufbau (Server-Render), blieb die Übersicht für
// immer auf «Wird geladen …». Jetzt lädt der Browser nach (eine automatische Wiederholung), danach
// «Erneut laden».
// Den Fehler im Server-Render erzeugt das echte Rate-Limit der Übersicht (60 je Minute und Konto,
// api/routes/dashboard.py); die Antworten an den Browser steuert page.route. Eigenes Konto
// (Admin des zweiten Mandanten), das keine andere Spec auf der Übersicht prüft. Seriell: beide
// Tests teilen das Fenster des Rate-Limits.
const LIMIT = 60;

test.describe.configure({ mode: "serial" });
test.use({ storageState: authFiles.tenantTwo });

async function exhaustLimitKeepingData(page: Page): Promise<unknown> {
  const first = await page.request.get("/api/dashboard");
  // Vom letzten Test kann das Fenster schon voll sein: dann bis zum neuen Fenster warten
  if (first.status() === 429) {
    await expect.poll(async () => (await page.request.get("/api/dashboard")).status(), { timeout: 70_000, intervals: [5_000] }).toBe(200);
  }
  const data = await (await page.request.get("/api/dashboard")).json();
  for (let hit = 0; hit < LIMIT; hit += 1) {
    if ((await page.request.get("/api/dashboard")).status() === 429) break;
  }
  expect((await page.request.get("/api/dashboard")).status()).toBe(429);
  return data;
}

test("Server-Render scheitert: Browser lädt nach und wiederholt einmal automatisch", async ({ page }) => {
  test.setTimeout(240_000);
  await page.setViewportSize({ width: 1440, height: 900 });
  const data = await exhaustLimitKeepingData(page);
  let calls = 0;
  await page.route(/\/api\/dashboard$/, (route) => {
    calls += 1;
    return calls === 1 ? route.fulfill({ status: 500, json: { detail: "Internal Server Error" } }) : route.fulfill({ json: data });
  });
  await page.goto("/");
  const { d } = await texts(page);
  await expect(page.locator(".dash-grid")).toBeVisible({ timeout: 30_000 });
  expect(calls).toBe(2);
  await expect(page.getByText(d.loading, { exact: true })).toHaveCount(0);
});

test("Server-Render und Nachladen scheitern: «Erneut laden» per Tastatur", async ({ page }) => {
  test.setTimeout(240_000);
  const data = await exhaustLimitKeepingData(page);
  let failing = true;
  await page.route(/\/api\/dashboard$/, (route) =>
    failing ? route.fulfill({ status: 500, json: { detail: "Internal Server Error" } }) : route.fulfill({ json: data }),
  );
  for (const width of [1440, 390]) {
    failing = true;
    await page.setViewportSize({ width, height: width < 900 ? 844 : 900 });
    await page.goto("/");
    const { d } = await texts(page);
    const retry = page.getByRole("button", { name: d.state.retry, exact: true });
    await expect(page.getByText(d.state.loadFailed)).toBeVisible({ timeout: 30_000 });
    // Fehlerzustand hell/dunkel; ohne fullPage (das ganzseitige Bild ändert kurz die Fenstergrösse,
    // die Übersicht mountet neu und lädt selbst nach - dann gäbe es nichts mehr zu drücken)
    for (const theme of ["light", "dark"] as const) {
      await page.evaluate((value) => document.documentElement.setAttribute("data-theme", value), theme);
      await page.screenshot({ path: `${SHOTS}/ssr-fehler-${width}-${theme}.png` });
    }
    await retry.focus();
    await expect(retry).toBeFocused();
    failing = false;
    await page.keyboard.press("Enter");
    await expect(page.locator(".dash-grid")).toBeVisible({ timeout: 30_000 });
    await shot(page, "ssr-nachgeladen");
  }
});
