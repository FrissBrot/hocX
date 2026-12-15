import { expect, test } from "@playwright/test";

// Lesekreise aus Listen mit Filter über eine Auswahl-Option (1.17, Listen L3): Option wählen,
// Vorschau, Speichern; gespeichert wird die ID der Option. Light/Dark, 1440/390.
type Column = { id: string; title: string; sort_index: number; config?: { options?: { id: string; label: string }[] } };

test("Lesekreis aus Liste: Filter über Auswahl-Option bindet an die Option", async ({ page }) => {
  test.setTimeout(120_000);
  const stamp = Date.now();
  const listName = `Gruppen L3 Option ${stamp}`;
  const circleName = `Technik Option ${stamp}`;
  const listResponse = await page.request.post("/api/lists", { data: {
    name: listName, description: "Gruppen mit Bereich", is_active: true,
    columns: [
      { title: "Gruppe", value_type: "text" },
      { title: "Mitglieder", value_type: "participants" },
      { title: "Bereich", value_type: "choice", config: { options: [{ label: "Technik" }, { label: "Leitung" }] } },
    ],
  } });
  expect(listResponse.ok()).toBeTruthy();
  const list = await listResponse.json();
  const columns = [...list.columns].sort((a: Column, b: Column) => a.sort_index - b.sort_index) as Column[];
  const [groupKey, peopleKey, areaKey] = columns.map((column) => column.id);
  const [tech, lead] = columns[2].config!.options!;
  const people = [];
  for (const name of ["Lina", "Mona"]) {
    const response = await page.request.post("/api/participants", { data: { display_name: `${name} Option ${stamp}` } });
    expect(response.ok()).toBeTruthy();
    people.push(await response.json());
  }
  for (const [index, [label, person, option]] of ([["TK", people[0], tech], ["Leitung", people[1], lead]] as const).entries()) {
    const entry = await page.request.post(`/api/lists/${list.id}/entries`, { data: {
      sort_index: index, values: { [groupKey]: { text_value: label }, [peopleKey]: { participant_ids: [person.id] }, [areaKey]: { option_id: option.id } },
    } });
    expect(entry.ok()).toBeTruthy();
  }
  const circleResponse = await page.request.post("/api/reading-circles", { data: { name: circleName, description: null, members: [] } });
  expect(circleResponse.ok()).toBeTruthy();
  const circle = await circleResponse.json();

  try {
    await page.setViewportSize({ width: 1440, height: 1000 });
    await page.goto("/users/reading-circles");
    await page.getByRole("button", { name: circleName, exact: true }).click();
    const dialog = page.getByRole("dialog", { name: "Lesekreis bearbeiten" });
    // Tastatur: Schalter mit Leertaste (wie reading-circles-from-list.spec.ts)
    await dialog.getByRole("switch", { name: "Personen aus einer Liste oder Matrix übernehmen" }).focus();
    await page.keyboard.press("Space");
    await dialog.getByRole("button", { name: /^Liste/ }).click();
    await page.getByRole("option", { name: listName }).click();
    await dialog.getByRole("button", { name: /^Personenspalte/ }).click();
    await page.getByRole("option", { name: "Mitglieder" }).click();
    await dialog.getByRole("button", { name: /^Nur Einträge mit/ }).click();
    await page.getByRole("option", { name: "Bereich" }).click();
    // Tastatur: Option im Select wählen
    await dialog.getByRole("combobox", { name: /^Option/ }).selectOption(tech.id);
    await expect(dialog.getByTestId("circle-source-preview")).toContainText("ergibt heute 1 Person");
    await dialog.getByRole("button", { name: "Speichern" }).click();
    await expect(dialog).toBeHidden();

    // Gespeichert ist die ID der Option, nicht ihr Text (Umbenennen prüft der Backend-Test)
    const sources = await (await page.request.get("/api/reading-circle-sources")).json();
    const source = sources.find((item: { circles: { id: string }[] }) => item.circles.some((ref) => ref.id === circle.id));
    expect(source.filter_option_id).toBe(tech.id);
    expect(source.filter_value).toBeNull();

    for (const theme of ["light", "dark"]) {
      for (const width of [1440, 390]) {
        await page.setViewportSize({ width, height: 1000 });
        await page.evaluate((value) => localStorage.setItem("hocx-theme", value), theme);
        await page.goto("/users/reading-circles");
        await page.getByRole("button", { name: circleName, exact: true }).click();
        const opened = page.getByRole("dialog", { name: "Lesekreis bearbeiten" });
        await expect(opened.getByRole("combobox", { name: /^Option/ })).toHaveValue(tech.id);
        await expect(page.getByRole("list", { name: "Personen aus der Liste" })).toContainText(people[0].display_name);
        await expect(page.getByRole("list", { name: "Personen aus der Liste" })).not.toContainText(people[1].display_name);
        await page.screenshot({ path: `test-results/reading-circle-option-${theme}-${width}.png`, fullPage: true });
        await page.keyboard.press("Escape");
      }
    }
  } finally {
    await page.request.delete(`/api/reading-circles/${circle.id}/source`);
    await page.request.delete(`/api/reading-circles/${circle.id}`);
    await page.request.delete(`/api/lists/${list.id}`);
    for (const person of people) await page.request.delete(`/api/participants/${person.id}`);
  }
});
