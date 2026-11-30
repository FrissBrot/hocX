import { test, expect, request, type Page, type TestInfo } from "@playwright/test";

import { authFiles, platformAdminSpecPasskeyFile } from "./auth";
import { SoftPasskey, stepUpHeaders } from "./soft-passkey";

// Backups 1.7: «Verbindung jetzt prüfen» (owner, Passkey wie bei den Einstellungen, Audit) und der
// Zeitplan in Schweizer Lokalzeit. Eigener Passkey dieser Spec (auth.ts, platformAdminSpecPasskeys).
//
// Im E2E-Stack ist kein Backup-System eingerichtet (BACKUP_ENABLED fehlt): die echte Anfrage geht
// mit echter, an Methode/Pfad/Body gebundener Passkey-Bestätigung ans Backend und wird dort fachlich
// abgelehnt («nicht eingerichtet») - das prüft Rolle und Step-up durchgehend. Den Ablauf mit Ergebnis
// (der Worker prüft die Storage Box) spielt die Route nach; die Prüfung selbst testet pytest gegen ein
// echtes Borg-Repository (tests/test_backup_probe.py).
const passkeyFile = platformAdminSpecPasskeyFile("backup-probe");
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
  const seen: { stepUp: boolean }[] = [];
  await page.route(/\/api\/admin\/backups\/probe$/, async (route) => {
    const original = route.request();
    // Nur der Start (POST) braucht den Passkey; Statusabfragen ohne Eingriff durchlassen. Sonst
    // lief nach Testende noch ein Handler mit dem schon geschlossenen API-Kontext («Request
    // context disposed», wiederholt in den 1.8-Läufen).
    if (original.method() !== "POST") return route.continue();
    seen.push({ stepUp: Boolean(original.headers()["x-hocx-step-up"]) });
    const confirm = await stepUpHeaders(api, passkey!, origin, "backup-settings", "POST", "/api/admin/backups/probe", original.postData() ?? "");
    const headers = Object.fromEntries(Object.entries(original.headers()).filter(([name]) => name.toLowerCase() !== "x-hocx-step-up"));
    await route.continue({ headers: { ...headers, ...confirm } });
  });
  return { api, seen };
}

async function shoot(page: Page, testInfo: TestInfo, name: string) {
  for (const theme of ["light", "dark"] as const) {
    await page.evaluate((value) => document.documentElement.setAttribute("data-theme", value), theme);
    await page.screenshot({ path: testInfo.outputPath(`${name}-${theme}.png`), fullPage: true });
  }
  await page.evaluate(() => document.documentElement.setAttribute("data-theme", "light"));
}

const done = (ok: boolean) => ({
  state: "done", requested_at: new Date(Date.now() - 6_000).toISOString(), requested_by_email: "owner@example.com",
  finished_at: new Date().toISOString(), ok,
  steps: ok
    ? { read: { state: "ok", code: null }, write: { state: "ok", code: null }, lock: { state: "ok", code: null } }
    : { read: { state: "ok", code: null }, write: { state: "skipped", code: null }, lock: { state: "failed", code: "borg_lock_timeout" } },
});

test.describe("Backups 1.7: Verbindung jetzt prüfen", () => {
  test.use({ storageState: authFiles.platformAdmin });
  test.setTimeout(240_000);

  test("echte Anfrage mit Passkey; ohne eingerichtetes Backup fachlich abgelehnt", async ({ page }) => {
    const { api, seen } = await realStepUps(page);
    try {
      await page.goto("/admin/backups?tab=settings");
      await expect(page.getByRole("heading", { name: "Zeitplan" })).toBeVisible();
      // Uhrzeiten in Schweizer Zeit, im Sommer wie im Winter
      await expect(page.getByText(/Uhrzeiten in Schweizer Zeit, im Sommer wie im Winter/)).toBeVisible();
      const run = page.getByRole("button", { name: "Verbindung jetzt prüfen" });
      await run.focus();
      await page.keyboard.press("Enter");
      await expect(page.getByText(/nicht eingerichtet/).last()).toBeVisible();
      expect(seen.length).toBe(1);
      // ohne Bestätigung lehnt das Backend ab
      const bare = await api.post("/api/admin/backups/probe");
      expect(bare.status()).toBe(403);
      expect((await bare.json()).detail.code).toBe("admin_step_up_required");
    } finally {
      await page.unrouteAll({ behavior: "wait" });
      await api.dispose();
    }
  });

  test("Ablauf mit Ergebnis je Schritt, hell/dunkel, 1440 und 390 px", async ({ page }, testInfo) => {
    for (const [width, height] of [[1440, 1000], [390, 844]] as const) {
      await page.setViewportSize({ width, height });
      await page.unrouteAll({ behavior: "ignoreErrors" });
      let result = done(true);
      let calls = 0;
      await page.addInitScript(() => {
        const one = new Uint8Array([1]).buffer;
        Object.defineProperty(navigator.credentials, "get", {
          configurable: true,
          value: async () => ({ id: "AQ", rawId: one, type: "public-key", response: { clientDataJSON: one, authenticatorData: one, signature: one, userHandle: null } }),
        });
      });
      await page.route("**/api/admin/mfa/step-up/start", (route) => route.fulfill({ json: { flow_token: "e2e", public_key: { challenge: "AQ", rpId: "localhost" } } }));
      await page.route(/\/api\/admin\/backups\/probe$/, (route) => {
        calls += 1;
        return route.fulfill({ status: 202, json: { state: "pending", requested_at: new Date().toISOString(), requested_by_email: "owner@example.com", finished_at: null, ok: null, steps: {} } });
      });
      await page.route(/\/api\/admin\/backups\/settings$/, async (route) => {
        if (route.request().method() !== "GET") return route.continue();
        const real = await (await route.fetch()).json();
        return route.fulfill({ json: { ...real, probe: calls ? result : real.probe } });
      });
      await page.goto("/admin/backups?tab=settings");
      await page.getByRole("button", { name: "Verbindung jetzt prüfen" }).click();
      await expect(page.getByText(/Lesen, Schreiben und Sperren funktionieren/)).toBeVisible({ timeout: 20_000 });
      await expect(page.getByRole("list", { name: "Ergebnis je Prüfschritt" }).getByText("In Ordnung")).toHaveCount(3);
      await shoot(page, testInfo, `probe-ok-${width}`);
      expect(await page.evaluate(() => document.documentElement.scrollWidth)).toBeLessThanOrEqual(width);

      result = done(false);
      await page.getByRole("button", { name: "Verbindung jetzt prüfen" }).click();
      await expect(page.getByText(/Eine andere Sitzung hält die Sperre/)).toBeVisible({ timeout: 20_000 });
      await shoot(page, testInfo, `probe-failed-${width}`);
    }
  });
});
