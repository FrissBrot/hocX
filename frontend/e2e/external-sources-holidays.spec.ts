import { expect, test, type APIRequestContext, type Page } from "@playwright/test";
import { CONNECTIONS_PATH, openFeedRow } from "./connections-page";

import { authFiles } from "./auth";

// Feiertage & Schulferien (OpenHolidays, hocX 1.9) gegen die nachgebaute API des E2E-Stacks
// (CONNECTIONS_FAKE_PROVIDERS, backend services/connections/holidays/fake.py mit aufgezeichneten
// Antworten): Einrichten mit Vorschlag und Vorschau (Modus per Tastatur), Karte, Terminliste mit
// Kennzeichen und Filter «Ferien & Feiertage», Kalender-Abo-Schalter, Trennen mit Löschen.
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
  test(`Feiertage einrichten, in der Terminliste filtern und trennen (${width} px)`, async ({ page, request }) => {
    test.setTimeout(180_000);
    await page.setViewportSize({ width, height: width > 640 ? 900 : 844 });
    await removeHolidayConnections(request);

    await page.goto("/tenant-settings/external-sources");
    await page.waitForLoadState("networkidle");
    const catalog = page.getByRole("article", { name: "Feiertage & Schulferien" });
    await expect(catalog.getByText("Daten: OpenHolidays API (ODbL)")).toBeVisible();
    await catalog.getByRole("button", { name: "Feiertage & Schulferien verbinden" }).click();

    const dialog = page.getByRole("dialog", { name: "Feiertage & Schulferien einrichten" });
    await expect(dialog).toBeVisible();
    // Kanton wählen: Auswahl per Tastatur. Auslöser ist ein Knopf mit aria-haspopup="listbox" (im
    // Accessibility-Baum «combobox»); Land = erster, Kantone = zweiter Auslöser. Im vollen Lauf haben
    // andere Specs schon Fotos mit Ort hochgeladen, dann schlägt der Dialog Kantone vor (Vorschlag aus
    // den Fotostandorten) - diese zuerst abwählen, damit nur Zürich gewählt ist.
    const regions = dialog.locator("button.mini-menu-trigger").nth(1);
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
    await expect(dialog.getByText(/\d+ Tage/).first()).toBeVisible({ timeout: 30_000 });
    // Modus per Tastatur: Pfeil wechselt zwischen den beiden Karten
    await dialog.getByRole("radio", { name: /Ferien & Feiertage \(nur zur Info\)/ }).focus();
    await page.keyboard.press("ArrowDown");
    await expect(dialog.getByRole("radio", { name: /Als normale Termine/ })).toBeChecked();
    await page.keyboard.press("ArrowUp");
    await expect(dialog.getByRole("radio", { name: /Ferien & Feiertage \(nur zur Info\)/ })).toBeChecked();
    await shoot(page, "01-einrichten", width);
    // OpenHolidays-Anfragen laufen durch einen Token-Bucket (2/s, Burst 10, services/connections/
    // holidays/api.py). Die Vorschauen oben haben ihn geleert; der Import brauchte dann mehr als die
    // 2 s Wartezeit, die pacing.take inline abwartet -> «throttled», HTTP 502 (CI-Lauf 46690001680).
    // Erst nach dem Auffüllen (10 Token / 2 pro s = 5 s) verbinden - so wie ein Mensch, der die
    // Vorschau liest.
    await page.waitForTimeout(5_500);
    await dialog.getByRole("button", { name: "Verbinden und importieren" }).click();
    await expect(dialog).toBeHidden({ timeout: 60_000 });

    const card = page.getByRole("region", { name: /Feiertage Zürich/ });
    await expect(card).toBeVisible();
    await expect(card.getByText("Wöchentlicher Abgleich")).toBeVisible();
    await page.evaluate(() => window.scrollTo(0, 0));
    await shoot(page, "02-karte", width);
    // Karte bleibt nach den Screenshots stehen (kein Neuaufbau der Seite mit leerem Stand)
    await expect(card).toBeVisible();

    // Terminliste: Kennzeichen und eigener Filter
    await page.goto("/events");
    await page.waitForLoadState("networkidle");
    const holidayFilter = page.getByRole("button", { name: /Ferien & Feiertage/ }).first();
    if (width > 640) {
      await holidayFilter.click();
      await expect(page.getByText("Bundesfeiertag").first()).toBeVisible();
      await shoot(page, "03-terminliste", width);
      // Ausblenden per Schalter: der Seitenleisten-Eintrag verschwindet, der Schalter bleibt
      // (die Checkbox liegt unter der Schiene; per Tastatur wie ein Nutzer: Fokus + Leertaste)
      const show = page.getByRole("switch", { name: "Ferien & Feiertage zeigen" });
      await show.focus();
      await page.keyboard.press("Space");
      await expect(show).not.toBeChecked();
      await expect(page.getByText("Bundesfeiertag")).toHaveCount(0);
      await show.focus();
      await page.keyboard.press("Space");
      await expect(show).toBeChecked();
    }

    // Kalender-Abo: Schalter vorhanden (Standard aus)
    await page.goto(CONNECTIONS_PATH);
    await page.waitForLoadState("networkidle");
    const eventsRow = await openFeedRow(page, "events");
    await expect(eventsRow.getByRole("switch", { name: "Ferien & Feiertage mitliefern" })).not.toBeChecked();

    // Trennen und Termine löschen
    await page.goto("/tenant-settings/external-sources");
    await page.waitForLoadState("networkidle");
    // Erst klicken, wenn die Seite geladen ist; ein zu früher Klick (vor der Hydrierung) öffnet keinen Dialog.
    const remove = page.getByRole("dialog", { name: "Verbindung trennen" });
    const disconnect = page.getByRole("region", { name: /Feiertage Zürich/ }).getByRole("button", { name: "Trennen" });
    await expect(async () => {
      if (!(await remove.isVisible())) await disconnect.click();
      await expect(remove).toBeVisible({ timeout: 3_000 });
    }).toPass({ timeout: 30_000 });
    await expect(remove.getByRole("radio", { name: /Termine behalten/ })).toBeChecked();
    await remove.getByRole("radio", { name: /Termine löschen/ }).check();
    await shoot(page, "04-trennen", width);
    await remove.getByRole("button", { name: "Trennen und Termine löschen" }).click();
    await expect(page.getByRole("region", { name: /Feiertage Zürich/ })).toBeHidden();
  });
}
