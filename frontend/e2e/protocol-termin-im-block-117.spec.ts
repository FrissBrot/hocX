import { openProtocol } from "./protocol-page";
import { expect, test, type APIRequestContext, type Page } from "@playwright/test";

// Termin direkt im Protokoll-Block anlegen (1.17): «Termin verknüpfen › Neuen Termin erstellen»,
// mit der Tastatur ausgefüllt, erst «Erstellen und verknüpfen» legt an; der Termin steht im Kalender
// mit Herkunft; «Rückgängig» im Hinweis entfernt Block und Termin. Screenshots unter
// test-results/termin-im-block-117/ (Light/Dark, 1440 und 390).

const SHOTS = "test-results/termin-im-block-117";

async function post(request: APIRequestContext, path: string, data: unknown) {
  const response = await request.post(path, { data });
  expect(response.ok(), `POST ${path}: ${await response.text()}`).toBeTruthy();
  return response.json();
}

type EventRow = { id: string; title: string; has_origin_protocol?: boolean };

async function setup(request: APIRequestContext) {
  const suffix = `${Date.now()}-${Math.round(Math.random() * 1e6)}`;
  const template = await post(request, "/api/templates", { name: `E2E TerminBlock ${suffix}`, protocol_number_pattern: "T-{n}", title_pattern: "TerminBlock {dd.mm.yyyy}", auto_create_next_protocol: false });
  const definition = await post(request, "/api/element-definitions", {
    title: "Varia",
    blocks: [{ id: 1, title: "Notiz", block_title: "Notiz", element_type_id: 1, render_type_id: 2, sort_index: 10, configuration_json: {} }],
  });
  await post(request, `/api/templates/${template.id}/elements`, { element_definition_id: definition.id, sort_index: 10 });
  const protocol = await post(request, "/api/protocols/from-template", { template_id: template.id, protocol_date: new Date().toISOString().slice(0, 10), title: `E2E TerminBlock ${suffix}` });
  return { protocol: protocol as { id: string }, suffix };
}

async function events(request: APIRequestContext): Promise<EventRow[]> {
  return (await (await request.get("/api/events?limit=500")).json()) as EventRow[];
}

async function shoot(page: Page, name: string) {
  await page.screenshot({ path: `${SHOTS}/${name}-light-${page.viewportSize()?.width}.png` });
  await page.evaluate(() => document.documentElement.setAttribute("data-theme", "dark"));
  await page.waitForTimeout(400);
  await page.screenshot({ path: `${SHOTS}/${name}-dark-${page.viewportSize()?.width}.png` });
  await page.evaluate(() => document.documentElement.setAttribute("data-theme", "light"));
  await page.waitForTimeout(200);
}

async function openNewEvent(page: Page, agenda: string) {
  const section = page.locator(".protocol-doc-section", { has: page.getByRole("heading", { level: 2, name: new RegExp(agenda) }) });
  await section.getByRole("button", { name: `Block hinzufügen in «${agenda}»` }).click();
  await page.getByRole("menuitem", { name: /Termin verknüpfen/ }).click();
  const pick = page.getByRole("dialog", { name: "Termin verknüpfen" });
  await pick.getByRole("button", { name: "Neuen Termin erstellen" }).click();
  const form = page.getByRole("dialog", { name: "Neuer Termin" });
  await expect(form.getByText("Wird im Kalender angelegt und gleich verknüpft")).toBeVisible();
  return { section, form };
}

test.describe("Termin im Protokoll-Block anlegen (1.17)", () => {
  test("anlegen, im Kalender mit Herkunft, Rückgängig", async ({ request, page }) => {
    test.setTimeout(240_000);
    await page.setViewportSize({ width: 1440, height: 900 });
    const { protocol, suffix } = await setup(request);
    const agenda = `Sommerfest ${suffix}`;
    await post(request, `/api/protocols/${protocol.id}/elements`, { title: agenda });
    await openProtocol(page, protocol.id);

    const { section, form } = await openNewEvent(page, agenda);
    // Titel aus dem Traktandum; Datum per Tastatur, dann Standort
    await expect(form.getByRole("textbox", { name: /Titel/ })).toHaveValue(agenda);
    await form.getByRole("textbox", { name: "Datum" }).fill("20.06.2027");
    await page.keyboard.press("Tab");
    await form.getByRole("textbox", { name: "Standort" }).fill("Festplatz");
    await expect(form.getByRole("radio", { name: "Intern" })).toBeChecked();
    await shoot(page, "neuer-termin");
    // Abbrechen legt nichts an
    const before = (await events(request)).filter((row) => row.title === agenda).length;
    expect(before).toBe(0);
    await form.getByRole("button", { name: "Weiter" }).click();
    const fields = page.getByRole("dialog", { name: "Neuer Termin" });
    await expect(fields.getByText("Welche Felder im Protokoll stehen")).toBeVisible();
    expect((await events(request)).filter((row) => row.title === agenda).length).toBe(0);
    await fields.getByRole("button", { name: "Erstellen und verknüpfen" }).focus();
    await page.keyboard.press("Enter");
    await expect(page.getByText("Termin angelegt und verknüpft")).toBeVisible();
    await expect(section.locator('.editor-block-card[data-block-type="form"]').first().getByRole("link", { name: "Im Kalender öffnen" })).toBeVisible();
    const created = (await events(request)).find((row) => row.title === agenda);
    expect(created?.has_origin_protocol).toBe(true);
    const origin = await (await request.get(`/api/events/${created!.id}/origin`)).json();
    expect(origin).toMatchObject({ from_protocol: true, protocol_id: protocol.id });
    await shoot(page, "termin-angelegt");

    // Rückgängig: Block und Termin weg
    await page.getByRole("button", { name: "Rückgängig" }).click();
    await expect(page.getByText("Termin und Block entfernt")).toBeVisible();
    await expect.poll(async () => (await events(request)).some((row) => row.id === created!.id)).toBe(false);
    await expect(section.locator('.editor-block-card[data-block-type="form"]')).toHaveCount(0);
  });

  test("Formular auf schmalem Bildschirm", async ({ request, page }) => {
    test.setTimeout(120_000);
    await page.setViewportSize({ width: 1440, height: 900 });
    const { protocol, suffix } = await setup(request);
    const agenda = `Ausflug ${suffix}`;
    await post(request, `/api/protocols/${protocol.id}/elements`, { title: agenda });
    // Auf dem Smartphone verknüpft man Termine am Computer (wie 1.16): Formular über die API-Vorgaben prüfen
    const element = ((await (await request.get(`/api/protocols/${protocol.id}/elements`)).json()) as { id: string; section_name_snapshot: string }[])
      .find((entry) => entry.section_name_snapshot === agenda)!;
    const defaults = await (await request.get(`/api/protocol-elements/${element.id}/new-event-defaults`)).json();
    expect(defaults).toMatchObject({ classification_default: 1 });
    // Dialog am Computer öffnen, dann auf 390 verkleinern (Formular untereinander, Knöpfe sichtbar)
    await openProtocol(page, protocol.id);
    const { form } = await openNewEvent(page, agenda);
    await page.setViewportSize({ width: 390, height: 844 });
    await expect(form.getByRole("button", { name: "Weiter" })).toBeVisible();
    await shoot(page, "neuer-termin");
  });
});
