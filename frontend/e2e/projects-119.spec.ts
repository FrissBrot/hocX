import { expect, type APIRequestContext, type Page, type TestInfo } from "@playwright/test";

import { isolatedTest } from "./isolated-tenant";

// Projekte (1.19 P2/P4, Briefs 63-66, 69): Liste, «Neues Projekt», Projektakte mit Ampel und Reitern,
// «Bestehende zuordnen», Abschliessen mit Prüfliste und Wiederöffnen mit Begründung. Eigener Mandant mit Feature
// «projects» (nur Katalog, kein Backfill). Screenshots hell/dunkel, 1440 und 390 px im Testergebnis.
const test = isolatedTest("isolated-projects", { features: ["projects"] });

const suffix = `${Date.now()}`;
const title = `E2E Sommerlager ${suffix}`;
const eventTitle = `E2E Vorweekend ${suffix}`;

async function json(api: APIRequestContext, path: string, data: unknown) {
  const response = await api.post(path, { data });
  expect(response.ok(), `POST ${path}: ${await response.text()}`).toBeTruthy();
  return response.json();
}

async function screenshots(page: Page, testInfo: TestInfo, name: string) {
  await page.screenshot({ path: testInfo.outputPath(`${name}-1440.png`), fullPage: true });
  await page.evaluate(() => { document.documentElement.dataset.theme = "dark"; });
  await page.screenshot({ path: testInfo.outputPath(`${name}-1440-dark.png`), fullPage: true });
  await page.setViewportSize({ width: 390, height: 844 });
  await page.screenshot({ path: testInfo.outputPath(`${name}-390-dark.png`), fullPage: true });
  await page.evaluate(() => { document.documentElement.dataset.theme = "light"; });
  await page.screenshot({ path: testInfo.outputPath(`${name}-390.png`), fullPage: true });
  await page.setViewportSize({ width: 1440, height: 1000 });
}

test.describe("Projekte 1.19", () => {
  let api: APIRequestContext;
  let eventId = "";

  test.beforeAll(async ({ tenant }) => {
    api = await tenant.api("admin");
    const nextWeek = new Date(Date.now() + 7 * 86_400_000).toISOString().slice(0, 10);
    eventId = (await json(api, "/api/events", { event_date: nextWeek, title: eventTitle })).id;
  });

  test("anlegen, zuordnen, Übersicht, abschliessen und wiederöffnen", async ({ page }, testInfo) => {
    await page.setViewportSize({ width: 1440, height: 1000 });
    await page.goto("/projects");
    // Navigation: eigene Gruppe mit «Projekte» bzw. «Anlässe»
    await expect(page.getByRole("heading", { level: 1 })).toHaveText(/Projekte|Anlässe/);
    await screenshots(page, testInfo, "liste-leer");

    // Anlegen per Tastatur bis zum Speichern
    await page.locator(".projects-new").click();
    const dialog = page.getByRole("dialog");
    await dialog.getByRole("radio", { name: /Lager/ }).click();
    await dialog.getByRole("button", { name: "Weiter" }).click();
    await dialog.getByLabel("Titel", { exact: true }).fill(title);
    await dialog.getByLabel("Ort", { exact: true }).fill("Zeltplatz Muster");
    await screenshots(page, testInfo, "dialog-neu");
    await dialog.getByRole("button", { name: /anlegen/ }).click();
    await expect(page).toHaveURL(/\/projects\/[0-9a-f-]{36}/);
    await expect(page.getByRole("heading", { level: 1, name: title })).toBeVisible();
    await expect(page.getByText("Noch nichts zugeordnet")).toBeVisible();

    // Reiter «Termine»: bestehenden Termin zuordnen
    await page.getByRole("tab", { name: /Termine/ }).click();
    await page.getByRole("button", { name: "Bestehende zuordnen" }).first().click();
    const picker = page.getByRole("dialog");
    await picker.getByRole("textbox").fill("Vorweekend");
    await picker.getByRole("checkbox", { name: new RegExp(eventTitle) }).check();
    await picker.getByRole("button", { name: /1 zuordnen/ }).click();
    await expect(page.getByRole("link", { name: eventTitle })).toBeVisible();
    await screenshots(page, testInfo, "reiter-termine");

    // Übersicht zeigt den nächsten Termin
    await page.getByRole("tab", { name: /Übersicht/ }).click();
    await expect(page.getByRole("link", { name: eventTitle })).toBeVisible();
    await screenshots(page, testInfo, "uebersicht");

    // Abschliessen mit Prüfliste
    await page.getByRole("button", { name: "Weitere Aktionen" }).click();
    await page.getByRole("menuitem", { name: "Abschliessen" }).click();
    const close = page.getByRole("dialog", { name: "Projekt abschliessen" });
    await expect(close.getByText("Keine offenen Pendenzen")).toBeVisible();
    await screenshots(page, testInfo, "abschliessen");
    await close.getByRole("button", { name: "Projekt abschliessen" }).click();
    await expect(page.getByText(/Abgeschlossen am/)).toBeVisible();
    await expect(page.getByRole("button", { name: "Bearbeiten" })).toHaveCount(0);

    // Wiederöffnen verlangt eine Begründung
    await page.getByRole("button", { name: "Wiederöffnen" }).click();
    const reopen = page.getByRole("dialog", { name: "Projekt wiederöffnen" });
    await reopen.getByRole("textbox").fill("Nachtrag Abrechnung");
    await reopen.getByRole("button", { name: "Wiederöffnen" }).click();
    await expect(page.getByRole("button", { name: "Bearbeiten" })).toBeVisible();

    // Verlauf nennt Abschluss und Zuordnung
    await page.getByRole("tab", { name: /Verlauf/ }).click();
    await expect(page.getByText("Wiedereröffnet")).toBeVisible();
    await expect(page.getByText(/Termin zugeordnet/)).toBeVisible();

    // Feld «Projekt» im Termin-Dialog zeigt das Projekt (Brief 67)
    await page.goto(`/events?event=${eventId}`);
    await expect(page.getByRole("dialog").getByText(new RegExp(`PR-\\d+ · ${title}`))).toBeVisible();
    await screenshots(page, testInfo, "termin-feld-projekt");

    // Liste: Projekt erscheint mit Status
    await page.goto("/projects");
    await expect(page.getByRole("link", { name: title }).first()).toBeVisible();
    await screenshots(page, testInfo, "liste");
  });

  test("Meilenstein markieren und Notiz im Verlauf (Briefs 65/66)", async ({ page }, testInfo) => {
    const project = await json(api, "/api/projects", { title: `E2E Akte ${suffix}` });
    const todo = await json(api, "/api/todos", { task: `E2E Lagerhaus ${suffix}` });
    const linked = await api.post(`/api/projects/${project.id}/links`, { data: { kind: "todo", item_id: todo.id } });
    expect(linked.ok(), await linked.text()).toBeTruthy();

    for (const width of [1440, 390]) {
      await page.setViewportSize({ width, height: width === 390 ? 844 : 1000 });
      await page.goto(`/projects/${project.id}`);
      await page.getByRole("tab", { name: /Pendenzen/ }).click();
      const todosTab = page.locator(".project-links");
      await expect(todosTab.getByRole("link", { name: `E2E Lagerhaus ${suffix}` })).toBeVisible();
      if (width === 1440) {
        await todosTab.getByRole("button", { name: `Aktionen für E2E Lagerhaus ${suffix}` }).click();
        await page.getByRole("menuitem", { name: "Als Meilenstein markieren" }).click();
      }
      await expect(todosTab.getByRole("heading", { level: 3, name: "Meilensteine" })).toBeVisible();
      await page.getByRole("tab", { name: /Übersicht/ }).click();
      await expect(page.getByRole("region", { name: "Meilensteine" }).getByRole("link", { name: `E2E Lagerhaus ${suffix}` })).toBeVisible();

      // Verlauf: Notiz hinzufügen (Tastatur: Feld füllen, Knopf mit Enter)
      await page.getByRole("tab", { name: /Verlauf/ }).click();
      const note = `Telefon Lagerhaus ${width}`;
      await page.getByRole("textbox", { name: "Notiz" }).fill(note);
      await page.getByRole("button", { name: "Notiz hinzufügen" }).focus();
      await page.keyboard.press("Enter");
      await expect(page.getByText(note)).toBeVisible();
      await page.getByRole("tab", { name: /^Änderungen/ }).click();
      await expect(page.getByText(note)).toHaveCount(0);
      await page.getByRole("tab", { name: /^Notizen/ }).click();
      await expect(page.getByText(note)).toBeVisible();
      await screenshots(page, testInfo, `verlauf-notizen-${width}`);
    }
  });

  test("Projektarten: umbenennen, Reiter abwählen, deaktivieren", async ({ page }, testInfo) => {
    await page.setViewportSize({ width: 1440, height: 1000 });
    await page.goto("/projects/settings");
    await expect(page.getByRole("heading", { level: 1, name: "Projektarten" })).toBeVisible();
    await page.getByRole("button", { name: "Internes Projekt", exact: true }).click();
    const dialog = page.getByRole("dialog");
    await dialog.getByRole("textbox", { name: /^Name/ }).fill(`E2E Intern ${suffix}`);
    await dialog.getByRole("checkbox", { name: "Fotos" }).uncheck();
    await screenshots(page, testInfo, "projektart-bearbeiten");
    await dialog.getByRole("button", { name: "Speichern" }).click();
    await expect(page.getByRole("button", { name: `E2E Intern ${suffix}`, exact: true })).toBeVisible();
    await page.getByRole("button", { name: `Aktionen für E2E Intern ${suffix}` }).click();
    await page.getByRole("menuitem", { name: "Deaktivieren" }).click();
    await expect(page.getByRole("switch", { name: `«E2E Intern ${suffix}» aktiv` })).not.toBeChecked();
    await screenshots(page, testInfo, "projektarten");
  });
});
