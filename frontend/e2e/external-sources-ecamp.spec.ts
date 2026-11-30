import { expect, test, type APIRequestContext, type Page } from "@playwright/test";

import { authFiles } from "./auth";

// Externe Quellen (eCamp) nach dem Design «hocX Externe Quellen» (2026-11-29) gegen die
// nachgebaute eCamp-API des E2E-Stacks (CONNECTIONS_FAKE_PROVIDERS, backend
// services/connections/fake_ecamp3.py): leere Seite, Verbinden in Schritten (Weg per Tastatur,
// Anleitung Programmdatei mit fertigen Links, Anmeldung, Lager, Abgleich, Fertig), Karte mit
// Lager-Schalter, Einstellungen und Trennen. Screenshots hell/dunkel bei 1440 und 390 px: je
// Breite ein eigener Durchlauf, weil ein Grössenwechsel die App-Shell (Desktop/Mobil) neu mountet
// und offene Dialoge schliessen würde.
test.use({ storageState: authFiles.admin });

const DIR = "external-sources";
const CAMP_URL = "https://app.ecamp3.ch/camps/a1b2c3d4e5f6/SoLa26";

async function removeConnections(api: APIRequestContext) {
  const response = await api.get("/api/integrations/connections");
  expect(response.ok()).toBeTruthy();
  for (const connection of (await response.json()) as { id: string }[]) {
    await api.delete(`/api/integrations/connections/${connection.id}?keep_markers=false`);
  }
}

async function shoot(page: Page, name: string, width: number) {
  for (const theme of ["light", "dark"] as const) {
    await page.evaluate((value) => document.documentElement.setAttribute("data-theme", value), theme);
    await page.waitForTimeout(150);
    await page.screenshot({ path: `test-results/${DIR}/${name}-${theme}-${width}.png`, fullPage: true });
  }
  await page.evaluate(() => document.documentElement.setAttribute("data-theme", "light"));
  expect.soft(await page.evaluate(() => document.documentElement.scrollWidth), `${name}: Seitenbreite bei ${width} px`).toBeLessThanOrEqual(width);
}

for (const width of [1440, 390]) {
  test(`eCamp-Lager verbinden, Karte, Einstellungen und Trennen (${width} px)`, async ({ page, request }) => {
    test.setTimeout(180_000);
    await page.setViewportSize({ width, height: width > 640 ? 900 : 844 });
    await removeConnections(request);
    const password = `ec-${Math.random().toString(36).slice(2)}-E2e`; // Testpasswort zur Laufzeit (SECURITY-RULES 5.1)

    await page.goto("/tenant-settings/external-sources");
    await page.waitForLoadState("networkidle");
    await expect(page.getByRole("heading", { level: 1, name: "Externe Quellen" })).toBeVisible();
    await expect(page.getByRole("heading", { name: "Noch keine Quelle verbunden" })).toBeVisible();
    await expect(page.getByText("Bald verfügbar")).toHaveCount(0);
    await shoot(page, "01-leer", width);

    // Weg per Tastatur: Pfeil wählt «Programmdatei hochladen», Tab zu «Weiter», Enter
    await page.getByRole("button", { name: "Quelle verbinden" }).click();
    const dialog = page.getByRole("dialog", { name: "eCamp verbinden" });
    await expect(dialog).toBeVisible();
    await shoot(page, "02-weg", width);
    await dialog.getByRole("radio", { name: /Mit eCamp-Anmeldung/ }).focus();
    await page.keyboard.press("ArrowDown");
    await expect(dialog.getByRole("radio", { name: /Programmdatei hochladen/ })).toBeChecked();
    await page.keyboard.press("Tab");
    await page.keyboard.press("Tab");
    await expect(dialog.getByRole("button", { name: "Weiter" })).toBeFocused();
    await page.keyboard.press("Enter");
    await expect(dialog.getByRole("heading", { name: "So speicherst du die Programmdatei" })).toBeVisible();
    await dialog.getByLabel(/^Adresse des Lagers \(optional\)/).fill(CAMP_URL);
    const exportLink = dialog.getByRole("link", { name: /Öffnen/ }).first();
    await expect(exportLink).toHaveAttribute("href", "https://app.ecamp3.ch/api/camps/a1b2c3d4e5f6/activities.jsonhal");
    await expect(exportLink).toHaveAttribute("rel", "noopener noreferrer");
    await shoot(page, "03-programmdatei", width);

    // Zurück zum Weg mit Anmeldung
    await dialog.getByRole("button", { name: "Zurück" }).click();
    await dialog.getByRole("radio", { name: /Mit eCamp-Anmeldung/ }).check();
    await dialog.getByRole("button", { name: "Weiter" }).click();
    await dialog.getByLabel("E-Mail bei eCamp").fill("leitung@ecamp.test");
    await dialog.getByLabel(/^eCamp-Passwort/).fill(password);
    await shoot(page, "04-anmeldung", width);
    await dialog.getByRole("button", { name: "Meine Lager anzeigen" }).click();
    await expect(dialog.getByRole("radio", { name: /SoLa 2026 Test/ })).toBeChecked({ timeout: 30_000 });
    await shoot(page, "05-lager", width);
    await dialog.getByRole("button", { name: "Weiter" }).click();
    await dialog.getByRole("radio", { name: /Passwort in hocX merken/ }).check();
    await expect(dialog.getByRole("button", { name: "Verbinden und abgleichen" })).toBeDisabled();
    await shoot(page, "06-abgleich-merken", width);
    await dialog.getByRole("radio", { name: /Nur einmalig verwenden/ }).check();
    await dialog.getByRole("button", { name: "Verbinden und abgleichen" }).click();
    await expect(dialog.getByText("Neue Aktivitäten")).toBeVisible({ timeout: 60_000 });
    await shoot(page, "07-fertig", width);
    await dialog.getByRole("button", { name: "Fertig" }).click();
    await expect(dialog).toBeHidden();

    // Karte mit Kennzahlen und Lager-Schalter
    const card = page.getByRole("region", { name: "SoLa 2026 Test" });
    await expect(card).toBeVisible();
    await expect(card.getByText("Abgleich per Klick").first()).toBeVisible();
    await shoot(page, "08-verbunden", width);
    const toggle = card.getByRole("switch", { name: "«SoLa 2026 Test» im Abgleich" });
    // Schalter per Tastatur (Leertaste), wie eine Checkbox
    await toggle.focus();
    await page.keyboard.press("Space");
    await expect(card.getByText("Ausgeschaltet – wird beim Abgleich übersprungen")).toBeVisible();
    await expect(toggle).toBeEnabled();
    await toggle.focus();
    await page.keyboard.press("Space");
    await expect(toggle).toBeChecked();

    await card.getByRole("button", { name: "Jetzt abgleichen" }).click();
    await expect(page.getByRole("dialog", { name: "Jetzt abgleichen" })).toBeVisible();
    await shoot(page, "09-abgleich-anmeldung", width);
    await page.keyboard.press("Escape");

    await card.getByRole("button", { name: "Einstellungen" }).click();
    const edit = page.getByRole("dialog", { name: "Verbindung bearbeiten" });
    await edit.getByRole("radio", { name: /Passwort in hocX merken/ }).check();
    await shoot(page, "10-einstellungen", width);
    await edit.getByRole("button", { name: "Abbrechen" }).click();

    // Verlauf der Abgleiche per Tastatur: Einrichtung als erfolgreicher Lauf, Escape schliesst
    const historyButton = card.getByRole("button", { name: "Verlauf der Abgleiche von SoLa 2026 Test" });
    await historyButton.focus();
    await page.keyboard.press("Enter");
    const history = page.getByRole("dialog", { name: "Verlauf: SoLa 2026 Test" });
    await expect(history.getByRole("cell", { name: "Einrichtung" })).toBeVisible();
    await expect(history.getByText("Erfolgreich")).toBeVisible();
    await shoot(page, "10b-verlauf", width);
    await page.keyboard.press("Escape");
    await expect(history).toBeHidden();
    await expect(historyButton).toBeFocused();

    await card.getByRole("button", { name: "Trennen" }).click();
    const remove = page.getByRole("dialog", { name: "Verbindung trennen" });
    await expect(remove.getByRole("radio", { name: /Aktivitäten behalten/ })).toBeChecked();
    await shoot(page, "11-trennen", width);
    await remove.getByRole("radio", { name: /Aktivitäten löschen/ }).check();
    await remove.getByRole("button", { name: "Trennen und löschen" }).click();
    await expect(card).toBeHidden();
    await expect(page.getByRole("heading", { name: "Noch keine Quelle verbunden" })).toBeVisible();
  });
}
