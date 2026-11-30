import { expect, test, type APIRequestContext, type Page } from "@playwright/test";

import { authFiles } from "./auth";

// Externe Quellen (eCamp) nach dem Design «hocX Externe Quellen» (2026-11-30) gegen die
// nachgebaute eCamp-API des E2E-Stacks (CONNECTIONS_FAKE_PROVIDERS, backend
// services/connections/fake_ecamp3.py): leerer Zustand mit Anbieterliste, «Quelle verbinden» in fünf
// Schritten (Quelle per Tastatur, Programmdatei-Anleitung mit fertigen Links, Anmeldung, Lager,
// Abgleich, Ergebnis), Tabelle «Aktivitäten für Fotos», Seitenleiste per Tastatur mit Lager-Schalter
// und Verlauf, Bearbeiten und Trennen. Screenshots hell/dunkel bei 1440 und 390 px: je Breite ein
// eigener Durchlauf, weil ein Grössenwechsel die App-Shell (Desktop/Mobil) neu mountet.
test.use({ storageState: authFiles.admin });

const DIR = "external-sources";
const CAMP_URL = "https://app.ecamp3.ch/camps/a1b2c3d4e5f6/SoLa26";

async function removeConnections(api: APIRequestContext) {
  const response = await api.get("/api/integrations/connections");
  expect(response.ok()).toBeTruthy();
  for (const connection of (await response.json()) as { id: string }[]) {
    await api.delete(`/api/integrations/connections/${connection.id}?keep_markers=false&keep_events=false`);
  }
}

/** Verlauf der Abgleiche: kommt aus dem Paket «Abgleich-Verlauf» (GET …/runs). Fehlt der Endpunkt im
 * Stack noch (404), liefert der Test Beispieldaten, damit der Block auf den Screenshots steht. */
async function sampleRunsWhenMissing(page: Page) {
  await page.route("**/api/integrations/connections/*/runs*", async (route) => {
    const response = await route.fetch();
    if (response.status() !== 404) return route.fulfill({ response });
    const now = Date.now();
    return route.fulfill({
      json: [
        { id: 2, trigger: "manual", outcome: "ok", error_code: null, sources: 1, created: 0, updated: 0, deleted: 0, unchanged: 6, kept: 0, started_at: null, finished_at: new Date(now - 60_000).toISOString() },
        { id: 1, trigger: "setup", outcome: "ok", error_code: null, sources: 1, created: 6, updated: 0, deleted: 0, unchanged: 0, kept: 0, started_at: null, finished_at: new Date(now - 120_000).toISOString() },
      ],
    });
  });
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
  test(`eCamp-Lager verbinden, Tabelle, Seitenleiste, Bearbeiten und Trennen (${width} px)`, async ({ page, request }) => {
    test.setTimeout(180_000);
    await page.setViewportSize({ width, height: width > 640 ? 900 : 844 });
    await removeConnections(request);
    await sampleRunsWhenMissing(page);
    const password = `ec-${Math.random().toString(36).slice(2)}-E2e`; // Testpasswort zur Laufzeit (SECURITY-RULES 5.1)

    await page.goto("/tenant-settings/external-sources");
    await page.waitForLoadState("networkidle");
    await expect(page.getByRole("heading", { level: 1, name: "Externe Quellen" })).toBeVisible();
    await expect(page.getByRole("heading", { name: "Noch keine Quelle verbunden" })).toBeVisible();
    await expect(page.getByText(/Bald verfügbar|MiData|hitobito|iCal/)).toHaveCount(0);
    await shoot(page, "01-leer", width);

    // Schritt 1 Quelle per Tastatur: Pfeile wechseln die Karte, Tab zu «Weiter», Enter
    await page.getByRole("button", { name: "Quelle verbinden" }).click();
    const start = page.getByRole("dialog", { name: "Quelle verbinden" });
    await expect(start.getByText("Zusammenfassung")).toBeVisible();
    await shoot(page, "02-quelle", width);
    const ecampChoice = start.getByRole("radio", { name: /^eCamp/ });
    await ecampChoice.focus();
    await page.keyboard.press("ArrowDown");
    await expect(start.getByRole("radio", { name: /Feiertage & Schulferien/ })).toBeChecked();
    await page.keyboard.press("ArrowUp");
    await expect(ecampChoice).toBeChecked();
    await page.keyboard.press("Tab");
    await page.keyboard.press("Tab");
    await expect(start.getByRole("button", { name: "Weiter" })).toBeFocused();
    await page.keyboard.press("Enter");
    const dialog = page.getByRole("dialog", { name: "eCamp verbinden" });
    await expect(dialog.getByRole("heading", { name: "Wie kommt hocX an die Daten?" })).toBeVisible();

    // Schritt 2 Zugang: Programmdatei mit Anleitung, dann zurück zur Anmeldung
    await dialog.getByRole("radio", { name: "Programmdatei hochladen" }).click();
    await expect(dialog.getByRole("heading", { name: "So speicherst du die Programmdatei" })).toBeVisible();
    await dialog.getByLabel(/^Adresse des Lagers \(optional\)/).fill(CAMP_URL);
    const exportLink = dialog.getByRole("link", { name: /Öffnen/ }).first();
    await expect(exportLink).toHaveAttribute("href", "https://app.ecamp3.ch/api/camps/a1b2c3d4e5f6/activities.jsonhal");
    await expect(exportLink).toHaveAttribute("rel", "noopener noreferrer");
    await shoot(page, "03-programmdatei", width);
    await dialog.getByRole("radio", { name: "Mit eCamp-Anmeldung" }).click();
    await dialog.getByLabel("E-Mail bei eCamp").fill("leitung@ecamp.test");
    await dialog.getByLabel(/^eCamp-Passwort/).fill(password);
    await shoot(page, "04-zugang", width);

    // Schritt 3 Auswahl, 4 Abgleich, 5 Ergebnis
    await dialog.getByRole("button", { name: "Meine Lager anzeigen" }).click();
    await expect(dialog.getByRole("radio", { name: /SoLa 2026 Test/ })).toBeChecked({ timeout: 30_000 });
    await shoot(page, "05-auswahl", width);
    await dialog.getByRole("button", { name: "Weiter" }).click();
    await dialog.getByRole("radio", { name: /Passwort in hocX merken/ }).check();
    await expect(dialog.getByRole("button", { name: "Verbinden und holen" })).toBeDisabled();
    await shoot(page, "06-abgleich", width);
    await dialog.getByRole("radio", { name: /Nur einmalig verwenden/ }).check();
    await dialog.getByRole("button", { name: "Verbinden und holen" }).click();
    await expect(dialog.getByText("Neue Aktivitäten")).toBeVisible({ timeout: 60_000 });
    await expect(dialog.getByRole("heading", { name: "Erste Einträge" })).toBeVisible();
    await shoot(page, "07-ergebnis", width);
    await dialog.getByRole("button", { name: "Fertig" }).click();
    await expect(dialog).toBeHidden();

    // Tabelle «Aktivitäten für Fotos»
    const table = page.getByRole("region", { name: /^Aktivitäten für Fotos/ });
    await expect(table.getByRole("button", { name: "SoLa 2026 Test", exact: true })).toBeVisible();
    await expect(table.getByText("Aktiv", { exact: true })).toBeVisible();
    await shoot(page, "08-tabelle", width);

    // Seitenleiste per Tastatur: Name fokussieren, Enter, Lager-Schalter mit Leertaste, Escape
    const nameButton = table.getByRole("button", { name: "SoLa 2026 Test", exact: true });
    await nameButton.focus();
    await page.keyboard.press("Enter");
    const drawer = page.getByRole("dialog", { name: "SoLa 2026 Test", exact: true });
    await expect(drawer.getByRole("heading", { name: "Lager in dieser Verbindung" })).toBeVisible();
    await expect(drawer.getByRole("heading", { name: "Verlauf" })).toBeVisible();
    await expect(drawer.getByText("Einrichtung")).toBeVisible();
    const toggle = drawer.getByRole("switch", { name: "«SoLa 2026 Test» im Abgleich" });
    await toggle.focus();
    await page.keyboard.press("Space");
    await expect(drawer.getByText("Ausgeschaltet – wird beim Abgleich übersprungen")).toBeVisible();
    await toggle.focus();
    await page.keyboard.press("Space");
    await expect(toggle).toBeChecked();
    await shoot(page, "09-seitenleiste", width);
    await page.keyboard.press("Escape");
    await expect(drawer).toBeHidden();
    await expect(nameButton).toBeFocused();

    // Jetzt abgleichen (nur einmalig) fragt nach der Anmeldung
    await table.getByRole("button", { name: "SoLa 2026 Test jetzt abgleichen" }).click();
    await expect(page.getByRole("dialog", { name: "Jetzt abgleichen" })).toBeVisible();
    await shoot(page, "10-abgleich-anmeldung", width);
    await page.keyboard.press("Escape");

    // Bearbeiten: Zugang · Auswahl · Abgleich
    await nameButton.click();
    await drawer.getByRole("button", { name: "Bearbeiten" }).click();
    const edit = page.getByRole("dialog", { name: "Verbindung bearbeiten" });
    await expect(edit.getByRole("heading", { name: "Aktuell" })).toBeVisible();
    await edit.getByRole("radio", { name: /Passwort in hocX merken/ }).check();
    await shoot(page, "11-bearbeiten", width);
    await edit.getByRole("button", { name: "Abbrechen" }).click();

    // Trennen aus der Seitenleiste
    await nameButton.click();
    await drawer.getByRole("button", { name: "Trennen" }).click();
    const remove = page.getByRole("dialog", { name: "«SoLa 2026 Test» trennen?" });
    await expect(remove.getByRole("radio", { name: /Aktivitäten behalten/ })).toBeChecked();
    await shoot(page, "12-trennen", width);
    await remove.getByRole("radio", { name: /Aktivitäten löschen/ }).check();
    await remove.getByRole("button", { name: "Trennen und löschen" }).click();
    await expect(table).toBeHidden();
    await expect(page.getByRole("heading", { name: "Noch keine Quelle verbunden" })).toBeVisible();
  });
}
