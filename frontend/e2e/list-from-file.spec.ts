import { expect, type Page, test } from "@playwright/test";

import { buildXlsx } from "./xlsx-fixture";

// Neue Liste aus Datei (hocX 1.16, components/lists/list-from-file-dialog.tsx): Datei wählen,
// Vorschlag der Spalten ändern (Name per Tastatur, Spalte weglassen), Liste anlegen und füllen.
// Die Dateien entstehen zur Laufzeit; nur Testdaten des E2E-Stacks.

type ListRead = { id: string; name: string; columns: { id: string; title: string; value_type: string }[] };
type EntryRead = { values: Record<string, { text_value?: string; number_value?: number | string }> };

async function openFromFileDialog(page: Page) {
  await page.goto("/lists");
  // Ohne Listen steht der Knopf direkt auf der Seite, sonst im Menü «+ Neue Liste»
  const direct = page.getByRole("button", { name: "Aus Datei (CSV/Excel)", exact: true });
  if (!(await direct.isVisible())) {
    const menu = page.getByRole("button", { name: "+ Neue Liste", exact: true });
    await menu.focus();
    await page.keyboard.press("Enter");
    await page.getByRole("menuitem", { name: "Aus Datei (CSV/Excel)", exact: true }).click();
  } else {
    await direct.click();
  }
  const dialog = page.getByRole("dialog", { name: "Neue Liste aus Datei" });
  await expect(dialog).toBeVisible();
  return dialog;
}

for (const format of ["csv", "xlsx"] as const) {
  test(`Neue Liste aus ${format.toUpperCase()}: Vorschlag ändern, anlegen und füllen`, async ({ page, request }) => {
    test.setTimeout(90_000);
    const suffix = `${format}${Date.now()}`;
    const rows = [
      ["Aufgabe", "Menge", "Intern"],
      [`Zelte ${suffix}`, "3", "x"],
      [`Küche ${suffix}`, "12", "y"],
    ];
    const file =
      format === "xlsx"
        ? { name: `Material ${suffix}.xlsx`, mimeType: "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet", buffer: buildXlsx(rows) }
        : { name: `Material ${suffix}.csv`, mimeType: "text/csv", buffer: Buffer.from(rows.map((row) => row.join(";")).join("\n"), "utf8") };
    let createdId: string | null = null;
    try {
      const dialog = await openFromFileDialog(page);
      const chooseButton = dialog.getByRole("button", { name: "Datei wählen", exact: true });
      await chooseButton.focus();
      const chooserPromise = page.waitForEvent("filechooser");
      await page.keyboard.press("Enter");
      await (await chooserPromise).setFiles(file);

      const listName = dialog.getByRole("textbox", { name: "Name der Liste" });
      await expect(listName).toHaveValue(`Material ${suffix}`, { timeout: 20_000 });
      await expect(dialog.getByText("3 von höchstens 20 Spalten übernommen")).toBeVisible();
      await expect(dialog.getByRole("cell", { name: `Zelte ${suffix}` })).toBeVisible();

      // Tastatur: Spalte umbenennen, eine Spalte weglassen
      const title = dialog.getByRole("textbox", { name: "Name der Spalte «Menge»" });
      await title.focus();
      await page.keyboard.press("ControlOrMeta+a");
      await page.keyboard.type("Anzahl");
      const skip = dialog.getByRole("checkbox", { name: "Spalte «Intern» übernehmen" });
      await skip.focus();
      await page.keyboard.press("Space");
      await expect(dialog.getByText("2 von höchstens 20 Spalten übernommen")).toBeVisible();

      const create = dialog.getByRole("button", { name: "Liste mit 2 Einträgen anlegen", exact: true });
      await expect(create).toBeEnabled({ timeout: 20_000 });
      await create.focus();
      await page.keyboard.press("Enter");
      await page.waitForURL(/\/lists\?open=/, { timeout: 20_000 });
      createdId = new URL(page.url()).searchParams.get("open");
      await expect(page.getByRole("tab", { name: new RegExp(`Material ${suffix}`) })).toBeVisible();

      const lists: ListRead[] = await (await request.get("/api/lists")).json();
      const created = lists.find((item) => item.id === createdId)!;
      expect(created.name).toBe(`Material ${suffix}`);
      // Seit 1.17 (L5) erkennt «Aus Datei» Zahlen
      expect(created.columns.map((column) => [column.title, column.value_type])).toEqual([["Aufgabe", "text"], ["Anzahl", "number"]]);
      const entries: EntryRead[] = await (await request.get(`/api/lists/${createdId}/entries`)).json();
      expect(entries.map((entry) => Number(entry.values[created.columns[1].id]?.number_value))).toEqual([3, 12]);
    } finally {
      if (createdId) await request.delete(`/api/lists/${createdId}`);
    }
  });
}
