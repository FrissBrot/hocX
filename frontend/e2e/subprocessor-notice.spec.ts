import AxeBuilder from "@axe-core/playwright";
import { test, expect, type Page } from "@playwright/test";
import { authFiles } from "./auth";

// Mitteilung «Neue Liste der beigezogenen Dienstleister» beim Öffnen (1.11, Design 2026-12-02).
// Der Versand verlangt im Adminportal eine Passkey-Bestätigung; Diff-Logik, Rechte und Mail prüfen
// die Backend-Tests (test_subprocessors_db.py). Hier zählt die Oberfläche: die Antwort von
// /api/legal-notices wird vorgegeben, die Kenntnisnahme abgefangen und geprüft.
// Screenshots Light/Dark × 1440/390 nach SUBPROC_SHOTS_DIR (sonst in den Testausgaben).

const shotsDir = process.env.SUBPROC_SHOTS_DIR;
const TITLE = "Neue Liste der beigezogenen Dienstleister";

const notice = {
  id: "0193b2f0-0000-7000-8000-000000000001",
  notified_at: "2026-11-28T09:00:00Z",
  effective_date: "2026-12-14",
  message: "Wir wechseln den E-Mail-Versand, weil Benachrichtigungen damit zuverlässiger ankommen. Die Datenbank liegt zusätzlich in einem zweiten Rechenzentrum, als Sicherung.",
  url: "https://www.example.ch/subprocessors",
  changes: [
    { status: "new", name: "Beispiel Mail AG", purpose: "Versand von E-Mails, z. B. Einladungen und Benachrichtigungen", country: "USA, Standardvertragsklauseln", data_categories: "E-Mail-Adressen, Namen", previous_name: null },
    { status: "changed", name: "Beispiel Hosting AG", purpose: "Hosting der Datenbank und der Dateien", country: "Deutschland und Finnland", data_categories: "Alle Daten der Organisation", previous_name: null },
    { status: "removed", name: "Alter Mailversand GmbH", purpose: "Bisheriger E-Mail-Versand", country: "USA", data_categories: "", previous_name: null },
  ],
};

async function withNotice(page: Page, acks: string[]) {
  await page.route(/\/api\/legal-notices$/, (route) => route.fulfill({ json: { dpa: null, subprocessors: notice } }));
  await page.route(/\/api\/legal-notices\/subprocessors\/ack$/, async (route) => {
    acks.push(route.request().postData() ?? "");
    await route.fulfill({ status: 204, body: "" });
  });
}

test.describe("Mitteilung zu den beigezogenen Dienstleistern", () => {
  test.use({ storageState: authFiles.admin });
  test.setTimeout(240_000);

  test("Dialog mit Änderungen, Tastatur (Fokusfalle, Esc = zur Kenntnis) und axe", async ({ page }) => {
    const acks: string[] = [];
    await withNotice(page, acks);
    await page.goto("/");
    const dialog = page.getByRole("dialog", { name: TITLE });
    await expect(dialog).toBeVisible();
    await expect(dialog).toHaveAttribute("aria-modal", "true");
    await expect(dialog).toContainText("Mitteilung des Betreibers · 28.11.2026");
    await expect(dialog).toContainText("1 neu, 1 geändert und 1 entfällt");
    await expect(dialog.locator("del", { hasText: "Alter Mailversand GmbH" })).toBeVisible();
    await expect(dialog).toContainText("Einstellungen › Datenschutz › Vertrag & Hinweise");
    const link = dialog.getByRole("link", { name: /Ganze Liste ansehen/ });
    await expect(link).toHaveAttribute("target", "_blank");

    const axe = await new AxeBuilder({ page }).include("[role=dialog]").withTags(["wcag2a", "wcag2aa", "wcag21a", "wcag21aa"]).analyze();
    expect(axe.violations.map((violation) => `${violation.id} – ${violation.nodes[0]?.target.join(" ")}`)).toEqual([]);

    // Fokusfalle: Tab läuft nur durch Kreuz, Link und «Verstanden»
    for (let step = 0; step < 6; step += 1) {
      await page.keyboard.press("Tab");
      expect(await dialog.evaluate((element) => element.contains(document.activeElement))).toBe(true);
    }
    await page.keyboard.press("Escape");
    await expect(dialog).toBeHidden();
    await expect.poll(() => acks.length).toBe(1);
    expect(JSON.parse(acks[0])).toEqual({ id: notice.id });
  });

  test("«Verstanden» per Tastatur", async ({ page }) => {
    const acks: string[] = [];
    await withNotice(page, acks);
    await page.goto("/");
    const dialog = page.getByRole("dialog", { name: TITLE });
    await expect(dialog).toBeVisible();
    await dialog.getByRole("button", { name: "Verstanden" }).focus();
    await page.keyboard.press("Enter");
    await expect(dialog).toBeHidden();
    await expect.poll(() => acks.length).toBe(1);
  });

  test("Screenshots Light/Dark × 1440/390", async ({ browser }, testInfo) => {
    for (const scheme of ["light", "dark"] as const) {
      for (const width of [1440, 390]) {
        const context = await browser.newContext({ storageState: authFiles.admin, colorScheme: scheme, viewport: { width, height: width > 600 ? 1000 : 844 } });
        const page = await context.newPage();
        await withNotice(page, []);
        await page.goto("/");
        await page.evaluate((value) => document.documentElement.setAttribute("data-theme", value), scheme);
        const dialog = page.getByRole("dialog", { name: TITLE });
        await expect(dialog).toBeVisible();
        // Fakten und erste Änderung haben Höhe (kein Zusammenfallen im Scrollbereich)
        await expect(dialog.getByText("Gilt ab")).toBeVisible();
        expect((await dialog.locator(".legal-notice-facts").boundingBox())?.height ?? 0).toBeGreaterThan(40);
        if (width < 600) {
          // Smartphone: Bottom-Sheet, Knöpfe 48 px hoch und über die ganze Breite
          const box = await dialog.getByRole("button", { name: "Verstanden" }).boundingBox();
          expect(Math.round(box?.height ?? 0)).toBe(48);
          // unten angedockt (Unterkante am Bildschirmrand, ein paar Pixel Rundung/Rahmen erlaubt)
          await expect.poll(async () => {
            const sheet = await dialog.boundingBox();
            return Math.abs(Math.round((sheet?.y ?? 0) + (sheet?.height ?? 0)) - 844) <= 4;
          }).toBe(true);
        }
        await page.waitForTimeout(400);
        const file = `subprocessor-notice-${scheme}-${width}.png`;
        await page.screenshot({ path: shotsDir ? `${shotsDir}/${file}` : testInfo.outputPath(file) });
        await context.close();
      }
    }
  });
});
