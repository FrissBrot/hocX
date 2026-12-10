import { expect, test, type APIRequestContext, type Page } from "@playwright/test";
import { CONNECTIONS_PATH, openFeedRow } from "./connections-page";

import { authFiles } from "./auth";

// Feiertage & Schulferien (OpenHolidays, hocX 1.9; Design 2026-11-30) gegen die nachgebaute API des
// E2E-Stacks (CONNECTIONS_FAKE_PROVIDERS, backend services/connections/holidays/fake.py mit
// aufgezeichneten Antworten): «Quelle verbinden» in fünf Schritten mit Zusammenfassung und Vorschau
// (Modus per Tastatur), Tabelle «Termine», Seitenleiste mit nächsten Einträgen, Terminliste mit
// Filter «Ferien & Feiertage», Kalender-Abo-Schalter, Bearbeiten und Trennen mit Löschen.
// Screenshots hell/dunkel bei 1440 und 390 px (je Breite ein Durchlauf).
test.use({ storageState: authFiles.admin });

const DIR = "external-sources-holidays";

async function removeHolidayConnections(api: APIRequestContext) {
  const response = await api.get("/api/integrations/connections");
  expect(response.ok()).toBeTruthy();
  for (const connection of (await response.json()) as { id: string; provider: string }[]) {
    if (connection.provider === "openholidays") await api.delete(`/api/integrations/connections/${connection.id}?keep_events=false`);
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
  test(`Feiertage einrichten, Seitenleiste, Terminliste, Bearbeiten und Trennen (${width} px)`, async ({ page, request }) => {
    test.setTimeout(180_000);
    await page.setViewportSize({ width, height: width > 640 ? 900 : 844 });
    await removeHolidayConnections(request);

    await page.goto("/tenant-settings/external-sources");
    await page.waitForLoadState("networkidle");
    await page.getByRole("button", { name: "Quelle verbinden" }).click();
    const start = page.getByRole("dialog", { name: "Quelle verbinden" });
    await start.getByRole("radio", { name: /Feiertage & Schulferien/ }).check();
    await start.getByRole("button", { name: "Weiter" }).click();

    // Schritt 2 Zugang: Land, keine Anmeldung
    const dialog = page.getByRole("dialog", { name: "Feiertage & Schulferien verbinden" });
    await expect(dialog.getByText("Keine – öffentliche Daten der OpenHolidays API (ODbL).")).toBeVisible();
    const next = dialog.getByRole("button", { name: "Weiter" });
    await expect(next).toBeEnabled({ timeout: 30_000 });
    await shoot(page, "01-zugang", width);
    await next.click();

    // Schritt 3 Auswahl: Kanton per Tastatur. Auslöser ist ein Knopf mit aria-haspopup="listbox".
    // Im vollen Lauf haben andere Specs schon Fotos mit Ort hochgeladen, dann schlägt der Dialog
    // Kantone vor (Vorschlag aus den Fotostandorten) - diese zuerst abwählen, damit nur Zürich gewählt ist.
    const regions = dialog.locator("button.mini-menu-trigger").first();
    await expect(regions).toBeEnabled({ timeout: 30_000 });
    await regions.click();
    const regionList = page.locator('[role="listbox"][aria-multiselectable="true"]');
    await expect(regionList.getByRole("option").first()).toBeVisible();
    const suggested = regionList.getByRole("option", { selected: true });
    if ((await suggested.count()) > 0) {
      while ((await suggested.count()) > 0) await suggested.first().click();
      await page.locator('.assignee-popover-portal input[role="combobox"]').focus();
    }
    await page.keyboard.type("Zürich");
    await page.keyboard.press("Enter");
    await page.keyboard.press("Escape");
    await expect(dialog.locator("button.mini-menu-trigger", { hasText: "Zürich" })).toBeVisible();
    // Standard 1.13: Feiertage an, Schulferien aus; Schulferien per Tastatur zuschalten
    await expect(dialog.getByRole("switch", { name: "Feiertage", exact: true })).toBeChecked();
    const school = dialog.getByRole("switch", { name: "Schulferien", exact: true });
    await expect(school).not.toBeChecked();
    await school.focus();
    await page.keyboard.press("Space");
    await expect(school).toBeChecked();
    await expect(dialog.getByText("Für Schulferien braucht es mindestens einen Kanton.")).toHaveCount(0);
    await shoot(page, "02-auswahl", width);
    await next.click();

    // Schritt 4 Abgleich: Modus per Tastatur, Pfeil wechselt zwischen den beiden Karten
    await expect(dialog.getByText(/^ZH · Feiertage, Schulferien/)).toBeVisible();
    await dialog.getByRole("radio", { name: /Ferien & Feiertage \(nur zur Info\)/ }).focus();
    await page.keyboard.press("ArrowDown");
    await expect(dialog.getByRole("radio", { name: /Als normale Termine/ })).toBeChecked();
    await page.keyboard.press("ArrowUp");
    await expect(dialog.getByRole("radio", { name: /Ferien & Feiertage \(nur zur Info\)/ })).toBeChecked();
    await shoot(page, "03-abgleich", width);
    const preview = dialog.getByRole("button", { name: "Vorschau" });
    await expect(preview).toBeEnabled({ timeout: 30_000 });
    await preview.click();

    // Schritt 5 Vorschau
    await expect(dialog.getByText(/\d+ Tage/).first()).toBeVisible({ timeout: 30_000 });
    await expect(dialog.getByRole("heading", { name: "Erste Einträge" })).toBeVisible();
    await shoot(page, "04-vorschau", width);
    // OpenHolidays-Anfragen laufen durch einen Token-Bucket (2/s, Burst 10, services/connections/
    // holidays/api.py). Die Vorschauen haben ihn geleert; der Import brauchte dann mehr als die
    // 2 s Wartezeit, die pacing.take inline abwartet -> «throttled», HTTP 502 (CI-Lauf 46690001680).
    // Erst nach dem Auffüllen (10 Token / 2 pro s = 5 s) verbinden.
    await page.waitForTimeout(5_500);
    await dialog.getByRole("button", { name: "Verbinden und importieren" }).click();
    await expect(dialog).toBeHidden({ timeout: 60_000 });

    // Tabelle «Termine» und Seitenleiste mit nächsten Einträgen
    const table = page.getByRole("region", { name: /^Termine/ });
    const nameButton = table.getByRole("button", { name: "Feiertage Zürich", exact: true });
    await expect(nameButton).toBeVisible();
    await page.evaluate(() => window.scrollTo(0, 0));
    await shoot(page, "05-tabelle", width);
    await nameButton.focus();
    await page.keyboard.press("Enter");
    const drawer = page.getByRole("dialog", { name: "Feiertage Zürich", exact: true });
    await expect(drawer.getByRole("heading", { name: "Nächste Einträge" })).toBeVisible();
    await expect(drawer.getByText("Daten: OpenHolidays API (ODbL)", { exact: false })).toBeVisible();
    await expect(drawer.locator(".external-sources-mini-table tbody tr").first()).toBeVisible();
    await shoot(page, "06-seitenleiste", width);
    await drawer.getByRole("button", { name: "Bearbeiten" }).click();
    const edit = page.getByRole("dialog", { name: "Verbindung bearbeiten" });
    await expect(edit.getByRole("heading", { name: "Aktuell" })).toBeVisible();
    await expect(edit.getByRole("button", { name: "Speichern und abgleichen" })).toBeEnabled({ timeout: 30_000 });
    await shoot(page, "07-bearbeiten", width);
    await edit.getByRole("button", { name: "Abbrechen" }).click();

    // Terminliste: Kennzeichen und eigener Filter
    await page.goto("/events");
    await page.waitForLoadState("networkidle");
    const holidayFilter = page.getByRole("button", { name: /Ferien & Feiertage/ }).first();
    if (width > 640) {
      await holidayFilter.click();
      await expect(page.getByText("Bundesfeiertag").first()).toBeVisible();
      await shoot(page, "08-terminliste", width);
      // Ausblenden per Schalter (per Tastatur wie ein Nutzer: Fokus + Leertaste)
      const show = page.getByRole("switch", { name: "Ferien & Feiertage", exact: true });
      await show.focus();
      await page.keyboard.press("Space");
      await expect(show).not.toBeChecked();
      await expect(page.getByText("Bundesfeiertag")).toHaveCount(0);
      await show.focus();
      await page.keyboard.press("Space");
      await expect(show).toBeChecked();
    }

    // Kalender-Abo: Schalter vorhanden (Standard aus). Auf dem Smartphone ist das Kalender-Abo seit
    // 1.11 ein eigener Assistent (profile-mobile.spec.ts), dort ohne diese Zeile
    if (width > 600) {
      await page.goto(CONNECTIONS_PATH);
      await page.waitForLoadState("networkidle");
      const eventsRow = await openFeedRow(page, "events");
      await expect(eventsRow.getByRole("switch", { name: "Ferien & Feiertage mitliefern" })).not.toBeChecked();
    }

    // Trennen und Termine löschen
    await page.goto("/tenant-settings/external-sources");
    // Smartphone: die App-Shell mountet nach dem Laden einmal um (Desktop → Mobil); ein Klick davor
    // landete auf der Leiste unten («Mehr») statt auf dem Namen
    await page.waitForLoadState("networkidle").catch(() => undefined);
    const drawerAgain = page.getByRole("dialog", { name: "Feiertage Zürich", exact: true });
    await expect(async () => {
      if (await page.getByRole("button", { name: "Mehr", pressed: true }).count()) await page.keyboard.press("Escape");
      await page.getByRole("region", { name: /^Termine/ }).getByRole("button", { name: "Feiertage Zürich", exact: true }).click();
      await expect(drawerAgain).toBeVisible({ timeout: 5_000 });
    }).toPass({ timeout: 30_000 });
    await drawerAgain.getByRole("button", { name: "Trennen" }).click();
    const remove = page.getByRole("dialog", { name: /trennen\?$/ });
    await expect(remove.getByRole("radio", { name: /Termine behalten/ })).toBeChecked();
    await remove.getByRole("radio", { name: /Termine löschen/ }).check();
    await shoot(page, "09-trennen", width);
    await remove.getByRole("button", { name: "Trennen und Termine löschen" }).click();
    await expect(page.getByRole("region", { name: /^Termine/ })).toBeHidden();
  });
}
