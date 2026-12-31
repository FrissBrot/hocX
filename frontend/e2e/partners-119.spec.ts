import { expect, APIRequestContext, Page, TestInfo } from "@playwright/test";
import { isolatedTest } from "./isolated-tenant";

// Geschäftspartner (1.19, Briefs 51-55): Liste, Neu mit Dubletten-Hinweis, Detailseite, Mahnsperre,
// Zahler-Zuordnung (Partner ↔ Mitglied), Personenseite «Rechnungen gehen an» und Kundenakte (Brief 71).
// Desktop und 390 px.
// Eigener Mandant mit den Features Geschäftspartner und Rechnungen (beim Demo-Mandanten nicht gebucht).
const test = isolatedTest("isolated-partners", { features: ["business_partners", "invoicing"] });

const suffix = `${Date.now()}`;
const firm = `E2E Holzbau ${suffix} AG`;
const parents = `E2E Familie ${suffix}`;
const child = `E2E Kind ${suffix}`;

async function json(api: APIRequestContext, method: "post" | "put", path: string, data: unknown) {
  const response = await api[method](path, { data });
  expect(response.ok(), `${method.toUpperCase()} ${path}: ${await response.text()}`).toBeTruthy();
  return response.json();
}

async function screenshots(page: Page, testInfo: TestInfo, name: string) {
  await page.screenshot({ path: testInfo.outputPath(`${name}-1440.png`) });
  await page.evaluate(() => { document.documentElement.dataset.theme = "dark"; });
  await page.screenshot({ path: testInfo.outputPath(`${name}-1440-dark.png`) });
  await page.setViewportSize({ width: 390, height: 844 });
  await page.screenshot({ path: testInfo.outputPath(`${name}-390-dark.png`) });
  await page.evaluate(() => { document.documentElement.dataset.theme = "light"; });
  await page.screenshot({ path: testInfo.outputPath(`${name}-390.png`) });
  await page.setViewportSize({ width: 1440, height: 1000 });
}

test.describe("Geschäftspartner", () => {
  let api: APIRequestContext;
  let childId = "";
  let parentsId = "";

  test.beforeAll(async ({ tenant }) => {
    api = await tenant.api("admin");
    childId = (await json(api, "post", "/api/participants", { display_name: child, email: `e2e-gp-kind-${suffix}@example.invalid` })).id;
    // Privatperson ohne Adresse: kein Kontaktdaten-Recht nötig
    parentsId = (await json(api, "post", "/api/partners", { kind: "person", first_name: "E2E Familie", last_name: suffix, roles: ["debtor"] })).id;
  });

  test.afterAll(async () => {
    if (!api) return;
    const links = await (await api.get(`/api/finance/payers?member_id=${childId}`)).json().catch(() => ({ items: [] }));
    for (const link of links.items ?? []) {
      if (link.status === "confirmed") await api.post(`/api/finance/payers/${link.id}/end`, { data: {} }).catch(() => {});
    }
    const list = await (await api.get(`/api/partners?status=all&q=${suffix}`)).json().catch(() => ({ items: [] }));
    for (const item of list.items ?? []) await api.delete(`/api/partners/${item.id}`).catch(() => {});
    if (childId) await api.delete(`/api/participants/${childId}`).catch(() => {});
  });

  test("anlegen mit Dubletten-Hinweis, Detailseite und Mahnsperre", async ({ page }, testInfo) => {
    await page.setViewportSize({ width: 1440, height: 1000 });
    await page.goto("/partners", { timeout: 30_000 });
    await expect(page.getByRole("heading", { level: 1, name: "Geschäftspartner" })).toBeVisible();
    await expect(page.getByTestId("partner-row").filter({ hasText: parents })).toBeVisible();

    // Neu (Tastatur: Name tippen, Rolle per Leertaste)
    await page.locator(".partners-new").click();
    const dialog = page.getByRole("dialog", { name: "Neuer Geschäftspartner" });
    await dialog.getByRole("textbox", { name: "Name" }).fill(firm);
    await dialog.getByRole("textbox", { name: "PLZ" }).fill("8000");
    await dialog.getByRole("textbox", { name: "Ort" }).fill("Zürich");
    await dialog.getByRole("checkbox", { name: /Kunde/ }).focus();
    await page.keyboard.press("Space");
    await dialog.getByTestId("partner-form-submit").click();
    await expect(page).toHaveURL(/\/partners\/[0-9a-f-]{36}$/, { timeout: 30_000 });
    await expect(page.getByRole("heading", { level: 1, name: firm })).toBeVisible();
    await expect(page.getByTestId("partner-address")).toContainText("8000 Zürich");

    // Mahnsperre setzen
    const block = page.getByTestId("partner-reminder-block");
    await block.getByRole("button", { name: "Mahnsperre setzen" }).click();
    await block.getByRole("textbox", { name: /^Grund/ }).fill("Ratenzahlung vereinbart");
    await block.getByTestId("partner-reminder-block-save").click();
    await expect(block).toContainText("Grund: Ratenzahlung vereinbart");
    await screenshots(page, testInfo, "partner-detail");

    // Zweites Mal gleicher Name + PLZ: Dubletten-Hinweis
    await page.goto("/partners");
    await page.locator(".partners-new").click();
    const again = page.getByRole("dialog", { name: "Neuer Geschäftspartner" });
    await again.getByRole("textbox", { name: "Name" }).fill(firm.replace(" AG", ""));
    await again.getByRole("textbox", { name: "PLZ" }).fill("8000");
    await expect(again.getByTestId("partner-similar")).toContainText(`${firm}, Zürich`);
    // Der Hinweis sperrt nicht (Mockup 53): Speichern bleibt möglich, «Trotzdem anlegen» steht im Hinweis
    await expect(again.getByTestId("partner-similar").getByRole("button", { name: "Trotzdem anlegen" })).toBeVisible();
    await expect(again.getByTestId("partner-form-submit")).toBeEnabled();
    await again.getByRole("button", { name: "Abbrechen" }).click();

    // Mobile Kartenliste
    await page.setViewportSize({ width: 390, height: 844 });
    await expect(page.locator(".partner-card").filter({ hasText: firm })).toBeVisible();
    await expect(page.locator(".partners-fab")).toBeVisible();
    await screenshots(page, testInfo, "partner-liste");
  });

  test("Zahler: Mitglied am Partner hinzufügen, Personenseite und Sammelansicht", async ({ page }, testInfo) => {
    await page.setViewportSize({ width: 1440, height: 1000 });
    await page.goto(`/partners/${parentsId}`, { timeout: 30_000 });
    const card = page.getByTestId("partner-pays-for");
    await card.getByRole("button", { name: "Mitglied hinzufügen" }).click();
    const dialog = page.getByRole("dialog", { name: /zahlt für/ });
    await dialog.getByRole("button", { name: "Mitglied" }).click();
    await page.getByRole("option", { name: child }).click();
    await dialog.getByTestId("payer-assign-submit").click();
    await expect(card).toContainText(child);
    await expect(card).toContainText("Bestätigt");

    await page.goto(`/participants/${childId}`);
    await expect(page.getByTestId("person-payer-line")).toContainText(parents);
    await screenshots(page, testInfo, "person-zahler");

    await page.goto("/partners?view=payers");
    await page.getByRole("tab", { name: "Bestätigt" }).click();
    await expect(page.getByTestId("payer-row").filter({ hasText: child })).toBeVisible();
    await screenshots(page, testInfo, "zahler-sammelansicht");
  });

  // Kundenakte (Brief 71): Ansprechperson (Hauptkontakt), Auskunft je Ansprechperson, Notiz im Verlauf
  test("Ansprechperson, Notiz und Auskunft je Ansprechperson", async ({ page }, testInfo) => {
    await page.setViewportSize({ width: 1440, height: 1000 });
    const created = await json(api, "post", "/api/partners", { kind: "organization", name: `E2E Kundenakte ${suffix} AG`, roles: ["customer"] });
    await page.goto(`/partners/${created.id}`, { timeout: 30_000 });
    // Kundenakte in Reitern (Mockup 71): Ansprechpersonen per Tastatur öffnen
    await page.getByRole("tab", { name: "Übersicht" }).focus();
    await page.keyboard.press("ArrowRight");
    await expect(page.getByRole("tab", { name: /Ansprechpersonen/ })).toHaveAttribute("aria-selected", "true");
    const contacts = page.getByTestId("partner-contacts");
    await contacts.getByRole("button", { name: "Ansprechperson hinzufügen" }).first().click();
    const dialog = page.getByRole("dialog", { name: "Ansprechperson" });
    await dialog.getByRole("textbox", { name: "Vorname" }).fill("Lea");
    await dialog.getByRole("textbox", { name: "Nachname" }).fill(`Muster ${suffix}`);
    await dialog.getByRole("textbox", { name: "Funktion" }).fill("Bauleitung");
    // Schalter per Tastatur (das sichtbare Label liegt über dem Eingabefeld)
    const primary = dialog.getByRole("switch", { name: /Hauptkontakt/ });
    await primary.focus();
    await page.keyboard.press("Space");
    await expect(primary).toBeChecked();
    await dialog.getByTestId("partner-contact-submit").click();
    const row = contacts.getByTestId("partner-contact").filter({ hasText: `Lea Muster ${suffix}` });
    await expect(row).toContainText("Bauleitung");
    await expect(row).toContainText("Hauptkontakt");

    // Auskunft je Ansprechperson: Dialog mit Passwortfeld (Download selbst prüft das Backend)
    await row.getByRole("button", { name: /Aktionen|Menü/ }).click();
    await page.getByRole("menuitem", { name: "Auskunft exportieren" }).click();
    const exportDialog = page.getByRole("dialog", { name: `Auskunft über Lea Muster ${suffix}` });
    await expect(exportDialog).toBeVisible();
    await page.keyboard.press("Escape");
    await expect(exportDialog).toBeHidden();

    // Notiz im Verlauf
    await page.getByRole("tab", { name: "Verlauf" }).click();
    const history = page.getByTestId("partner-history");
    await history.getByRole("textbox", { name: "Notiz", exact: true }).fill("Offerte besprochen");
    await history.getByTestId("partner-note-add").click();
    await expect(history.getByTestId("partner-history-entry").filter({ hasText: "Offerte besprochen" })).toBeVisible();
    await screenshots(page, testInfo, "kundenakte");

    await page.setViewportSize({ width: 390, height: 844 });
    await expect(history.getByTestId("partner-history-entry").first()).toBeVisible();
    // Ansprechpersonen am Smartphone als Karten mit Anrufen/E-Mail
    await page.getByRole("tab", { name: /Ansprechpersonen/ }).click();
    await expect(page.getByTestId("partner-contact-card").filter({ hasText: `Lea Muster ${suffix}` })).toBeVisible();
  });
});
