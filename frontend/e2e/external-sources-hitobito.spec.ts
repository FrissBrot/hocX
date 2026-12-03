import { expect, test, type APIRequestContext, type Page } from "@playwright/test";

import { authFiles } from "./auth";

// Mitglieder aus hitobito (hocX 1.11) gegen die nachgebaute Instanz des E2E-Stacks
// (CONNECTIONS_FAKE_PROVIDERS, backend services/connections/hitobito/fake.py, Szenario «Jungwacht
// Muster»): Einstieg über ?connect=hitobito (wie der Einrichtungs-Assistent), Zugang mit Token und
// Zustimmung per Tastatur, Gruppen/Rollen (Ehemalige gesperrt, Kinder per Häkchen), Vorschau mit
// Geschwister-Hinweis, Verbinden, Tabelle «Mitglieder», Seitenleiste, Entscheidungen, Abzeichen in
// der Mitgliederliste, Trennen ohne Löschen. Screenshots hell/dunkel bei 1440 und 390 px.
test.use({ storageState: authFiles.admin });

const DIR = "external-sources-hitobito";
// Fester Wert der nachgebauten Instanz (kein Geheimnis, gilt nur gegen den Fake)
const FAKE_TOKEN = `fakehitobito${"0".repeat(38)}`;

async function removeHitobitoConnections(api: APIRequestContext) {
  const response = await api.get("/api/integrations/connections");
  expect(response.ok()).toBeTruthy();
  for (const connection of (await response.json()) as { id: string; provider: string }[]) {
    if (connection.provider === "hitobito") await api.delete(`/api/integrations/connections/${connection.id}`);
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
  test(`hitobito verbinden, Vorschau, Entscheidungen und Trennen (${width} px)`, async ({ page, request }) => {
    test.setTimeout(180_000);
    await page.setViewportSize({ width, height: width > 640 ? 900 : 844 });
    await removeHitobitoConnections(request);

    await page.goto("/tenant-settings/external-sources?connect=hitobito");
    const dialog = page.getByRole("dialog", { name: "Mitglieder aus hitobito verbinden" });
    await expect(dialog).toBeVisible();

    // Schritt 1 Zugang: Instanz, Token, Zustimmung - per Tastatur
    const jubla = dialog.getByRole("radio", { name: /Jubla/ });
    await jubla.focus();
    await page.keyboard.press("Space");
    await expect(jubla).toBeChecked();
    await expect(dialog.getByText("So legst du den API-Schlüssel in der jubla.db an")).toBeVisible();
    const tokenField = dialog.locator('input[type="password"]');
    await tokenField.fill(FAKE_TOKEN);
    await dialog.getByRole("checkbox", { name: /berechtigt/ }).focus();
    await page.keyboard.press("Space");
    await shoot(page, "01-zugang", width);
    await tokenField.press("Enter");

    // Schritt 2 Gruppen und Rollen: Ehemalige gesperrt, Kinder per Häkchen dazu
    await expect(dialog.getByRole("heading", { name: "Welche Gruppen und Rollen zählen?" })).toBeVisible({ timeout: 30_000 });
    await expect(dialog.getByRole("checkbox", { name: /Ehemalige – nicht wählbar/ })).toBeDisabled();
    await expect(dialog.getByRole("checkbox", { name: /^Leitungsteam/ })).toBeChecked();
    const children = dialog.getByRole("checkbox", { name: /^Kinder/ });
    await children.focus();
    await page.keyboard.press("Space");
    await expect(children).toBeChecked();
    await shoot(page, "02-gruppen", width);
    await dialog.getByRole("button", { name: "Zur Vorschau" }).click();

    // Schritt 3 Vorschau: Geschwister mit gemeinsamer E-Mail markiert
    await expect(dialog.getByText("Anna Zwilling").first()).toBeVisible({ timeout: 30_000 });
    await expect(dialog.getByText("gemeinsame E-Mail (Familie?)").first()).toBeVisible();
    await expect(dialog.getByText("Udo Ausgetreten")).toHaveCount(0);
    await shoot(page, "03-vorschau", width);
    await dialog.getByRole("button", { name: "Weiter" }).click();

    // Schritt 4 Abgleich, verbinden
    await expect(dialog.getByRole("radio", { name: "alle 24 h" })).toBeChecked();
    await shoot(page, "04-abgleich", width);
    await dialog.getByRole("button", { name: "Verbinden und übernehmen" }).click();
    await expect(dialog.getByText("Die Mitglieder sind verbunden.", { exact: false })).toBeVisible({ timeout: 60_000 });
    await shoot(page, "05-ergebnis", width);
    await dialog.getByRole("button", { name: "Fertig" }).click();

    // Tabelle «Mitglieder» und Seitenleiste
    await expect(page.getByRole("heading", { name: /Mitglieder/ }).first()).toBeVisible();
    await page.getByRole("button", { name: "Jungwacht Muster" }).first().click();
    const drawer = page.getByRole("dialog", { name: "Jungwacht Muster" });
    await expect(drawer.getByText("Verknüpfte Personen")).toBeVisible();
    await shoot(page, "06-seitenleiste", width);
    await drawer.getByRole("button", { name: "Entscheidungen öffnen" }).click();
    const conflicts = page.getByRole("dialog", { name: /Entscheidungen – Jungwacht Muster/ });
    await expect(conflicts).toBeVisible();
    await shoot(page, "07-entscheidungen", width);
    await page.keyboard.press("Escape");

    // Abzeichen in der Mitgliederliste
    await page.goto("/participants");
    await expect(page.getByText("aus jubla.db").first()).toBeVisible({ timeout: 30_000 });

    // Trennen ohne Löschen
    await page.goto("/tenant-settings/external-sources");
    await page.getByRole("button", { name: "Jungwacht Muster" }).first().click();
    await page.getByRole("dialog", { name: "Jungwacht Muster" }).getByRole("button", { name: "Trennen" }).click();
    const confirm = page.getByRole("dialog", { name: "Jungwacht Muster trennen?" });
    await shoot(page, "08-trennen", width);
    await confirm.getByRole("button", { name: "Trennen" }).click();
    await expect(page.getByRole("button", { name: "Jungwacht Muster" })).toHaveCount(0);
    await page.goto("/participants");
    await expect(page.getByText("Tim Berger").first()).toBeVisible({ timeout: 30_000 });
    await expect(page.getByText("aus jubla.db")).toHaveCount(0);
  });
}

// Datenhoheit hitobito (1.12): bei einer verknüpften Person sind Name, E-Mail sowie Ein- und
// Austritt nur lesend, mit Kennzeichnung «Verwaltet über hitobito (jubla.db)» und Link zur Person in
// der jubla.db; «Verknüpfung mit hitobito aufheben» (mit Rückfrage) gibt die Felder wieder frei.
const LEADERS = [
  "Group::ChildGroup::GroupAdmin", "Group::ChildGroup::Leader", "Group::Flock::CampLeader", "Group::Flock::GroupAdmin",
  "Group::Flock::Guide", "Group::Flock::Leader", "Group::Flock::President", "Group::Flock::Treasurer",
];

async function connectViaApi(api: APIRequestContext) {
  await removeHitobitoConnections(api);
  const response = await api.post("/api/integrations/hitobito/connections", {
    data: {
      host: "db.jubla.ch", token: FAKE_TOKEN, consent: true, decisions: [],
      selection: { layer_group_id: "100", group_ids: ["100", "101", "102"], role_types: LEADERS },
    },
    timeout: 60_000,
  });
  expect(response.ok(), await response.text()).toBeTruthy();
}

async function personId(api: APIRequestContext, name: string): Promise<string> {
  const response = await api.get("/api/participants?include_former=true&limit=500");
  expect(response.ok()).toBeTruthy();
  const person = ((await response.json()) as { id: string; display_name: string }[]).find((entry) => entry.display_name === name);
  expect(person, name).toBeTruthy();
  return person!.id;
}

for (const width of [1440, 390]) {
  test(`hitobito-Felder gesperrt und Verknüpfung aufheben (${width} px)`, async ({ page, request }) => {
    test.setTimeout(180_000);
    await page.setViewportSize({ width, height: width > 640 ? 900 : 844 });
    await connectViaApi(request);
    const id = await personId(request, "Tim Berger");

    await page.goto(`/participants/${id}`);
    const notice = page.getByRole("note").filter({ hasText: "Verwaltet über hitobito (jubla.db)" });
    await expect(notice).toBeVisible({ timeout: 30_000 });
    for (const label of ["Vorname", "Nachname", "E-Mail"]) {
      await expect(page.getByLabel(label, { exact: true }).first()).toHaveAttribute("readonly", "");
    }
    const link = notice.getByRole("link", { name: /In jubla.db öffnen/ });
    await expect(link).toHaveAttribute("href", /^https:\/\/db\.jubla\.ch\/people\/\d+$/);
    // Tastatur: Link und Aufheben sind im Tab-Fluss, Fokus sichtbar
    await link.focus();
    await expect(link).toBeFocused();
    await page.keyboard.press("Tab");
    const unlink = notice.getByRole("button", { name: "Verknüpfung mit hitobito aufheben" });
    await expect(unlink).toBeFocused();
    await shoot(page, `10-gesperrt-${width > 640 ? "desktop" : "mobil"}`, width);

    // Eingabe in ein gesperrtes Feld ändert nichts
    const firstName = page.getByLabel("Vorname", { exact: true }).first();
    await firstName.focus();
    await page.keyboard.type("XYZ");
    await expect(firstName).toHaveValue("Tim");

    // Aufheben mit Rückfrage (Enter), danach wieder bearbeitbar
    await unlink.focus();
    await page.keyboard.press("Enter");
    const confirm = page.getByRole("alertdialog", { name: "Verknüpfung mit hitobito aufheben?" });
    await expect(confirm).toBeVisible();
    await shoot(page, `11-aufheben-${width > 640 ? "desktop" : "mobil"}`, width);
    await confirm.getByRole("button", { name: "Verknüpfung aufheben" }).click();
    await expect(page.getByText("Verknüpfung mit hitobito aufgehoben", { exact: false })).toBeVisible({ timeout: 30_000 });
    await expect(notice).toHaveCount(0);
    await expect(page.getByLabel("Vorname", { exact: true }).first()).not.toHaveAttribute("readonly", "");

    // Verbindungsverwaltung: unter «Nicht übernommen» mit «Wieder verknüpfen»
    await page.goto("/tenant-settings/external-sources");
    await page.getByRole("button", { name: "Jungwacht Muster" }).first().click();
    await page.getByRole("dialog", { name: "Jungwacht Muster" }).getByRole("button", { name: "Verknüpfungen verwalten" }).click();
    const people = page.getByRole("dialog", { name: /Verknüpfte Personen – Jungwacht Muster/ });
    await expect(people).toBeVisible();
    const linkedView = people.getByRole("radio", { name: /Verknüpft/ });
    await linkedView.focus();
    await page.keyboard.press("ArrowRight");
    await expect(people.getByRole("cell", { name: "Tim Berger", exact: true }).first()).toBeVisible({ timeout: 30_000 });
    await shoot(page, `12-nicht-uebernommen-${width > 640 ? "desktop" : "mobil"}`, width);
    await people.getByRole("button", { name: "Wieder verknüpfen" }).click();
    await expect(people.getByText("Tim Berger wieder verknüpft", { exact: false })).toBeVisible({ timeout: 30_000 });
    await page.keyboard.press("Escape");

    await page.goto(`/participants/${id}`);
    await expect(page.getByRole("note").filter({ hasText: "Verwaltet über hitobito (jubla.db)" })).toBeVisible({ timeout: 30_000 });
    await removeHitobitoConnections(request);
  });
}
