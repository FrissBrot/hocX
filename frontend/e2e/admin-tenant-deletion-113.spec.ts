import { test, expect, request, type Page, type TestInfo } from "@playwright/test";

import { authFiles, platformAdminSpecPasskeyFile } from "./auth";
import { SoftPasskey, stepUpHeaders } from "./soft-passkey";

// Organisation löschen 1.13 (Bedrohungsmodell TM-05): «Löschen» merkt nur noch vor (gesperrt,
// Daten bleiben, endgültig nach 7 Tagen durch den Job), Abbrechen hebt die Sperre auf. Beides mit
// echter, an Methode/Pfad/Body gebundener Passkey-Bestätigung (Step-up «tenant-delete»). Bedienung
// per Tastatur, Screenshots Light/Dark bei 1440 und 390 px. Die endgültige Löschung nach Ablauf
// prüft pytest (tests/test_tenant_deletion.py, Zeitreise über now=).
const passkeyFile = platformAdminSpecPasskeyFile("tenant-deletion");
const baseURL = process.env.PLAYWRIGHT_BASE_URL ?? "http://127.0.0.1:13000";
const origin = new URL(baseURL).origin;

async function realStepUps(page: Page) {
  const passkey = await SoftPasskey.load(passkeyFile);
  expect(passkey, "Software-Passkey aus auth.setup.ts fehlt").toBeTruthy();
  const api = await request.newContext({ baseURL, storageState: authFiles.platformAdmin, extraHTTPHeaders: { Origin: origin } });
  await page.addInitScript(() => {
    const one = new Uint8Array([1]).buffer;
    Object.defineProperty(navigator.credentials, "get", {
      configurable: true,
      value: async () => ({ id: "AQ", rawId: one, type: "public-key", response: { clientDataJSON: one, authenticatorData: one, signature: one, userHandle: null } }),
    });
  });
  await page.route("**/api/admin/mfa/step-up/start", (route) => route.fulfill({ json: { flow_token: "e2e", public_key: { challenge: "AQ", rpId: "localhost" } } }));
  // Die Browser-Anfrage bekommt eine echte Bestätigung des Software-Passkeys für genau diese Methode/Pfad/Body
  await page.route(/\/api\/admin\/tenants\/[^/]+(\/deletion\/cancel)?$/, async (route) => {
    const original = route.request();
    if (!["DELETE", "POST"].includes(original.method())) return route.continue();
    const path = new URL(original.url()).pathname;
    const confirm = await stepUpHeaders(api, passkey!, origin, "tenant-delete", original.method(), path, original.postData() ?? "");
    const headers = Object.fromEntries(Object.entries(original.headers()).filter(([name]) => name.toLowerCase() !== "x-hocx-step-up"));
    await route.continue({ headers: { ...headers, ...confirm } });
  });
  return { api, passkey: passkey! };
}

async function shoot(page: Page, testInfo: TestInfo, name: string) {
  for (const width of [1440, 390]) {
    await page.setViewportSize({ width, height: width === 390 ? 844 : 900 });
    for (const theme of ["light", "dark"] as const) {
      await page.evaluate((value) => document.documentElement.setAttribute("data-theme", value), theme);
      await page.screenshot({ path: testInfo.outputPath(`${name}-${width}-${theme}.png`), fullPage: true });
    }
  }
  await page.setViewportSize({ width: 1440, height: 900 });
  await page.evaluate(() => document.documentElement.setAttribute("data-theme", "light"));
}

test.describe("Organisation löschen 1.13: Vormerkung mit Frist", () => {
  test.use({ storageState: authFiles.platformAdmin });
  test.setTimeout(240_000);

  test("Vormerken und Abbrechen per Tastatur, Sperre sichtbar", async ({ page }, testInfo) => {
    const { api, passkey } = await realStepUps(page);
    const name = `E2E Löschfrist ${Date.now()}`;
    try {
      const created = await api.post("/api/admin/tenants", { data: { name } });
      expect(created.ok(), await created.text()).toBeTruthy();
      const tenant = (await created.json()) as { id: string };

      // Ohne Passkey-Bestätigung lehnt das Backend ab
      const bare = await api.delete(`/api/admin/tenants/${tenant.id}`);
      expect(bare.status()).toBe(403);

      await page.goto(`/admin/tenants/${tenant.id}`);
      const actions = page.getByRole("button", { name: "Weitere Aktionen" });
      await expect(actions).toBeVisible({ timeout: 60_000 });
      await actions.focus();
      await page.keyboard.press("Enter");
      await page.getByRole("menuitem", { name: "Löschen" }).focus();
      await page.keyboard.press("Enter");
      const dialog = page.getByRole("alertdialog");
      await expect(dialog.getByText("nach Ablauf der Löschfrist (Standard: 7 Tage)")).toBeVisible();
      await dialog.getByRole("button", { name: "Zur Löschung vormerken" }).focus();
      await page.keyboard.press("Enter");

      await expect(page.getByText(/Zur Löschung vorgemerkt: Die Organisation ist gesperrt/)).toBeVisible();
      await expect(page.locator(".admin-tenant-status-badges").getByText("Zur Löschung vorgemerkt")).toBeVisible();
      const detail = await (await api.get(`/api/admin/tenants/${tenant.id}`)).json();
      expect(detail.deletion_due_at).toBeTruthy();
      expect(new Date(detail.deletion_due_at).getTime() - Date.now()).toBeGreaterThan(6.9 * 24 * 3600 * 1000);
      await shoot(page, testInfo, "tenant-deletion-pending");

      // Abbrechen: eigener Button, per Tastatur
      const cancel = page.getByRole("button", { name: "Löschung abbrechen" });
      await cancel.focus();
      await page.keyboard.press("Enter");
      const confirm = page.getByRole("alertdialog");
      // Kein Gefahrenton: die Bestätigung hat den Fokus, Enter bestätigt
      await expect(confirm.getByRole("button", { name: "Löschung abbrechen" })).toBeFocused();
      await page.keyboard.press("Enter");
      await expect(page.getByText(/Zur Löschung vorgemerkt: Die Organisation ist gesperrt/)).toHaveCount(0);
      expect((await (await api.get(`/api/admin/tenants/${tenant.id}`)).json()).deletion_due_at).toBeNull();
    } finally {
      await passkey.save(passkeyFile);
      await api.dispose();
    }
  });
});
