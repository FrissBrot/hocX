import { test, expect, type Page } from "@playwright/test";

// Listen-Feldtypen (1.17, L2): Zahl/Datum/Auswahl/Ja-Nein bearbeiten, Pflicht (neue Zeile erst
// vollständig, Bestand «fehlt»), Summe, Sortieren/Filtern und Option löschen mit Umhängen.
type Column = { id: string; title: string; sort_index: number; config?: { options?: { id: string; label: string }[] } };

async function createList(page: Page) {
  const name = `Material ${Date.now()}`;
  const response = await page.request.post("/api/lists", { data: {
    name, description: "Feldtypen", is_active: true,
    columns: [
      { title: "Name", value_type: "text" },
      { title: "Betrag", value_type: "number", config: { decimals: 2, unit: "CHF" } },
      { title: "Frist", value_type: "date" },
      { title: "Stufe", value_type: "choice", config: { options: [{ label: "Wölfe" }, { label: "Pfadi" }] } },
      { title: "Bezahlt", value_type: "boolean" },
    ],
  } });
  expect(response.ok()).toBeTruthy();
  const definition = await response.json();
  const columns = [...definition.columns].sort((a: Column, b: Column) => a.sort_index - b.sort_index) as Column[];
  const key = Object.fromEntries(columns.map((column) => [column.title, column.id]));
  const [wolf, pfadi] = columns[3].config!.options!;
  const rows = [
    { [key.Name]: { text_value: "Zelt" }, [key.Betrag]: { number_value: "1234.5" }, [key.Frist]: { date_value: "2026-12-14" }, [key.Stufe]: { option_id: pfadi.id }, [key.Bezahlt]: { bool_value: true } },
    { [key.Name]: { text_value: "Seil" }, [key.Betrag]: { number_value: "9" }, [key.Stufe]: { option_id: wolf.id } },
    { [key.Betrag]: { number_value: "10" } },
  ];
  for (const [index, values] of rows.entries()) {
    const entry = await page.request.post(`/api/lists/${definition.id}/entries`, { data: { sort_index: (index + 1) * 10, values } });
    expect(entry.ok()).toBeTruthy();
  }
  // Pflicht erst nachträglich: der dritte Eintrag bleibt als Bestand ohne Namen
  const required = await page.request.patch(`/api/lists/${definition.id}/columns/${key.Name}`, { data: { is_required: true } });
  expect(required.ok()).toBeTruthy();
  return { definition, name, key, wolf, pfadi };
}

const table = (page: Page) => page.locator(".list-manager-table-shell table");
const bodyRows = (page: Page) => table(page).locator("tbody tr");

test("Listen: Feldtypen, Pflicht, Summe, Sortieren/Filtern und Option löschen", async ({ page }) => {
  test.setTimeout(120_000);
  const { definition, name, key, wolf } = await createList(page);
  try {
    await page.setViewportSize({ width: 1440, height: 1000 });
    await page.goto("/lists");
    await page.getByRole("tab", { name: new RegExp(name) }).click();

    // Darstellung, Summe und Pflicht-Markierung im Bestand
    const totals = table(page).locator(".structured-list-totals");
    await expect(totals).toContainText("Summe (3 Einträge)");
    await expect(totals).toContainText("1’253.50 CHF");
    await expect(table(page).getByText("fehlt")).toHaveCount(1);
    await expect(table(page).getByRole("columnheader", { name: /Name/ }).getByTitle("Pflichtfeld")).toBeVisible();

    // Zahl im Schweizer Format bearbeiten: ungültig bleibt ungespeichert, gültig mit Enter
    const amount = bodyRows(page).nth(1).getByRole("textbox", { name: "Betrag" });
    await amount.fill("12 kg");
    await amount.press("Tab");
    await expect(amount).toHaveAttribute("aria-invalid", "true");
    const saved = page.waitForResponse((response) => response.url().includes("/api/list-entries/") && response.request().method() === "PATCH");
    await amount.fill("1 000,5");
    await amount.press("Enter");
    expect((await saved).ok()).toBeTruthy();
    await expect(totals).toContainText("2’245.00 CHF");

    // Sortieren per Spaltenkopf (Tastatur): Betrag aufsteigend -> 10, 1000.5, 1234.5
    await table(page).getByRole("button", { name: /^Betrag/ }).focus();
    await page.keyboard.press("Enter");
    await expect(bodyRows(page).nth(0).getByRole("textbox", { name: "Betrag" })).toHaveValue("10.00");
    await expect(bodyRows(page).nth(2).getByRole("textbox", { name: "Betrag" })).toHaveValue("1’234.50");

    // Filter nach Option und unvollständige Einträge
    await page.getByRole("combobox", { name: "Einträge filtern" }).selectOption({ label: "Stufe: Pfadi" });
    await expect(bodyRows(page)).toHaveCount(1);
    await expect(totals).toContainText("Summe (1 Eintrag)");
    await page.getByRole("combobox", { name: "Einträge filtern" }).selectOption({ label: "Alle Einträge" });
    await page.getByRole("button", { name: "1 unvollständig" }).click();
    await expect(bodyRows(page)).toHaveCount(1);
    await page.getByRole("button", { name: "1 unvollständig" }).click();

    // Neue Zeile: erst mit Pflichtfeld gespeichert
    await page.getByRole("button", { name: /Eintrag hinzufügen/ }).click();
    const newRow = table(page).locator("tr.event-row-new");
    await newRow.getByRole("textbox", { name: "Betrag" }).fill("5");
    await newRow.getByRole("textbox", { name: "Betrag" }).press("Tab");
    await expect(table(page).getByRole("status")).toContainText("Pflichtfelder ausgefüllt sind: Name");
    const created = page.waitForResponse((response) => response.url().endsWith(`/api/lists/${definition.id}/entries`) && response.request().method() === "POST");
    await newRow.getByPlaceholder("Wert").first().fill("Blache");
    expect((await created).ok()).toBeTruthy();
    await expect(totals).toContainText("Summe (4 Einträge)");

    for (const theme of ["light", "dark"]) {
      for (const width of [1440, 390]) {
        await page.setViewportSize({ width, height: 1000 });
        await page.evaluate((value) => localStorage.setItem("hocx-theme", value), theme);
        await page.reload();
        if (width === 1440) await page.getByRole("tab", { name: new RegExp(name) }).click();
        else await page.getByRole("button", { name: new RegExp(name) }).first().click().catch(() => undefined);
        await page.screenshot({ path: `test-results/lists-fields-${theme}-${width}.png`, fullPage: true });
      }
    }
    await page.setViewportSize({ width: 1440, height: 1000 });
    await page.evaluate(() => localStorage.setItem("hocx-theme", "light"));
    await page.reload();
    await page.getByRole("tab", { name: new RegExp(name) }).click();

    // Option «Pfadi» entfernen, die noch gewählt ist: Anzahl, umhängen auf «Wölfe»
    await page.locator('[data-help-id="lists.columns"]').getByRole("button").click();
    await page.getByRole("menuitem", { name: "Bearbeiten" }).click();
    const dialog = page.getByRole("dialog", { name: "Liste bearbeiten" });
    await dialog.getByRole("button", { name: "Option «Pfadi» entfernen" }).click();
    const removed = dialog.getByRole("group", { name: "Entfernte Optionen, die noch gewählt sind" });
    await expect(removed).toContainText("«Pfadi» ist in 1 Eintrag gewählt.");
    await removed.getByRole("combobox", { name: "Werte von «Pfadi»" }).selectOption({ label: "Auf «Wölfe» umhängen" });
    await removed.scrollIntoViewIfNeeded();
    await page.screenshot({ path: "test-results/lists-fields-option-delete-light-1440.png" });
    await dialog.getByRole("button", { name: "Speichern" }).click();
    await expect(dialog).toBeHidden();
    const entries = await (await page.request.get(`/api/lists/${definition.id}/entries`)).json();
    const zelt = entries.find((entry: { values: Record<string, { text_value?: string }> }) => entry.values[key.Name]?.text_value === "Zelt");
    expect(zelt.values[key.Stufe]).toEqual({ option_id: wolf.id });
  } finally {
    await page.request.delete(`/api/lists/${definition.id}`);
  }
});
