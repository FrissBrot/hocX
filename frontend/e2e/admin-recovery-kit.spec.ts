import { test, expect, request, type Page, type TestInfo } from "@playwright/test";

import { authFiles, platformAdminSpecPasskeyFile } from "./auth";
import { SoftPasskey, stepUpHeaders } from "./soft-passkey";

// Notfallmappe (1.9.1): Reiter nur für Owner, Skript erst nach echter, an Methode/Pfad/Body gebundener
// Passkey-Bestätigung (Step-up «recovery-kit»), keine Secret-Werte im Skript, Bestätigung «abgelegt»
// mit Zeitpunkt. Bedienung per Tastatur, Screenshots Light/Dark bei 1440 und 390 px.
const passkeyFile = platformAdminSpecPasskeyFile("recovery-kit");
const baseURL = process.env.PLAYWRIGHT_BASE_URL ?? "http://127.0.0.1:13000";
const origin = new URL(baseURL).origin;
const SCRIPT_PATH = "/api/admin/backups/recovery-kit/script";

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
  const seen: boolean[] = [];
  await page.route(/\/api\/admin\/backups\/recovery-kit\/script$/, async (route) => {
    const original = route.request();
    seen.push(Boolean(original.headers()["x-hocx-step-up"]));
    const confirm = await stepUpHeaders(api, passkey!, origin, "recovery-kit", "POST", SCRIPT_PATH, original.postData() ?? "");
    const headers = Object.fromEntries(Object.entries(original.headers()).filter(([name]) => name.toLowerCase() !== "x-hocx-step-up"));
    await route.continue({ headers: { ...headers, ...confirm } });
  });
  return { api, seen };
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

test.describe("Backups 1.9.1: Notfallmappe", () => {
  test.use({ storageState: authFiles.platformAdmin });
  test.setTimeout(240_000);

  test("Skript nur mit Passkey, per Tastatur kopieren und bestätigen", async ({ page, context }, testInfo) => {
    await context.grantPermissions(["clipboard-read", "clipboard-write"]);
    const { api, seen } = await realStepUps(page);
    try {
      // ohne Bestätigung lehnt das Backend ab
      const bare = await api.post(SCRIPT_PATH);
      expect(bare.status()).toBe(403);
      expect((await bare.json()).detail.code).toBe("admin_step_up_required");

      await page.goto("/admin/backups");
      const tab = page.getByRole("tab", { name: "Notfallmappe" });
      await tab.focus();
      await page.keyboard.press("Enter");
      await expect(page).toHaveURL(/tab=recoveryKit/);
      await expect(page.getByRole("heading", { name: "Notfallmappe", level: 2 })).toBeVisible();
      await shoot(page, testInfo, "notfallmappe-status");

      const show = page.getByRole("button", { name: "Skript anzeigen" });
      await show.focus();
      await page.keyboard.press("Enter");
      const area = page.getByLabel("Skript der Notfallmappe");
      await expect(area).toBeVisible();
      expect(seen).toEqual([true]);
      const text = (await area.textContent()) ?? "";
      expect(text).toContain("hocx_manifest()");
      expect(text).toMatch(/env\tAUTH_SECRET\t/);
      // nur Namen, keine Werte: Schlüsselzeilen haben genau Name, Gruppe, geheim, Regel, Zweck, Folgen
      expect(text).not.toMatch(/AUTH_SECRET=/);

      const copy = page.getByRole("button", { name: "Skript kopieren" });
      await copy.focus();
      await page.keyboard.press("Enter");
      await expect(page.getByText("Skript in die Zwischenablage kopiert.")).toBeVisible();
      await shoot(page, testInfo, "notfallmappe-skript");

      const confirmButton = page.getByRole("button", { name: "Mappe erstellt und abgelegt" });
      await confirmButton.focus();
      await page.keyboard.press("Enter");
      const dialog = page.getByRole("alertdialog", { name: "Notfallmappe bestätigen" });
      await expect(dialog.getByText(/vom Server geholt/)).toBeVisible();
      await dialog.getByRole("button", { name: "Ja, abgelegt" }).click();
      await expect(page.getByText(/Zuletzt erstellt am/)).toBeVisible();
      await expect(page.getByText(/noch keine Notfallmappe/)).toHaveCount(0);
      const status = await (await api.get("/api/admin/backups/recovery-kit")).json();
      expect(status.confirmed_at).toBeTruthy();
      expect(status.keys_changed).toBe(false);
    } finally {
      await api.dispose();
    }
  });
});
