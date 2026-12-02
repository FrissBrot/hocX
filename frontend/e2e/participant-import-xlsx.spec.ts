import { expect, test } from "@playwright/test";

import { buildXlsx } from "./xlsx-fixture";

// Mitglieder-Import aus Excel mit Spaltenzuordnung (hocX 1.11, components/import/column-mapping-modal.tsx).
// Die .xlsx entsteht zur Laufzeit; der ganze Ablauf läuft per Tastatur.
test("Mitglieder aus XLSX importieren: Vorschlag, Zuordnung per Tastatur, Import", async ({ page, request }) => {
  test.setTimeout(90_000);
  const suffix = `${Date.now()}`;
  const first = [`Xa${suffix}`, `Xb${suffix}`];
  const file = buildXlsx([
    ["Prénom", "Nom", "Pfadiname", "Courriel", "Bemerkung"],
    [first[0], "Import", `Fuchs${suffix}`, `xlsx-a-${suffix}@example.invalid`, "egal"],
    [first[1], "Import", "", "", ""],
  ]);
  const createdIds: string[] = [];
  try {
    await page.goto("/participants");
    const openButton = page
      .getByRole("button", { name: "Import (CSV/Excel)", exact: true })
      .or(page.getByRole("button", { name: "Liste importieren", exact: true }));
    await openButton.first().focus();
    await page.keyboard.press("Enter");

    const dialog = page.getByRole("dialog", { name: "Mitglieder importieren" });
    await expect(dialog).toBeVisible();

    // «Datei wählen» ist ein Button: Enter öffnet die Dateiauswahl
    const chooseButton = dialog.getByRole("button", { name: "Datei wählen", exact: true });
    await chooseButton.focus();
    const chooserPromise = page.waitForEvent("filechooser");
    await page.keyboard.press("Enter");
    const chooser = await chooserPromise;
    await chooser.setFiles({ name: "mitglieder.xlsx", mimeType: "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet", buffer: file });

    // Vorschlag aus den französischen Spaltennamen: Pfadiname wird Anzeigename
    await expect(dialog.getByText("2 neu", { exact: true })).toBeVisible({ timeout: 20_000 });
    await expect(dialog.getByText(`Fuchs${suffix}`, { exact: true })).toBeVisible();
    const nicknameSelect = dialog.getByRole("button", { name: /Übername \/ Pfadiname/ });
    await expect(nicknameSelect).toHaveText(/Pfadiname/);

    // Tastaturschritt: Übername auf «nicht zuordnen» stellen -> Anzeigename aus Vor- und Nachname
    await nicknameSelect.focus();
    await page.keyboard.press("ArrowDown");
    await expect(page.locator(":focus")).toHaveAttribute("role", "combobox");
    await page.keyboard.press("Home");
    await page.keyboard.press("Enter");
    await expect(nicknameSelect).toBeFocused();
    await expect(dialog.getByText(`${first[0]} Import`, { exact: true })).toBeVisible({ timeout: 20_000 });
    await expect(dialog.getByText(`Fuchs${suffix}`, { exact: true })).toHaveCount(0);

    const importButton = dialog.getByRole("button", { name: "2 Einträge importieren", exact: true });
    await expect(importButton).toBeEnabled();
    await importButton.focus();
    await page.keyboard.press("Enter");

    const result = page.getByRole("dialog", { name: "Import abgeschlossen" });
    await expect(result).toBeVisible({ timeout: 20_000 });
    await expect(result.getByText("2 importiert", { exact: true })).toBeVisible();
    await page.keyboard.press("Escape");
    await expect(result).not.toBeVisible();

    const people: { id: string; display_name: string; email: string | null }[] = await (await request.get("/api/participants?limit=2000")).json();
    const imported = people.filter((person) => person.display_name.endsWith(" Import") && first.some((name) => person.display_name.startsWith(name)));
    createdIds.push(...imported.map((person) => person.id));
    expect(imported.map((person) => person.display_name).sort()).toEqual([`${first[0]} Import`, `${first[1]} Import`]);
    expect(imported.find((person) => person.display_name === `${first[0]} Import`)?.email).toBe(`xlsx-a-${suffix}@example.invalid`);

    // Gleiche Datei nochmals: alles Dubletten, nichts wird angelegt
    const again = await request.post("/api/participants/import", {
      multipart: {
        file: { name: "mitglieder.xlsx", mimeType: "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet", buffer: file },
        column_map: JSON.stringify({ first_name: "Prénom", last_name: "Nom", nickname: "", email: "Courriel" }),
      },
    });
    expect(again.ok(), await again.text()).toBeTruthy();
    const againBody = await again.json();
    expect(againBody.imported).toHaveLength(0);
    expect(againBody.duplicates).toHaveLength(2);
  } finally {
    for (const id of createdIds) await request.delete(`/api/participants/${id}`);
  }
});
