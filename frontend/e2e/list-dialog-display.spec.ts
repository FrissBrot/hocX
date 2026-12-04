import { test, expect, type APIRequestContext, type Page } from "@playwright/test";

import { openProtocol } from "./protocol-page";
import { renderPdf } from "./render-pdf";

// hocX 1.13: Dialog «Liste bearbeiten» (Typ-Menü, «⋯»-Menü, Alt+Pfeil, Rollen unter «Erweitert»),
// Tabellenblock mit Umschalter «Tabelle | Zuordnung», Protokollanzeige und PDF. Fehlerfall vor
// 1.13: eine Liste ohne Personen-Spalte (Material) stand im Protokoll als «0 von 2 besetzt».
// Screenshots Light/Dark bei 1440 und 390 px unter test-results/list-dialog-*.

async function json(request: APIRequestContext, method: "post" | "patch" | "get" | "delete", path: string, data?: unknown) {
  const response = await request[method](path, data === undefined ? undefined : { data });
  expect(response.ok(), `${method.toUpperCase()} ${path}: ${await response.text()}`).toBeTruthy();
  return response.status() === 204 ? null : response.json();
}

const ordered = (list: { columns: { id: string; sort_index: number }[] }) => [...list.columns].sort((a, b) => a.sort_index - b.sort_index).map((column) => column.id);

async function themed(page: Page, name: string, target?: ReturnType<Page["locator"]>) {
  for (const theme of ["light", "dark"] as const) {
    await page.evaluate((value) => document.documentElement.setAttribute("data-theme", value), theme);
    await page.waitForTimeout(300);
    const path = `test-results/list-dialog-${name}-${theme}-${page.viewportSize()?.width}.png`;
    if (target) await target.screenshot({ path });
    else await page.screenshot({ path, fullPage: true });
  }
  await page.evaluate(() => document.documentElement.setAttribute("data-theme", "light"));
}

test("Liste bearbeiten, Tabellenblock umschalten, Protokoll und PDF", async ({ request, page }) => {
  test.setTimeout(300_000);
  const suffix = Date.now();
  const anna = await json(request, "post", "/api/participants", { display_name: `Anna Liste ${suffix}` });
  const aemtli = await json(request, "post", "/api/lists", {
    name: `Ämtli ${suffix}`, is_active: true,
    columns: [{ title: "Ämtli", value_type: "text" }, { title: "Verantwortlich", value_type: "participants" }, { title: "Ort", value_type: "text" }],
  });
  const [aLabel, aPeople, aPlace] = ordered(aemtli);
  for (const [index, label] of ["Abwart", "Getränke"].entries()) {
    await json(request, "post", `/api/lists/${aemtli.id}/entries`, {
      sort_index: index * 10, values: { [aLabel]: { text_value: label }, [aPeople]: { participant_ids: index ? [] : [anna.id] }, [aPlace]: { text_value: "Halle" } },
    });
  }
  const material = await json(request, "post", "/api/lists", {
    name: `Material ${suffix}`, is_active: true,
    columns: [{ title: "Gegenstand", value_type: "text" }, { title: "Lagerort", value_type: "text" }],
  });
  const [mItem, mPlace] = ordered(material);
  for (const [index, [item, place]] of [["Zelt", "Keller"], ["Kocher", ""]].entries()) {
    await json(request, "post", `/api/lists/${material.id}/entries`, {
      sort_index: index * 10, values: { [mItem]: { text_value: item }, ...(place ? { [mPlace]: { text_value: place } } : {}) },
    });
  }
  const title = `Listenblöcke ${suffix}`;
  const definition = await json(request, "post", "/api/element-definitions", {
    title,
    blocks: [
      { id: 1, title: "Ämtli", element_type_id: 6, render_type_id: 5, sort_index: 10, configuration_json: { linked_list_id: aemtli.id, linked_list_highlight_empty: true } },
      // Fehlerfall: «Zuordnung» gespeichert, Liste ohne Personen
      { id: 2, title: "Material", element_type_id: 6, render_type_id: 5, sort_index: 20, configuration_json: { linked_list_id: material.id, linked_list_display: "assignment", linked_list_highlight_empty: true } },
    ],
  });
  const template = await json(request, "post", "/api/templates", {
    name: `E2E Listen ${suffix}`, protocol_number_pattern: "L-{n}", title_pattern: "Hock {dd.mm.yyyy}", auto_create_next_protocol: false,
  });
  await json(request, "post", `/api/templates/${template.id}/elements`, { element_definition_id: definition.id, sort_index: 10 });

  // ── 1. Dialog «Liste bearbeiten» ────────────────────────────────────────────────────────
  await page.setViewportSize({ width: 1440, height: 1000 });
  await page.goto("/lists");
  const dialog = page.getByRole("dialog", { name: "Liste bearbeiten" });
  await expect(async () => {
    if (!(await dialog.isVisible())) {
      await page.getByRole("tab", { name: new RegExp(`Ämtli ${suffix}`) }).click({ timeout: 5_000 });
      await page.getByRole("button", { name: "Aktionen" }).first().click({ timeout: 5_000 });
      await page.getByRole("menuitem", { name: "Bearbeiten" }).click({ timeout: 5_000 });
    }
    await expect(dialog).toBeVisible({ timeout: 5_000 });
  }).toPass({ timeout: 60_000 });

  // Typ-Menü per Tastatur: Pfeil runter öffnet, Einträge mit Kurzerklärung
  const typeTrigger = dialog.getByRole("button", { name: "Datentyp von Spalte 3: Freier Text" });
  await typeTrigger.focus();
  await page.keyboard.press("ArrowDown");
  const typeMenu = page.getByRole("menu", { name: "Datentyp von Spalte 3" });
  await expect(typeMenu.getByText("Verweis auf einen Termin")).toBeVisible();
  await themed(page, "type-menu");
  await page.keyboard.press("End");
  await expect(typeMenu.getByRole("menuitemradio", { name: /Ein Termin/ })).toBeFocused();
  await page.keyboard.press("Enter");
  await expect(dialog.getByRole("button", { name: "Datentyp von Spalte 3: Ein Termin" })).toBeVisible();
  await expect(dialog.getByText("Neuer Datentyp: die bisherigen Werte dieser Spalte werden beim Speichern geleert.")).toBeVisible();
  await dialog.getByRole("button", { name: "Rückgängig" }).click();
  await expect(dialog.getByRole("button", { name: "Datentyp von Spalte 3: Freier Text" })).toBeVisible();

  // Reihenfolge per Alt+Pfeil im Titelfeld, Fokus bleibt
  await dialog.getByRole("textbox", { name: "Titel von Spalte 3" }).focus();
  await page.keyboard.press("Alt+ArrowUp");
  await expect(dialog.getByRole("textbox", { name: "Titel von Spalte 2" })).toHaveValue("Ort");
  await expect(dialog.getByRole("textbox", { name: "Titel von Spalte 2" })).toBeFocused();
  // «⋯»-Menü: zurück nach unten
  await dialog.getByRole("button", { name: "Weitere Aktionen für «Ort»" }).click();
  await page.getByRole("menuitem", { name: "Nach unten" }).click();
  await expect(dialog.getByRole("textbox", { name: "Titel von Spalte 3" })).toHaveValue("Ort");

  // Rollen eingeklappt, Standard «Automatisch»
  const advanced = dialog.getByRole("button", { name: /Erweitert: Rollen der Spalten/ });
  await expect(advanced).toHaveAttribute("aria-expanded", "false");
  await expect(advanced).toContainText("Automatisch · Verantwortlich");
  await advanced.click();
  await expect(dialog.getByRole("radiogroup", { name: "Verantwortliche" }).getByRole("radio", { name: /Automatisch/ })).toHaveAttribute("aria-checked", "true");
  await themed(page, "edit");
  await page.setViewportSize({ width: 390, height: 900 });
  await themed(page, "edit");
  await page.setViewportSize({ width: 1440, height: 1000 });
  await dialog.getByRole("button", { name: "Liste speichern" }).click();
  await expect(dialog).toBeHidden();

  // ── 2. Tabellenblock: Umschalter Tabelle | Zuordnung ───────────────────────────────────
  await page.goto("/elements");
  const definitionDialog = page.getByRole("dialog", { name: `Element bearbeiten: ${title}` });
  const blockDialog = page.getByRole("dialog", { name: /Block bearbeiten/ });
  await expect(async () => {
    if (!(await definitionDialog.isVisible())) await page.getByRole("row", { name: new RegExp(title) }).click({ timeout: 10_000 });
    if (!(await blockDialog.isVisible())) await definitionDialog.locator(".element-definition-block-main").first().click({ timeout: 5_000 });
    await expect(blockDialog.getByRole("radiogroup", { name: "Darstellung im Protokoll" })).toBeVisible({ timeout: 5_000 });
  }).toPass({ timeout: 60_000 });
  const displayGroup = blockDialog.getByRole("radiogroup", { name: "Darstellung im Protokoll" });
  await expect(displayGroup.getByRole("radio", { name: "Zuordnung" })).toHaveAttribute("aria-checked", "true");
  await expect(blockDialog.getByRole("switch", { name: "Offene hervorheben" })).toBeChecked();
  await expect(blockDialog.getByRole("button", { name: /Weitere Anzeigeoptionen/ })).toHaveAttribute("aria-expanded", "false");
  await expect(blockDialog.getByText("1 von 2 besetzt")).toBeVisible();
  await themed(page, "block-assignment", blockDialog);
  // Tastatur: Pfeil wählt «Tabelle», die Vorschau zeigt die Spalten
  await displayGroup.getByRole("radio", { name: "Zuordnung" }).focus();
  await page.keyboard.press("ArrowLeft");
  await expect(displayGroup.getByRole("radio", { name: "Tabelle" })).toHaveAttribute("aria-checked", "true");
  await expect(blockDialog.getByText("1 von 2 besetzt")).toHaveCount(0);
  await themed(page, "block-table", blockDialog);
  await page.keyboard.press("ArrowRight");
  await expect(displayGroup.getByRole("radio", { name: "Zuordnung" })).toHaveAttribute("aria-checked", "true");
  await page.setViewportSize({ width: 390, height: 900 });
  await themed(page, "block-assignment");
  await page.setViewportSize({ width: 1440, height: 1000 });
  await blockDialog.getByRole("button", { name: "Speichern" }).click();
  await expect(blockDialog).toBeHidden();
  const saved = await json(request, "get", `/api/element-definitions/${definition.id}`);
  const savedBlocks = (saved.blocks ?? saved.configuration_json?.blocks) as Array<{ title: string; configuration_json: Record<string, unknown> }>;
  expect(savedBlocks.find((block) => block.title === "Ämtli")?.configuration_json.linked_list_display).toBe("assignment");

  // ── 3. Protokoll: Zuordnung für Ämtli, Tabelle für Material ────────────────────────────
  const protocol = await json(request, "post", "/api/protocols/from-template", { template_id: template.id, protocol_date: new Date().toISOString().slice(0, 10), title: `E2E Listen ${suffix}` });
  await openProtocol(page, protocol.id);
  const assignment = page.locator(".linked-list-block");
  await expect(assignment).toHaveCount(1);
  await expect(assignment.locator(".badge-warning")).toHaveText("Offen");
  const materialTable = page.locator(".structured-list-table").filter({ hasText: "Lagerort" });
  await expect(materialTable).toBeVisible();
  await expect(materialTable.getByText("Keller")).toBeVisible();
  await expect(page.getByText(/von 2 besetzt/)).toHaveCount(1);
  await materialTable.scrollIntoViewIfNeeded();
  await themed(page, "protocol");
  await page.setViewportSize({ width: 390, height: 900 });
  await themed(page, "protocol");
  await page.setViewportSize({ width: 1440, height: 1000 });

  // ── 4. PDF: gleiche Tabellen wie der Export (Ämtli als Zuordnung, Material als Tabelle) ─
  const preview = await json(request, "post", "/api/documents/export/preview", { document_type: "protocol", protocol_id: protocol.id, format: "csv" });
  const tables = preview.tables as Array<{ rows: string[][] }>;
  const aemtliTable = tables.find((table) => table.rows[0]?.includes("Verantwortlich"));
  expect(aemtliTable?.rows[0]).toEqual(["Ämtli", "Ort", "Verantwortlich"]);
  expect(aemtliTable?.rows.find((row) => row[0] === "Getränke")?.[2]).toBe("Offen");
  const materialRows = tables.find((table) => table.rows[0]?.includes("Lagerort"));
  expect(materialRows?.rows[0]).toEqual(["Gegenstand", "Lagerort"]);
  expect(materialRows?.rows.flat()).not.toContain("Offen");
  const pdf = await renderPdf(request, { document_type: "protocol", protocol_id: protocol.id });
  const body = await (await request.get(pdf.content_url)).body();
  expect(body.subarray(0, 5).toString()).toBe("%PDF-");
});
