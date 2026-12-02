import AxeBuilder from "@axe-core/playwright";
import { test, expect, request, type Page } from "@playwright/test";

import { authFiles, platformAdminSpecPasskeyFile } from "./auth";
import { SoftPasskey, stepUpHeaders } from "./soft-passkey";

// 1.10 Rechtliches: Verzeichnis der Datenschutzverletzungen (Konsole, nur Owner, Passkey) und das
// Popup für Vereins-Admins bei einer neuen AVV-Version. Das Popup wird mit nachgestellten Hinweisen
// geprüft: eine echte AVV-Veröffentlichung wäre plattformweit und zeigte das Popup in allen anderen
// Specs. Die fachlichen Regeln testet pytest (test_legal_notices_db.py, test_privacy_breach_db.py).
const passkeyFile = platformAdminSpecPasskeyFile("privacy-breaches");
const baseURL = process.env.PLAYWRIGHT_BASE_URL ?? "http://127.0.0.1:13000";
const origin = new URL(baseURL).origin;

async function expectNoAxeViolations(page: Page, label: string) {
  await page.waitForLoadState("networkidle").catch(() => undefined);
  const result = await new AxeBuilder({ page })
    .withTags(["wcag2a", "wcag2aa", "wcag21a", "wcag21aa"])
    .disableRules(["scrollable-region-focusable"])
    .analyze();
  expect(result.violations.map((violation) => `${label}: ${violation.id} – ${violation.nodes[0]?.target.join(" ")}`)).toEqual([]);
}

test.describe("Admin: Verzeichnis der Datenschutzverletzungen", () => {
  test.use({ storageState: authFiles.platformAdmin });
  test.setTimeout(240_000);

  test("Erfassen nur mit Passkey, Eintrag per Tastatur öffnen", async ({ page }) => {
    const passkey = await SoftPasskey.load(passkeyFile);
    expect(passkey, "Software-Passkey aus auth.setup.ts fehlt").toBeTruthy();
    const api = await request.newContext({ baseURL, storageState: authFiles.platformAdmin, extraHTTPHeaders: { Origin: origin } });
    let reference = "";
    try {
      const data = JSON.stringify({ title: `E2E Fehlversand ${Date.now()}`, discovered_at: new Date(Date.now() - 3_600_000).toISOString(), data_categories: ["contact"] });
      const bare = await api.post("/api/admin/privacy-breaches", { data, headers: { "Content-Type": "application/json" } });
      expect(bare.status()).toBe(403);
      expect((await bare.json()).detail.code).toBe("admin_step_up_required");
      const headers = await stepUpHeaders(api, passkey!, origin, "privacy-breach", "POST", "/api/admin/privacy-breaches", data);
      const created = await api.post("/api/admin/privacy-breaches", { data, headers: { "Content-Type": "application/json", ...headers } });
      expect(created.status()).toBe(201);
      reference = (await created.json()).reference;
    } finally {
      await api.dispose();
    }

    await page.goto("/admin/privacy-breaches");
    await expect(page.getByRole("heading", { level: 1, name: "Datenschutzverletzungen" })).toBeVisible();
    await expect(page.getByRole("region", { name: "Kennzahlen des Verzeichnisses" })).toBeVisible();
    await expectNoAxeViolations(page, "liste");

    // Neuer Eintrag: Dialog per Tastatur, Fokus im ersten Feld, Abbrechen gibt den Fokus zurück
    const newButton = page.getByRole("button", { name: "Neuer Eintrag" });
    await newButton.focus();
    await page.keyboard.press("Enter");
    const dialog = page.getByRole("dialog", { name: "Neuer Eintrag" });
    await expect(dialog.getByLabel(/^Kurzbezeichnung/)).toBeFocused();
    await dialog.getByRole("button", { name: "Abbrechen" }).focus();
    await page.keyboard.press("Enter");
    await expect(dialog).toBeHidden();
    await expect(newButton).toBeFocused();

    // Eintrag per Tastatur öffnen: Detail mit Abschnitten, Zurück per Tastatur
    const open = page.getByRole("button", { name: `Eintrag ${reference} öffnen` });
    await open.focus();
    await page.keyboard.press("Enter");
    await expect(page).toHaveURL(/breach=/);
    await expect(page.getByRole("heading", { name: "Betroffene Organisationen" })).toBeVisible();
    await expect(page.getByRole("heading", { name: "Meldungen" })).toBeVisible();
    await expectNoAxeViolations(page, "detail");
    await page.getByRole("button", { name: "Meldung an eine Organisation" }).focus();
    await page.keyboard.press("Enter");
    const template = page.getByRole("dialog", { name: "Meldung an eine Organisation" });
    await expect(template.getByRole("textbox", { name: "Mustertext" })).toHaveValue(new RegExp(reference));
    await page.keyboard.press("Escape");
    await expect(template).toBeHidden();
    await page.getByRole("button", { name: "Zurück zum Verzeichnis" }).focus();
    await page.keyboard.press("Enter");
    await expect(page).not.toHaveURL(/breach=/);
  });

  test("Liste bei 390 px ohne horizontales Scrollen der Seite", async ({ page }) => {
    await page.setViewportSize({ width: 390, height: 844 });
    await page.goto("/admin/privacy-breaches");
    await expect(page.getByRole("heading", { level: 1, name: "Datenschutzverletzungen" })).toBeVisible();
    const overflow = await page.evaluate(() => document.documentElement.scrollWidth - document.documentElement.clientWidth);
    expect(overflow).toBeLessThanOrEqual(1);
  });
});

test.describe("Vereins-Admin: Popup bei neuer AVV-Version", () => {
  test.use({ storageState: authFiles.admin });

  const notices = {
    dpa: { version_id: "0193a1b2-c3d4-7e5f-8a9b-0c1d2e3f4a5b", version: "9.9", title: "AVV", valid_from: "2026-01-01", previous_version: "1.0" },
    subprocessors: null,
  };

  test("«Später» per Escape, kommt in derselben Sitzung nicht wieder; «Ansehen und annehmen» per Tastatur", async ({ page }) => {
    await page.route("**/api/legal-notices", (route) => route.fulfill({ status: 200, contentType: "application/json", body: JSON.stringify(notices) }));
    await page.goto("/");
    const dialog = page.getByRole("dialog", { name: "Neue Version 9.9 des Auftragsbearbeitungsvertrags" });
    await expect(dialog).toBeVisible();
    await expect(dialog.getByText(/weiterhin die angenommene Version 1\.0/)).toBeVisible();
    await page.keyboard.press("Escape");
    await expect(dialog).toBeHidden();
    await page.reload();
    await expect(page.locator("main#main-content")).toBeVisible();
    await page.waitForLoadState("networkidle").catch(() => undefined);
    await expect(dialog).toBeHidden();

    await page.evaluate(() => window.sessionStorage.clear());
    await page.reload();
    await expect(dialog).toBeVisible();
    await dialog.getByRole("button", { name: "Ansehen und annehmen" }).focus();
    await page.keyboard.press("Enter");
    await expect(page).toHaveURL(/\/tenant-settings\/privacy\?dpa=review/);
  });
});
