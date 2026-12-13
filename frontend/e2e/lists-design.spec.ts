import { test, expect } from "@playwright/test";

test("Stammlisten: Vorschau, Zuordnung, Suche und Unbesetzt-Filter", async ({ page }) => {
  test.setTimeout(90_000);
  const name = `Gruppen ${Date.now()}`;
  const response = await page.request.post("/api/lists", { data: {
    name, description: "Leitende pro Gruppe", is_active: true,
    columns: [{ title: "Gruppe", value_type: "text" }, { title: "Leitende", value_type: "participants" }],
  } });
  expect(response.ok()).toBeTruthy();
  const definition = await response.json();
  const [groupKey, leaderKey] = [...definition.columns].sort((a: { sort_index: number }, b: { sort_index: number }) => a.sort_index - b.sort_index).map((column: { id: string }) => column.id);
  const participantResponse = await page.request.post("/api/participants", { data: { display_name: `Noah Durrer ${Date.now()}` } });
  expect(participantResponse.ok()).toBeTruthy();
  const person = await participantResponse.json();
  for (const [index, label] of ["Wölfe", "Füchse"].entries()) {
    const entry = await page.request.post(`/api/lists/${definition.id}/entries`, { data: {
      sort_index: index, values: { [groupKey]: { text_value: label }, [leaderKey]: { participant_ids: index ? [] : [person.id] } },
    } });
    expect(entry.ok()).toBeTruthy();
  }
  try {
    await page.goto("/lists");
    await page.getByRole("tab", { name: new RegExp(name) }).click();
    await expect(page.getByRole("button", { name: `${person.display_name} entfernen` })).toBeVisible();
    await page.getByRole("button", { name: "1 unbesetzt" }).click();
    await expect(page.locator(".list-manager-table-shell input[value='Wölfe']")).toHaveCount(0);
    await expect(page.locator(".list-manager-table-shell input[value='Füchse']")).toBeVisible();
    await page.getByRole("button", { name: "1 unbesetzt" }).click();
    await page.getByPlaceholder(`In «${name}» suchen`).fill(person.display_name);
    await expect(page.locator(".list-manager-table-shell input[value='Füchse']")).toHaveCount(0);
    await page.getByPlaceholder(`In «${name}» suchen`).fill("");
    for (const theme of ["light", "dark"]) {
      for (const width of [1440, 390]) {
        await page.setViewportSize({ width, height: 1000 });
        // Theme vor dem Reload setzen: nachträglich gesetzt gleicht die App es asynchron ab,
        // rendert neu und schliesst dabei einen schon geöffneten Dialog (CI, Dark-Durchlauf).
        await page.evaluate((value) => localStorage.setItem("hocx-theme", value), theme);
        await page.reload();
        if (width === 1440) {
          await page.getByRole("tab", { name: new RegExp(name) }).click();
          await expect(page.getByRole("button", { name: `${person.display_name} entfernen` })).toBeVisible();
        }
        await page.screenshot({ path: `test-results/lists-${theme}-${width}.png`, fullPage: true });
        if (width === 1440) {
          const dialog = page.getByRole("dialog", { name: "Liste erstellen" });
          // Der E2E-Stack läuft mit `next dev`: Routen, die parallele Worker zum ersten Mal
          // aufrufen, kompilieren nach und lösen per HMR einen Remount aus, der den offenen
          // Dialog schliesst (CI). Öffnen/Auswählen/Screenshot daher als Ganzes wiederholen
          // und nur abbrechen, wenn er danach noch offen ist.
          await expect(async () => {
            // Seit 1.16 (Liste aus Datei) ist «+ Neue Liste» ein Menü: «Leere Liste» öffnet den Dialog
            if (!(await dialog.isVisible())) {
              await page.getByRole("button", { name: "+ Neue Liste", exact: true }).click();
              await page.getByRole("menuitem", { name: "Leere Liste", exact: true }).click({ timeout: 5_000 });
            }
            await expect(dialog).toBeVisible({ timeout: 5_000 });
            // Spalten: Zeile je Spalte mit Titel und Datentyp; dritte Spalte hinzufügen und als Termin wählen
            if ((await dialog.getByRole("button", { name: /^Datentyp von Spalte/ }).count()) < 3) await dialog.getByRole("button", { name: "Spalte hinzufügen" }).click({ timeout: 5_000 });
            // Typ-Menü (1.13): Symbol und Kurzerklärung je Datentyp
            await dialog.getByRole("button", { name: /^Datentyp von Spalte 3:/ }).click({ timeout: 5_000 });
            await page.getByRole("menuitemradio", { name: /Ein Termin/ }).click({ timeout: 5_000 });
            await expect(dialog.locator(".list-definition-preview")).toContainText("Herbstlager", { timeout: 5_000 });
            await page.screenshot({ path: `test-results/lists-dialog-${theme}-${width}.png`, fullPage: true });
          }).toPass({ timeout: 30_000 });
          const cancel = dialog.getByRole("button", { name: "Abbrechen" });
          if (await cancel.isVisible()) await cancel.click({ timeout: 5_000 }).catch(() => undefined);
          await expect(dialog).toBeHidden();
        }
      }
    }
    await page.setViewportSize({ width: 1440, height: 1000 });
    await page.reload();
    await page.getByRole("tab", { name: new RegExp(name) }).click();
    await page.getByRole("button", { name: `${person.display_name} entfernen` }).click();
    await expect(page.getByRole("button", { name: "2 unbesetzt" })).toBeVisible();
    await page.reload();
    await page.getByRole("tab", { name: new RegExp(name) }).click();
    await expect(page.getByRole("button", { name: "2 unbesetzt" })).toBeVisible();
  } finally {
    await page.request.delete(`/api/lists/${definition.id}`);
    await page.request.delete(`/api/participants/${person.id}`);
  }
});
