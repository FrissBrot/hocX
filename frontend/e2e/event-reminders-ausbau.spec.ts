import { expect, test } from "@playwright/test";

import { authFiles } from "./auth";

// Erinnerungen an Sitzungen (1.19, Ausbau): Karte unter Einstellungen › Termine mit «An wen», Vorschau
// der Nachricht (Mail-Darstellung im abgeschotteten Rahmen, Knöpfe «Ich komme» / «Ich komme nicht»)
// und dem Hinweis auf die Kanalwahl im Profil. Die Organisation wird am Ende auf «aus» zurückgesetzt.

test.use({ storageState: authFiles.admin });
test.describe.configure({ mode: "serial" });

test("Karte: «An wen» speichern, Vorschau mit Knöpfen, Hinweis auf Benachrichtigungen", async ({ page }) => {
  test.setTimeout(120_000);
  await page.setViewportSize({ width: 1440, height: 900 });
  await page.goto("/tenant-settings/events");
  await expect(page.getByRole("heading", { name: "Erinnerungen an Sitzungen" })).toBeVisible({ timeout: 30_000 });

  const audience = page.getByLabel("An wen");
  await expect(audience).toBeVisible();
  await audience.selectOption("unanswered");
  await page.getByRole("button", { name: "Speichern", exact: true }).last().click();
  await expect(page.getByText("Gespeichert").first()).toBeVisible();

  await page.reload();
  await expect(page.getByLabel("An wen")).toHaveValue("unanswered", { timeout: 30_000 });

  // Vorschau: dieselbe Mail-Darstellung, Knöpfe nur wo der Link erlaubt ist (Beispieltermin: ja)
  const preview = page.getByTestId("event-reminder-preview");
  await expect(preview).toBeVisible({ timeout: 30_000 });
  await expect(preview.getByText(/^Betreff: /)).toBeVisible();
  const frame = page.frameLocator('iframe[title="Vorschau der Erinnerung"]');
  await expect(frame.getByText("Ich komme", { exact: true })).toBeVisible();
  await expect(frame.getByText("Ich komme nicht", { exact: true })).toBeVisible();

  // Kanalwahl bleibt im Profil: Link in der Karte
  await expect(page.getByRole("link", { name: "Benachrichtigungen" }).first()).toHaveAttribute("href", "/profile/notifications");

  // Zurücksetzen
  await page.getByLabel("An wen").selectOption("invited");
  await page.getByRole("button", { name: "Speichern", exact: true }).last().click();
  await expect(page.getByText("Gespeichert").first()).toBeVisible();
});
