import { openProtocol } from "./protocol-page";
import { expect, test, type APIRequestContext, type Page } from "@playwright/test";

// Blöcke im Protokoll-Editor, Teil 2 (1.16): «Termin verknüpfen» (zwei Schritte, Felder schreiben
// in den Termin), «Liste anzeigen», «+» zwischen Blöcken, Taste «/», Griff mit Tastatur,
// Standard-Person, «nur hier» in der Gliederung, mobil «Block hinzufügen». Screenshots unter
// test-results/bloecke-116b/ (Light/Dark, 1440 und 390).

const SHOTS = "test-results/bloecke-116b";

async function post(request: APIRequestContext, path: string, data: unknown) {
  const response = await request.post(path, { data });
  expect(response.ok(), `POST ${path}: ${await response.text()}`).toBeTruthy();
  return response.json();
}

type Element = { id: string; section_name_snapshot: string; blocks: { id: string; element_type_code: string; configuration_snapshot_json: Record<string, unknown> }[] };

async function setup(request: APIRequestContext) {
  const suffix = `${Date.now()}-${Math.round(Math.random() * 1e6)}`;
  const template = await post(request, "/api/templates", { name: `E2E Bloecke2 ${suffix}`, protocol_number_pattern: "C-{n}", title_pattern: "Bloecke2 {dd.mm.yyyy}", auto_create_next_protocol: false });
  const definition = await post(request, "/api/element-definitions", {
    title: "Termine",
    blocks: [{ id: 1, title: "Notiz", block_title: "Notiz", element_type_id: 1, render_type_id: 2, sort_index: 10, configuration_json: {} }],
  });
  await post(request, `/api/templates/${template.id}/elements`, { element_definition_id: definition.id, sort_index: 10 });
  const protocol = await post(request, "/api/protocols/from-template", { template_id: template.id, protocol_date: new Date().toISOString().slice(0, 10), title: `E2E Bloecke2 ${suffix}` });
  const inTenDays = new Date(Date.now() + 10 * 86_400_000).toISOString().slice(0, 10);
  const event = await post(request, "/api/events", { title: `Frühlingsmarkt ${suffix}`, event_date: inTenDays, tag: "Auftritt", location: "Dorfplatz" });
  const list = await post(request, "/api/lists", { name: `Helferliste ${suffix}`, columns: [{ title: "Aufgabe", value_type: "text" }, { title: "Bemerkung", value_type: "text" }] });
  return { protocol: protocol as { id: string }, event: event as { id: string; title: string }, list: list as { id: string; name: string } };
}

async function elementsOf(request: APIRequestContext, protocolId: string): Promise<Element[]> {
  return (await (await request.get(`/api/protocols/${protocolId}/elements`)).json()) as Element[];
}

async function setTheme(page: Page, theme: "light" | "dark") {
  await page.evaluate((value) => document.documentElement.setAttribute("data-theme", value), theme);
  await page.waitForTimeout(400);
}

async function shoot(page: Page, name: string) {
  await page.screenshot({ path: `${SHOTS}/${name}-light-${page.viewportSize()?.width}.png` });
  await setTheme(page, "dark");
  await page.screenshot({ path: `${SHOTS}/${name}-dark-${page.viewportSize()?.width}.png` });
  await setTheme(page, "light");
}

test.describe("Blöcke im Protokoll-Editor, Teil 2 (1.16)", () => {
  test("Termin verknüpfen, Liste anzeigen, «+», Taste «/», Griff, Standard-Person", async ({ request, page }) => {
    test.setTimeout(240_000);
    await page.setViewportSize({ width: 1440, height: 900 });
    const { protocol, event, list } = await setup(request);
    const added = await post(request, `/api/protocols/${protocol.id}/elements`, { title: "Frühlingsmarkt" });
    await openProtocol(page, protocol.id);
    const section = page.locator(".protocol-doc-section", { has: page.getByRole("heading", { level: 2, name: /Frühlingsmarkt/ }) });

    // «nur hier» in der Gliederung
    await expect(page.locator(".protocol-outline").getByText("nur hier")).toBeVisible();

    // Termin verknüpfen: Schritt 1 (passend zum Traktandum zuerst), Schritt 2 (Felder), verknüpfen
    await section.getByRole("button", { name: "Block hinzufügen in «Frühlingsmarkt»" }).click();
    await page.getByRole("menuitem", { name: /Termin verknüpfen/ }).click();
    const dialog = page.getByRole("dialog", { name: "Termin verknüpfen" });
    await expect(dialog.getByText("Passend zum Traktandum")).toBeVisible({ timeout: 15_000 });
    await shoot(page, "termin-verknuepfen-schritt1");
    await dialog.getByRole("button", { name: new RegExp(event.title) }).first().click();
    await expect(dialog.getByText("Welche Felder im Protokoll stehen")).toBeVisible();
    await shoot(page, "termin-verknuepfen-schritt2");
    await dialog.getByRole("button", { name: "Verknüpfen" }).click();
    await expect(dialog).toHaveCount(0);
    const card = section.locator('.editor-block-card[data-block-type="form"]').first();
    await expect(card.getByRole("link", { name: "Im Kalender öffnen" })).toBeVisible();
    await expect(card.getByText("Änderungen an diesen Feldern gelten direkt für den Termin im Kalender.")).toBeVisible();
    await shoot(page, "termin-block");

    // Feld im Block ändern schreibt in den Termin (PATCH /events)
    const location = card.locator(".form-block-row-linked", { hasText: "Standort" }).locator("input");
    await location.fill("Schulhausplatz");
    await location.blur();
    await expect.poll(async () => {
      const events = (await (await request.get("/api/events?limit=500")).json()) as { id: string; location: string | null }[];
      return events.find((entry) => entry.id === event.id)?.location;
    }).toBe("Schulhausplatz");

    // Liste anzeigen über «+» zwischen den Blöcken
    const between = section.locator(".protocol-add-block-between").first();
    await between.getByRole("button", { name: "Block einfügen in «Frühlingsmarkt»" }).focus();
    await page.keyboard.press("Enter");
    await page.getByRole("menuitem", { name: /Liste anzeigen/ }).click();
    const listDialog = page.getByRole("dialog", { name: "Liste anzeigen" });
    await shoot(page, "liste-waehlen");
    await listDialog.getByRole("button", { name: new RegExp(list.name) }).click();
    await expect.poll(async () => {
      const element = (await elementsOf(request, protocol.id)).find((entry) => entry.id === added.id);
      return element?.blocks.some((block) => block.configuration_snapshot_json.linked_list_id != null);
    }).toBe(true);

    // Einstellungen «Liste anzeigen»
    await section.getByRole("button", { name: new RegExp(`Aktionen für «${list.name}»`) }).click();
    await page.getByRole("menuitem", { name: "Einstellungen" }).click();
    const listSettings = page.getByRole("dialog", { name: /Einstellungen · Liste anzeigen/ });
    // Schalter ist eine ausgeblendete Checkbox: per Tastatur bedienen (wie in den anderen Specs)
    await listSettings.getByRole("switch", { name: "Leere Felder hervorheben" }).focus();
    await page.keyboard.press("Space");
    await expect(listSettings.getByText("Gespeichert", { exact: true })).toBeVisible();
    await expect.poll(async () => {
      const element = (await elementsOf(request, protocol.id)).find((entry) => entry.id === added.id);
      return element?.blocks.find((block) => block.configuration_snapshot_json.linked_list_id != null)?.configuration_snapshot_json.linked_list_highlight_empty;
    }).toBe(true);
    await expect(listSettings.getByRole("switch", { name: "Leere Felder hervorheben" })).toBeChecked();
    await shoot(page, "einstellungen-liste");
    await page.keyboard.press("Escape");

    // Pendenzen per Taste «/» im leeren Text, danach Standard-Person in den Einstellungen
    const text = section.locator('.editor-block-card[data-block-type="text"]').first();
    await text.getByRole("button", { name: /bearbeiten/i }).click();
    await text.locator('[contenteditable="true"]').click();
    await page.keyboard.press("/");
    await page.keyboard.type("pendenzen");
    await page.keyboard.press("Enter");
    await expect(section.locator('.editor-block-card[data-block-type="todo"]')).toBeVisible();
    const todoBlockId = await section.locator('.editor-block-card[data-block-type="todo"]').getAttribute("data-block-id");
    await page.keyboard.press("Escape");
    await section.getByRole("button", { name: /Aktionen für «Aufgaben»/ }).click();
    await page.getByRole("menuitem", { name: "Einstellungen" }).click();
    const todoSettings = page.getByRole("dialog", { name: /Einstellungen · Aufgaben/ });
    await expect(todoSettings.getByText("Standardmässig zuweisen an")).toBeVisible();
    await shoot(page, "einstellungen-pendenzen");
    await page.keyboard.press("Escape");

    // Griff: Alt+Pfeil verschiebt den Block (Tastatur-Alternative zum Ziehen)
    const before = (await elementsOf(request, protocol.id)).find((entry) => entry.id === added.id)!.blocks.map((block) => block.id);
    const grip = section.locator(`.editor-block-card[data-block-id="${todoBlockId}"] .protocol-block-grip`);
    await grip.focus();
    await page.keyboard.press("Alt+ArrowUp");
    await expect.poll(async () => (await elementsOf(request, protocol.id)).find((entry) => entry.id === added.id)!.blocks.map((block) => block.id).indexOf(todoBlockId!)).toBe(before.indexOf(todoBlockId!) - 1);

    // Verknüpfung lösen: Termin bleibt im Kalender
    await section.getByRole("button", { name: new RegExp(`Aktionen für «${event.title}»`) }).click();
    await page.getByRole("menuitem", { name: "Verknüpfung lösen" }).click();
    await shoot(page, "verknuepfung-loesen");
    await page.getByRole("button", { name: "Verknüpfung lösen" }).last().click();
    await expect(section.getByRole("link", { name: "Im Kalender öffnen" })).toHaveCount(0);
    const events = (await (await request.get("/api/events?limit=500")).json()) as { id: string }[];
    expect(events.some((entry) => entry.id === event.id)).toBe(true);
  });

  test("mobil: Block hinzufügen und Block-Menü", async ({ request, page }) => {
    test.setTimeout(120_000);
    await page.setViewportSize({ width: 390, height: 844 });
    const { protocol } = await setup(request);
    await page.goto(`/protocols/${protocol.id}`);
    const section = page.locator(".mobile-editor-section").first();
    await expect(section).toBeVisible({ timeout: 30_000 });
    await section.getByRole("button", { name: /Block hinzufügen in/ }).click();
    await page.getByRole("menuitem", { name: "Pendenzen" }).click();
    await expect.poll(async () => (await elementsOf(request, protocol.id))[0].blocks.map((block) => block.element_type_code)).toContain("todo");
    await expect(section.getByRole("button", { name: /Aktionen für/ }).first()).toBeVisible();
    await shoot(page, "mobil-block-hinzufuegen");
    await section.getByRole("button", { name: /Aktionen für/ }).last().click();
    await expect(page.getByRole("menuitem", { name: "Block löschen" })).toBeVisible();
    await shoot(page, "mobil-block-menue");
  });
});
