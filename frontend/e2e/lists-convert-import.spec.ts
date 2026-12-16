import { expect, type Page, test } from "@playwright/test";

// Listen 1.17, L4 und L5: Text-Spalte umwandeln (Hinweis «umwandeln?», Vorschau mit Zählung,
// «Umwandeln und Unpassende leeren») und Import mit Feldtypen (ungültige Zelle, Pflicht fehlt ->
// Zeile ausgelassen, neue Option, Fehlerzeilen herunterladen). Nur Testdaten des E2E-Stacks.

type Column = { id: string; title: string; value_type: string; sort_index: number; config?: { options?: { id: string; label: string }[] } };
type Entry = { values: Record<string, Record<string, unknown>> };

async function createList(page: Page) {
  const name = `Umwandeln ${Date.now()}`;
  const response = await page.request.post("/api/lists", { data: {
    name, description: "L4/L5", is_active: true,
    columns: [
      { title: "Name", value_type: "text", is_required: true },
      { title: "Menge", value_type: "text" },
      { title: "Notiz", value_type: "text" },
      { title: "Stufe", value_type: "choice", config: { options: [{ label: "Wölfe" }] } },
    ],
  } });
  expect(response.ok()).toBeTruthy();
  const definition = await response.json();
  const columns = [...definition.columns].sort((a: Column, b: Column) => a.sort_index - b.sort_index) as Column[];
  const key = Object.fromEntries(columns.map((column) => [column.title, column.id]));
  const rows = [["Zelt", "12", "3"], ["Seil", "3,5", "viel"], ["Blache", "1’200", "7"]];
  for (const [index, [label, menge, notiz]] of rows.entries()) {
    const entry = await page.request.post(`/api/lists/${definition.id}/entries`, { data: { sort_index: (index + 1) * 10, values: {
      [key.Name]: { text_value: label }, [key.Menge]: { text_value: menge }, [key.Notiz]: { text_value: notiz },
    } } });
    expect(entry.ok()).toBeTruthy();
  }
  return { definition, name, key };
}

async function openEdit(page: Page, name: string) {
  await page.goto("/lists");
  await page.getByRole("tab", { name: new RegExp(name) }).click();
  await page.locator('[data-help-id="lists.columns"]').getByRole("button").click();
  await page.getByRole("menuitem", { name: "Bearbeiten" }).click();
  const dialog = page.getByRole("dialog", { name: "Liste bearbeiten" });
  await expect(dialog).toBeVisible();
  return dialog;
}

const entriesOf = async (page: Page, id: string): Promise<Entry[]> => (await page.request.get(`/api/lists/${id}/entries`)).json();

test("Listen: Text-Spalte mit Vorschau umwandeln, Unpassende leeren", async ({ page }) => {
  test.setTimeout(120_000);
  const { definition, name, key } = await createList(page);
  try {
    await page.setViewportSize({ width: 1440, height: 1000 });
    let dialog = await openEdit(page, name);

    // F9: nur ein Hinweis bei «Menge», nichts automatisch
    await expect(dialog.getByText("Diese Spalte sieht nach Zahlen aus – umwandeln?")).toHaveCount(1);
    await dialog.getByRole("button", { name: "In Zahl umwandeln" }).click();
    await expect(dialog.getByText("3 Werte passen")).toBeVisible();

    // «Notiz» per Typ-Menü (Tastatur) auf Zahl: ein Wert passt nicht
    const trigger = dialog.getByRole("button", { name: "Datentyp von Spalte 3: Freier Text" });
    await trigger.focus();
    await page.keyboard.press("ArrowDown");
    await page.getByRole("menuitemradio", { name: /^Zahl/ }).click();
    await expect(dialog.getByText("1 Wert passt nicht")).toBeVisible();
    await expect(dialog.locator(".list-column-conversion-chips")).toContainText("viel");

    for (const theme of ["light", "dark"]) {
      await page.evaluate((value) => document.documentElement.setAttribute("data-theme", value), theme);
      for (const width of [1440, 390]) {
        await page.setViewportSize({ width, height: 1000 });
        await page.screenshot({ path: `test-results/lists-convert-${theme}-${width}.png` });
      }
    }
    await page.evaluate(() => document.documentElement.setAttribute("data-theme", "light"));
    await page.setViewportSize({ width: 1440, height: 1000 });

    // Rückfrage: zuerst Abbrechen -> nichts geändert
    await dialog.getByRole("button", { name: "Speichern" }).click();
    const confirm = page.getByRole("alertdialog", { name: "Spalte umwandeln" });
    await expect(confirm).toContainText("1 von 3 Werten passen nicht und werden geleert");
    await confirm.getByRole("button", { name: "Abbrechen" }).click();
    expect((await entriesOf(page, definition.id))[1].values[key.Notiz]).toEqual({ text_value: "viel" });

    await dialog.getByRole("button", { name: "Speichern" }).click();
    await page.getByRole("alertdialog", { name: "Spalte umwandeln" }).getByRole("button", { name: "Umwandeln und Unpassende leeren" }).click();
    await expect(dialog).toBeHidden();
    const entries = await entriesOf(page, definition.id);
    expect(entries.map((entry) => Number(entry.values[key.Menge]?.number_value))).toEqual([12, 3.5, 1200]);
    expect(entries[1].values[key.Notiz]).toBeUndefined();
    expect(Number(entries[0].values[key.Notiz]?.number_value)).toBe(3);

    // Zurück zu Text: verlustfrei lesbar
    dialog = await openEdit(page, name);
    const menge = dialog.getByRole("button", { name: "Datentyp von Spalte 2: Zahl" });
    await menge.focus();
    await page.keyboard.press("ArrowDown");
    await page.getByRole("menuitemradio", { name: /Freier Text/ }).click();
    await expect(dialog.getByText("3 Werte passen")).toBeVisible();
    await dialog.getByRole("button", { name: "Speichern" }).click();
    await page.getByRole("alertdialog", { name: "Spalte umwandeln" }).getByRole("button", { name: "Umwandeln", exact: true }).click();
    await expect(dialog).toBeHidden();
    expect((await entriesOf(page, definition.id))[2].values[key.Menge]).toEqual({ text_value: "1’200" });
  } finally {
    await page.request.delete(`/api/lists/${definition.id}`);
  }
});

test("Listen: Import mit Feldtypen, Pflicht und Fehlerzeilen-Download", async ({ page }) => {
  test.setTimeout(120_000);
  const { definition, name, key } = await createList(page);
  try {
    // Menge als Zahl, damit der Import Zahlen prüft
    const patched = await page.request.patch(`/api/lists/${definition.id}/columns/${key.Menge}`, { data: { value_type: "number", convert: "clear_failing" } });
    expect(patched.ok()).toBeTruthy();
    await page.setViewportSize({ width: 1440, height: 1000 });
    await page.goto("/lists");
    await page.getByRole("tab", { name: new RegExp(name) }).click();
    await page.locator('[data-help-id="lists.columns"]').getByRole("button").click();
    await page.getByRole("menuitem", { name: "Importieren (CSV/Excel)" }).click();
    const dialog = page.getByRole("dialog", { name: new RegExp(`Einträge importieren: ${name}`) });
    const csv = "Name;Menge;Notiz;Stufe\nZange;2,5;a;Wölfe\nHammer;viel;b;Pfadi\n;4;c;Wölfe\n";
    const chooser = page.waitForEvent("filechooser");
    await dialog.getByRole("button", { name: "Datei wählen", exact: true }).click();
    await (await chooser).setFiles({ name: "import.csv", mimeType: "text/csv", buffer: Buffer.from(csv, "utf8") });

    await expect(dialog.getByText("1 Zelle passt nicht und bleibt leer")).toBeVisible({ timeout: 20_000 });
    await expect(dialog.getByText("1 Zeile ohne Pflichtwert wird ausgelassen")).toBeVisible();
    await expect(dialog.getByText("Keine Zahl – bleibt leer")).toBeVisible();
    await expect(dialog.getByText("Neue Option")).toBeVisible();
    await expect(dialog.getByText("Ausgelassen", { exact: true })).toBeVisible();
    await page.screenshot({ path: "test-results/lists-import-errors-light-1440.png" });

    const download = page.waitForEvent("download");
    await dialog.getByRole("button", { name: "CSV", exact: true }).click();
    const file = await download;
    expect(file.suggestedFilename()).toMatch(/-errors\.csv$/);
    const content = await (await file.createReadStream()).toArray();
    const text = Buffer.concat(content as Buffer[]).toString("utf8");
    expect(text).toContain("keine Zahl");
    expect(text).toContain("Pflichtwert fehlt");

    await dialog.getByRole("button", { name: "2 Zeilen importieren" }).click();
    await expect(dialog).toBeHidden();
    const entries = await entriesOf(page, definition.id);
    const labels = entries.map((entry) => entry.values[key.Name]?.text_value);
    expect(labels).toContain("Zange");
    expect(labels).toContain("Hammer");
    expect(entries).toHaveLength(5);
    const hammer = entries.find((entry) => entry.values[key.Name]?.text_value === "Hammer")!;
    expect(hammer.values[key.Menge]).toBeUndefined();
    const lists = await (await page.request.get("/api/lists")).json();
    const stufe = (lists.find((item: { id: string }) => item.id === definition.id).columns as Column[]).find((column) => column.title === "Stufe")!;
    expect(stufe.config?.options?.map((option) => option.label)).toEqual(["Wölfe", "Pfadi"]);
  } finally {
    await page.request.delete(`/api/lists/${definition.id}`);
  }
});
