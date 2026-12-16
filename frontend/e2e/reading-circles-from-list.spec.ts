import { expect, test } from "@playwright/test";

// Lesekreise aus Listen (1.16, L3): Kreis über die Oberfläche an eine Personenspalte binden,
// Verlauf ansehen, Kennzeichen an der Liste; Screenshots Light/Dark, 1440/390.
test("Lesekreis aus Liste: binden, Verlauf und Kennzeichen an der Liste", async ({ page }) => {
  test.setTimeout(120_000);
  const stamp = Date.now();
  const listName = `Gruppen L3 ${stamp}`;
  const circleName = `Technik L3 ${stamp}`;
  const listResponse = await page.request.post("/api/lists", { data: {
    name: listName, description: "Gruppen mit Mitgliedern", is_active: true,
    columns: [{ title: "Gruppe", value_type: "text" }, { title: "Mitglieder", value_type: "participants" }],
  } });
  expect(listResponse.ok()).toBeTruthy();
  const list = await listResponse.json();
  const [groupKey, peopleKey] = [...list.columns].sort((a: { sort_index: number }, b: { sort_index: number }) => a.sort_index - b.sort_index).map((column: { id: string }) => column.id);
  const personResponse = await page.request.post("/api/participants", { data: { display_name: `Lina Kreis ${stamp}` } });
  expect(personResponse.ok()).toBeTruthy();
  const person = await personResponse.json();
  const entry = await page.request.post(`/api/lists/${list.id}/entries`, { data: {
    sort_index: 0, values: { [groupKey]: { text_value: "Technik" }, [peopleKey]: { participant_ids: [person.id] } },
  } });
  expect(entry.ok()).toBeTruthy();
  const circleResponse = await page.request.post("/api/reading-circles", { data: { name: circleName, description: null, members: [] } });
  expect(circleResponse.ok()).toBeTruthy();
  const circle = await circleResponse.json();

  try {
    await page.setViewportSize({ width: 1440, height: 1000 });
    await page.goto("/users/reading-circles");
    await page.getByRole("button", { name: circleName, exact: true }).click();
    const dialog = page.getByRole("dialog", { name: "Lesekreis bearbeiten" });
    await expect(dialog).toBeVisible();
    // Tastatur: Schalter mit Leertaste
    await dialog.getByRole("switch", { name: "Personen aus einer Liste oder Matrix übernehmen" }).focus();
    await page.keyboard.press("Space");
    await dialog.getByRole("button", { name: /^Liste/ }).click();
    await page.getByRole("option", { name: listName }).click();
    await dialog.getByRole("button", { name: /^Personenspalte/ }).click();
    await page.getByRole("option", { name: "Mitglieder" }).click();
    await expect(dialog.getByTestId("circle-source-preview")).toContainText("ergibt heute 1 Person");
    await page.screenshot({ path: "test-results/reading-circle-source-light-1440.png", fullPage: true });
    await dialog.getByRole("button", { name: "Speichern" }).click();
    await expect(dialog).toBeHidden();
    await expect(page.getByText(`aus Liste «${listName}»`)).toBeVisible();

    await page.getByRole("button", { name: `Aktionen für «${circleName}»` }).click();
    await page.getByRole("menuitem", { name: "Verlauf" }).click();
    const history = page.getByRole("dialog", { name: `Verlauf von «${circleName}»` });
    await expect(history.getByText("An Liste gebunden")).toBeVisible();
    await expect(history.getByText(`+ ${person.display_name}`)).toBeVisible();
    await page.screenshot({ path: "test-results/reading-circle-history-light-1440.png", fullPage: true });
    await page.keyboard.press("Escape");
    await expect(history).toBeHidden();

    for (const theme of ["light", "dark"]) {
      for (const width of [1440, 390]) {
        await page.setViewportSize({ width, height: 1000 });
        await page.evaluate((value) => localStorage.setItem("hocx-theme", value), theme);
        await page.goto("/users/reading-circles");
        await expect(page.getByText(`aus Liste «${listName}»`)).toBeVisible();
        await page.getByRole("button", { name: circleName, exact: true }).click();
        await expect(page.getByRole("list", { name: "Personen aus der Liste" })).toContainText(person.display_name);
        await page.screenshot({ path: `test-results/reading-circle-dialog-${theme}-${width}.png`, fullPage: true });
        await page.keyboard.press("Escape");
        if (width === 1440) {
          await page.goto("/lists");
          await page.getByRole("tab", { name: new RegExp(listName) }).click();
          await expect(page.getByTestId("list-circle-badge")).toContainText(`Steuert Lesekreise: ${circleName}`);
          await page.screenshot({ path: `test-results/list-circle-badge-${theme}-${width}.png`, fullPage: true });
        }
      }
    }
  } finally {
    await page.request.delete(`/api/reading-circles/${circle.id}/source`);
    await page.request.delete(`/api/reading-circles/${circle.id}`);
    await page.request.delete(`/api/lists/${list.id}`);
    await page.request.delete(`/api/participants/${person.id}`);
  }
});
