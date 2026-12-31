import { expect, test } from "@playwright/test";

import { authFiles } from "./auth";

// Vorgaben je Terminart (1.19): Abschnitt unter Einstellungen › Termine mit Tabelle der Terminarten, Dialog
// mit Farbe, Anwesenheit und Erinnerungs-Übersteuerung, Auflösung Termin > Vorlage/Terminart > Organisation.
// Desktop (1440) und Handy (390); die Terminart «E2E-Terminart» wird angelegt und am Ende zurückgesetzt.

test.use({ storageState: authFiles.admin });
test.describe.configure({ mode: "serial" });

const TAG = "E2E-Terminart";

for (const width of [1440, 390] as const) {
  test(`Terminart-Vorgaben bearbeiten (${width} px)`, async ({ page }, testInfo) => {
    test.setTimeout(180_000);
    await page.setViewportSize({ width, height: width === 390 ? 844 : 900 });
    expect((await page.request.patch("/api/tag-config", { data: { [TAG]: { reminder: null, attendance: false } } })).ok()).toBe(true);
    await page.goto("/tenant-settings/events");
    const section = page.locator("#event-tags");
    await expect(section.getByRole("heading", { name: "Vorgaben je Terminart" })).toBeVisible({ timeout: 30_000 });
    await expect(section.getByText("Die Sitzungsvorlage seines Protokolls, sonst die Terminart (diese Seite)")).toBeVisible();
    await expect(section.getByText(TAG, { exact: true })).toBeVisible();
    await section.scrollIntoViewIfNeeded();
    await section.screenshot({ path: testInfo.outputPath(`event-tags-${width}-list.png`) });

    await section.getByRole("button", { name: `Terminart «${TAG}» bearbeiten` }).click();
    const dialog = page.getByRole("dialog", { name: `Terminart «${TAG}»` });
    await expect(dialog).toBeVisible();
    await expect(dialog.getByText(/Ohne eigene Zeitpunkte gilt die Vorgabe der Organisation/)).toBeVisible();

    await dialog.getByRole("button", { name: "#8B5CF6" }).click();
    await dialog.getByText("Anwesenheit erfassen", { exact: true }).click();
    await dialog.getByLabel("Erinnerungen dieser Terminart").selectOption("own");
    await dialog.getByRole("button", { name: "Zeitpunkt hinzufügen" }).click();
    await dialog.getByRole("combobox", { name: /^Tage vorher/ }).selectOption("7");
    await dialog.getByRole("button", { name: "Hinzufügen", exact: true }).click();
    await page.screenshot({ path: testInfo.outputPath(`event-tags-${width}-dialog.png`) });
    await dialog.getByRole("button", { name: "Speichern", exact: true }).click();
    await expect(page.getByText("Gespeichert").first()).toBeVisible();

    await page.reload();
    const row = page.locator("#event-tags tr", { hasText: TAG });
    await expect(row.getByText("7 Tage vorher, 2 Tage vorher")).toBeVisible({ timeout: 30_000 });
    await expect(row.getByText("Erfassen")).toBeVisible();

    // Zurück zur Vorgabe der Organisation
    const again = page.getByRole("dialog", { name: `Terminart «${TAG}»` });
    // nach dem Neuladen kann der erste Klick vor der Hydration verpuffen
    await expect(async () => {
      if (!(await again.isVisible())) await row.getByRole("button", { name: `Terminart «${TAG}» bearbeiten` }).click();
      await expect(again).toBeVisible({ timeout: 2_000 });
    }).toPass({ timeout: 30_000 });
    await again.getByLabel("Erinnerungen dieser Terminart").selectOption("org");
    await again.getByRole("button", { name: "Speichern", exact: true }).click();
    await expect(page.getByText("Gespeichert").first()).toBeVisible();
    await expect(page.locator("#event-tags tr", { hasText: TAG }).getByText("Wie die Organisation")).toBeVisible();

    // Aufräumen: leerer Eintrag entfernt die Terminart (ohne Termine verschwindet sie aus der Liste)
    expect((await page.request.patch("/api/tag-config", { data: { [TAG]: {} } })).ok()).toBe(true);
  });
}
