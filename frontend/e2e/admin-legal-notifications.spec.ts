import AxeBuilder from "@axe-core/playwright";
import { test, expect, type Page } from "@playwright/test";
import { authFiles } from "./auth";

// Plattform-Admin › Rechtliches und › Benachrichtigungen & E-Mail nach dem Design vom 2026-11-29:
// Reiter per Tastatur (Pfeile, URL), Kennzahl-Kacheln als Links, Dialog mit Fokus zurück, axe je Reiter.
// Nur lesend: Änderungen verlangen eine Passkey-Bestätigung (eigene Tests in admin-passkey.spec.ts).

async function open(page: Page, path: string) {
  const response = await page.goto(path).catch(() => page.goto(path));
  expect(response?.status(), path).toBeLessThan(400);
  await expect(page.locator("main#main-content")).toBeVisible();
  await expect(page.getByText(/Application error|MISSING_MESSAGE/)).toHaveCount(0);
}

async function expectNoAxeViolations(page: Page, label: string) {
  await page.waitForLoadState("networkidle").catch(() => undefined);
  const result = await new AxeBuilder({ page })
    .withTags(["wcag2a", "wcag2aa", "wcag21a", "wcag21aa"])
    // wie admin-console.spec.ts: breite Tabellen scrollen in .table-shell, Zeilen haben fokussierbare Knöpfe
    .disableRules(["scrollable-region-focusable"])
    .analyze();
  expect(result.violations.map((violation) => `${label}: ${violation.id} – ${violation.nodes[0]?.target.join(" ")}`)).toEqual([]);
}

test.describe("Admin: Rechtliches und Benachrichtigungen", () => {
  test.use({ storageState: authFiles.platformAdmin });
  test.setTimeout(240_000);

  test("Rechtliches: Reiter per Tastatur, Entwurf-Dialog mit Fokus zurück", async ({ page }) => {
    await open(page, "/admin/legal");
    await expect(page.getByRole("heading", { level: 1, name: "Rechtliches" })).toBeVisible();
    await expectNoAxeViolations(page, "avv");

    const avvTab = page.getByRole("tab", { name: /Auftragsbearbeitungsvertrag/ });
    await avvTab.focus();
    await page.keyboard.press("ArrowRight");
    await expect(page).toHaveURL(/\/admin\/legal\?tab=sub$/);
    await expect(page.getByRole("tab", { name: /Beigezogene Dienstleister/ })).toBeFocused();
    await expect(page.getByRole("heading", { name: "Öffentliche Liste" })).toBeVisible();
    await expectNoAxeViolations(page, "sub");

    // Neu laden: Reiter bleibt (URL)
    await page.reload();
    await expect(page.getByRole("tab", { name: /Beigezogene Dienstleister/ })).toHaveAttribute("aria-selected", "true");

    await page.getByRole("tab", { name: /Auftragsbearbeitungsvertrag/ }).click();
    const newDraft = page.getByRole("button", { name: "Neuer Entwurf" });
    await newDraft.focus();
    await page.keyboard.press("Enter");
    const dialog = page.getByRole("dialog", { name: "Neuer Entwurf" });
    await expect(dialog).toBeVisible();
    await expect(dialog.getByLabel(/^Version/)).toBeFocused();
    // Escape löst in Formular-Dialogen den Speichern-Knopf aus (Modal-Vertrag, data-modal-save) -
    // schliessen über «Abbrechen» per Tastatur
    await dialog.getByRole("button", { name: "Abbrechen" }).focus();
    await page.keyboard.press("Enter");
    await expect(dialog).toBeHidden();
    await expect(newDraft).toBeFocused();
  });

  test("Benachrichtigungen: Kacheln führen zum Reiter, Reiter per Tastatur, Verlauf", async ({ page }) => {
    await open(page, "/admin/settings/notifications");
    await expect(page.getByRole("heading", { level: 1, name: "Benachrichtigungen & E-Mail" })).toBeVisible();
    const kpis = page.getByRole("region", { name: "Zustand der Kanäle" });
    await expect(kpis.getByRole("link")).toHaveCount(3);
    await expect(page.getByRole("switch", { name: "Benachrichtigungen aktiv" })).toBeVisible();
    await expectNoAxeViolations(page, "ntfy");

    await kpis.getByRole("link", { name: /E-Mail \(SMTP\)/ }).click();
    await expect(page).toHaveURL(/tab=email/);
    await expect(page.getByRole("switch", { name: "E-Mail-Versand aktiv" })).toBeVisible();
    await expect(page.getByRole("radiogroup", { name: "Verschlüsselung" })).toBeVisible();
    await expectNoAxeViolations(page, "email");

    const emailTab = page.getByRole("tab", { name: /E-Mail \(SMTP\)/ });
    await emailTab.focus();
    await page.keyboard.press("ArrowRight");
    await expect(page).toHaveURL(/tab=log/);
    await expect(page.getByRole("heading", { name: "Verschickte Alarme" })).toBeVisible();
    await expectNoAxeViolations(page, "log");

    await page.keyboard.press("ArrowLeft");
    await page.keyboard.press("ArrowLeft");
    await expect(page).toHaveURL(/tab=status/);
    await expect(page.getByRole("heading", { name: "Statusendpunkt" })).toBeVisible();
    await expect(page.getByRole("heading", { name: "In Uptime Kuma einrichten" })).toBeVisible();
    await expectNoAxeViolations(page, "status");
  });
});
