import { openProtocol } from "./protocol-page";
import { expect, test, type APIRequestContext, type Page } from "@playwright/test";

// Blöcke im Protokoll-Editor (1.16): hinzufügen (Maus und Tastatur), sortieren, einstellen,
// auf Vorlage zurücksetzen, löschen; Abweichungen für die Vorlage. Screenshots unter
// test-results/bloecke-116/ (Light/Dark, 1440).

const SHOTS = "test-results/bloecke-116";

async function post(request: APIRequestContext, path: string, data: unknown) {
  const response = await request.post(path, { data });
  expect(response.ok(), `POST ${path}: ${await response.text()}`).toBeTruthy();
  return response.json();
}

type Element = {
  id: string;
  section_name_snapshot: string;
  blocks: { id: string; element_type_code: string; origin?: string; config_customized?: boolean; export_visible_snapshot: boolean }[];
};

async function protocolWithTwoPoints(request: APIRequestContext) {
  const suffix = `${Date.now()}-${Math.round(Math.random() * 1e6)}`;
  const template = await post(request, "/api/templates", { name: `E2E Bloecke ${suffix}`, protocol_number_pattern: "B-{n}", title_pattern: "Bloecke {dd.mm.yyyy}", auto_create_next_protocol: false });
  const points = [
    { title: "Begrüssung", blocks: [{ title: "Text", type: 1 }] },
    { title: "Varia", blocks: [{ title: "Notiz", type: 1 }] },
  ];
  for (const [index, point] of points.entries()) {
    const definition = await post(request, "/api/element-definitions", {
      title: point.title,
      blocks: point.blocks.map((block, blockIndex) => ({ id: blockIndex + 1, title: block.title, block_title: block.title, element_type_id: block.type, render_type_id: 2, sort_index: (blockIndex + 1) * 10, configuration_json: {} })),
    });
    await post(request, `/api/templates/${template.id}/elements`, { element_definition_id: definition.id, sort_index: (index + 1) * 10 });
  }
  const protocol = await post(request, "/api/protocols/from-template", { template_id: template.id, protocol_date: new Date().toISOString().slice(0, 10), title: `E2E Bloecke ${suffix}` });
  return protocol as { id: string };
}

async function elementsOf(request: APIRequestContext, protocolId: string): Promise<Element[]> {
  return (await (await request.get(`/api/protocols/${protocolId}/elements`)).json()) as Element[];
}

async function setTheme(page: Page, theme: "light" | "dark") {
  await page.evaluate((value) => document.documentElement.setAttribute("data-theme", value), theme);
  await page.waitForTimeout(400);
}

test.describe("Blöcke im Protokoll-Editor (1.16)", () => {
  test.beforeEach(async ({ page }) => {
    await page.setViewportSize({ width: 1440, height: 900 });
  });

  test("hinzufügen, sortieren, einstellen, zurücksetzen und löschen", async ({ request, page }) => {
    test.setTimeout(180_000);
    const protocol = await protocolWithTwoPoints(request);
    await openProtocol(page, protocol.id);
    const varia = page.locator(".protocol-doc-section", { has: page.getByRole("heading", { level: 2, name: /Varia/ }) });

    // Hinzufügen per Maus: Pendenzen am Ende von «Varia», Kennzeichnung «nur in diesem Protokoll»
    await varia.getByRole("button", { name: "Block hinzufügen in «Varia»" }).click();
    await page.screenshot({ path: `${SHOTS}/block-hinzufuegen-light-1440.png` });
    await page.getByRole("menuitem", { name: /Pendenzen/ }).click();
    await expect(varia.locator('.editor-block-card[data-block-type="todo"]')).toBeVisible();
    await expect(varia.locator('.editor-block-card[data-block-type="todo"]').getByText("nur in diesem Protokoll")).toBeVisible();
    await page.keyboard.press("Escape");

    // Sortieren über das Block-Menü: Pendenzen nach oben
    await varia.getByRole("button", { name: "Aktionen für «Aufgaben»" }).click();
    await page.getByRole("menuitem", { name: "Nach oben" }).click();
    await expect.poll(async () => (await elementsOf(request, protocol.id))[1].blocks.map((block) => block.element_type_code).join(",")).toBe("todo,text");

    // Hinzufügen per Tastatur: Suche «terminliste», Enter legt die Terminliste an und öffnet die Einstellungen
    const addButton = varia.getByRole("button", { name: "Block hinzufügen in «Varia»" });
    await addButton.focus();
    await page.keyboard.press("Enter");
    await page.keyboard.type("terminliste");
    await page.keyboard.press("Enter");
    const dialog = page.getByRole("dialog", { name: /Einstellungen · Termine/ });
    await expect(dialog).toBeVisible({ timeout: 15_000 });
    await expect(dialog.getByText("Nur in diesem Protokoll. Beim Abschliessen kann er in die Vorlage übernommen werden.")).toBeVisible();
    // 1.17: Spalten als Chips (aria-pressed) im Seitenbereich
    await dialog.getByRole("button", { name: "Standort" }).click();
    await expect(dialog.getByRole("button", { name: "Standort" })).toHaveAttribute("aria-pressed", "false");
    await expect(dialog.getByText("Gespeichert", { exact: true })).toBeVisible();
    await page.screenshot({ path: `${SHOTS}/einstellungen-terminliste-light-1440.png` });
    await setTheme(page, "dark");
    await page.screenshot({ path: `${SHOTS}/einstellungen-terminliste-dark-1440.png` });
    await setTheme(page, "light");
    await page.keyboard.press("Escape");
    await expect(dialog).toHaveCount(0);

    // Vorlagen-Block «Notiz» anpassen: aus dem PDF nehmen, Kennzeichnung «angepasst», dann zurücksetzen
    await varia.getByRole("button", { name: "Aktionen für «Notiz»" }).click();
    await page.getByRole("menuitem", { name: "Einstellungen" }).click();
    const notiz = page.getByRole("dialog", { name: /Einstellungen · Text/ });
    await expect(notiz.getByText("Aus der Vorlage. Änderungen hier gelten nur für dieses Protokoll.")).toBeVisible();
    // Schalter ist eine ausgeblendete Checkbox: per Tastatur bedienen (wie in den anderen Specs)
    await notiz.getByRole("switch", { name: "Im PDF ausgeben" }).focus();
    await page.keyboard.press("Space");
    await expect(notiz.getByRole("switch", { name: "Im PDF ausgeben" })).not.toBeChecked();
    await expect(notiz.getByRole("button", { name: "Auf Vorlage zurücksetzen" })).toBeVisible();
    await page.keyboard.press("Escape");
    await expect(varia.getByText("aus der Vorlage · angepasst")).toBeVisible();
    await page.screenshot({ path: `${SHOTS}/vorlagen-block-angepasst-light-1440.png` });
    await setTheme(page, "dark");
    await page.screenshot({ path: `${SHOTS}/vorlagen-block-angepasst-dark-1440.png` });
    await setTheme(page, "light");

    const changes = await (await request.get(`/api/protocols/${protocol.id}/template-changes`)).json();
    expect(changes.changes.map((change: { kind: string }) => change.kind).sort()).toEqual(["block_added", "block_added", "block_config"]);

    await varia.getByRole("button", { name: "Aktionen für «Notiz»" }).click();
    await page.getByRole("menuitem", { name: "Einstellungen" }).click();
    await notiz.getByRole("button", { name: "Auf Vorlage zurücksetzen" }).click();
    await page.getByRole("button", { name: "Zurücksetzen", exact: true }).last().click();
    await expect(notiz.getByRole("switch", { name: "Im PDF ausgeben" })).toBeChecked();
    await page.keyboard.press("Escape");
    await expect(varia.getByText("aus der Vorlage · angepasst")).toHaveCount(0);

    // Löschen nur bei Blöcken aus dem Protokoll: Vorlagen-Block hat keinen Eintrag
    await varia.getByRole("button", { name: "Aktionen für «Notiz»" }).click();
    await expect(page.getByRole("menuitem", { name: "Block löschen" })).toHaveCount(0);
    await page.keyboard.press("Escape");
    await varia.getByRole("button", { name: "Aktionen für «Aufgaben»" }).click();
    await page.getByRole("menuitem", { name: "Block löschen" }).click();
    await page.screenshot({ path: `${SHOTS}/block-loeschen-light-1440.png` });
    await page.getByRole("button", { name: "Block löschen" }).last().click();
    await expect(varia.locator('.editor-block-card[data-block-type="todo"]')).toHaveCount(0);
    await expect.poll(async () => (await elementsOf(request, protocol.id))[1].blocks.map((block) => block.element_type_code).join(",")).toBe("text,event_list");
  });
});
