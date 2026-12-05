import { expect, test, type BrowserContext, type Page } from "@playwright/test";
import fs from "node:fs/promises";

import { tenantTotpFile } from "./auth";
import { freshTotpCode } from "./totp";

// Patch 1.12.2: Hinweis «Anmeldung von einem neuen Gerät» bei jeder Anmeldung vom selben Browser.
// Anmelden über die echte Anmeldeseite, abmelden, wieder anmelden - auch nach einem «Neustart» des
// Browsers (gespeicherte Cookies in einem neuen Kontext): das Gerät bleibt dasselbe, es entsteht
// kein weiteres bekanntes Gerät (und damit kein weiterer Hinweis).

const email = process.env.E2E_WRITER_EMAIL ?? "writer@hocx.local";
const password = process.env.E2E_USER_PASSWORD ?? "ChangeMe123!";

async function uiLogin(page: Page) {
  await page.goto("/login");
  await page.locator('input[type="email"]').fill(email);
  await page.locator('input[autocomplete="current-password"]').fill(password);
  await page.locator('button[type="submit"].signin-primary').first().click();
  const code = page.locator('input[autocomplete="one-time-code"]').first();
  const done = page.waitForURL((url) => !url.pathname.startsWith("/login"), { timeout: 60_000 });
  const outcome = await Promise.race([done.then(() => "done" as const), code.waitFor({ timeout: 60_000 }).then(() => "totp" as const)]);
  if (outcome === "totp") {
    const secrets = JSON.parse(await fs.readFile(tenantTotpFile, "utf-8")) as Record<string, string>;
    const { code: totp } = await freshTotpCode(secrets[email]);
    await code.fill(totp);
    await code.press("Enter");
    await page.waitForURL((url) => !url.pathname.startsWith("/login"), { timeout: 60_000 });
  }
}

async function deviceCookie(context: BrowserContext) {
  return (await context.cookies()).find((cookie) => cookie.name.endsWith("hocx_device"));
}

async function deviceCount(page: Page): Promise<number> {
  const response = await page.request.get("/api/users/me/devices");
  expect(response.ok(), await response.text()).toBeTruthy();
  return ((await response.json()) as unknown[]).length;
}

test("Erneute Anmeldung vom selben Browser bleibt ein bekanntes Gerät", async ({ browser }) => {
  test.setTimeout(240_000);
  const context = await browser.newContext({ storageState: { cookies: [], origins: [] } });
  const page = await context.newPage();
  await uiLogin(page);
  const first = await deviceCookie(context);
  expect(first, "Gerätecookie nach der Anmeldung").toBeTruthy();
  expect(first!.httpOnly).toBe(true);
  expect(first!.expires).toBeGreaterThan(Date.now() / 1000 + 80 * 24 * 3600);
  const devicesAfterFirst = await deviceCount(page);

  // Abmelden über die Oberfläche wie die Person (Konto-Menü), dann wieder anmelden
  const locale = (await context.cookies()).find((cookie) => cookie.name === "hocx_locale")?.value ?? "de";
  const nav = JSON.parse(await fs.readFile(`messages/${locale}/nav.json`, "utf8"));
  await page.goto("/");
  await page.locator(".identity-button").click();
  await page.getByRole("menuitem", { name: nav.logout }).click();
  await expect(page).toHaveURL(/\/login/, { timeout: 30_000 });
  expect((await deviceCookie(context))?.value, "Abmelden lässt das Gerätecookie stehen").toBe(first!.value);

  await uiLogin(page);
  expect((await deviceCookie(context))?.value).toBe(first!.value);
  expect(await deviceCount(page)).toBe(devicesAfterFirst);

  // Browser-Neustart: gespeicherte Cookies (ohne Sitzungs-Cookies) in einem neuen Kontext
  const state = await context.storageState();
  await context.close();
  const restarted = await browser.newContext({ storageState: { ...state, cookies: state.cookies.filter((cookie) => cookie.expires > 0) } });
  const page2 = await restarted.newPage();
  await page2.request.post("/api/auth/logout");
  await uiLogin(page2);
  expect((await deviceCookie(restarted))?.value).toBe(first!.value);
  expect(await deviceCount(page2)).toBe(devicesAfterFirst);
  await restarted.close();
});
