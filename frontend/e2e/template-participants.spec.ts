import { expect, test, type APIRequestContext, type Page } from "@playwright/test";

// «Teilnehmende wählen» in der Sitzungsvorlage (1.16): Suche, Filter, Auswahl und Anwesenheit je Zeile
// nur per Tastatur, Speichern im Fuss, Rückfrage beim Schliessen mit Änderungen. Screenshots
// (Light/Dark, 1440 und 390 px) unter test-results/template-participants/.

const SHOTS = "test-results/template-participants";

async function post(request: APIRequestContext, path: string, data: unknown) {
  const response = await request.post(path, { data });
  expect(response.ok(), `POST ${path}: ${await response.text()}`).toBeTruthy();
  return response.json();
}

async function setTheme(page: Page, theme: "light" | "dark") {
  await page.evaluate((value) => document.documentElement.setAttribute("data-theme", value), theme);
}

test("Teilnehmende wählen: per Tastatur filtern, auswählen, Anwesenheit umschalten und speichern", async ({ request, page }) => {
  test.setTimeout(120_000);
  const suffix = Date.now();
  const make = (first: string, last: string, email: string | null) =>
    post(request, "/api/participants", { display_name: `${first} ${last} ${suffix}`, first_name: first, last_name: last, email });
  const anna = await make("Anna", "Bucher", `e2e-tn-anna-${suffix}@example.invalid`);
  const beat = await make("Beat", "Gisler", `e2e-tn-beat-${suffix}@example.invalid`);
  await make("Carla", "Imhof", null);
  const template = await post(request, "/api/templates", { name: `E2E Teilnehmende ${suffix}`, auto_create_next_protocol: false });
  const assigned = await request.put(`/api/templates/${template.id}/participants`, {
    data: { participants: [{ participant_id: anna.id, exclude_from_attendance: false }] },
  });
  expect(assigned.ok(), await assigned.text()).toBeTruthy();

  await page.setViewportSize({ width: 1440, height: 900 });
  await page.goto(`/templates/${template.id}`);
  await page.getByRole("button", { name: /^Teilnehmende/ }).click();
  const dialog = page.getByRole("dialog", { name: "Teilnehmende wählen" });
  await expect(dialog).toBeVisible();

  // Suche hat den Fokus: auf die drei Testpersonen eingrenzen
  const search = dialog.getByPlaceholder("Name oder E-Mail suchen");
  await expect(search).toBeFocused();
  await page.keyboard.type(String(suffix));
  await expect(dialog.getByRole("listitem")).toHaveCount(3);
  await expect(dialog.getByText("keine E-Mail")).toBeVisible();

  // Filter per Tastatur: Tab zum Filter, Pfeil rechts = «Ausgewählt»
  await page.keyboard.press("Tab");
  await page.keyboard.press("Tab");
  await expect(dialog.getByRole("tab", { name: /^Alle/ })).toBeFocused();
  await page.keyboard.press("ArrowRight");
  await expect(dialog.getByRole("tab", { name: /^Ausgewählt/ })).toHaveAttribute("aria-selected", "true");
  await expect(dialog.getByRole("listitem")).toHaveCount(1);
  await page.keyboard.press("ArrowRight");
  await expect(dialog.getByRole("listitem")).toHaveCount(2);

  // Beat per Leertaste auswählen (verlässt damit «Nicht ausgewählt»), dann in «Alle» per Tab auf
  // seinen Anwesenheits-Umschalter und ausschalten
  const beatBox = dialog.getByRole("checkbox", { name: new RegExp(`Beat Gisler ${suffix}`) });
  await beatBox.focus();
  await page.keyboard.press("Space");
  await expect(dialog.getByRole("listitem")).toHaveCount(1);
  await dialog.getByRole("tab", { name: /^Nicht ausgewählt/ }).focus();
  await page.keyboard.press("Home");
  await expect(dialog.getByRole("tab", { name: /^Alle/ })).toHaveAttribute("aria-selected", "true");
  await expect(beatBox).toBeChecked();
  const beatAttendance = dialog.getByRole("button", { name: `Beat Gisler ${suffix} in der Anwesenheitskontrolle` });
  await beatBox.focus();
  await page.keyboard.press("Tab");
  await expect(beatAttendance).toBeFocused();
  await page.keyboard.press("Enter");
  await expect(beatAttendance).toHaveAttribute("aria-pressed", "false");
  await expect(beatAttendance).toContainText("Ohne Anwesenheit");
  await expect(dialog.getByText("1 Änderung")).toBeVisible();

  for (const theme of ["light", "dark"] as const) {
    await setTheme(page, theme);
    await page.waitForTimeout(200);
    await page.screenshot({ path: `${SHOTS}/dialog-1440-${theme}.png` });
  }
  // Offener Dialog hält die Desktop-Ansicht: so zeigt er sich bei 390 px
  await page.setViewportSize({ width: 390, height: 844 });
  for (const theme of ["light", "dark"] as const) {
    await setTheme(page, theme);
    await page.waitForTimeout(200);
    await page.screenshot({ path: `${SHOTS}/dialog-390-${theme}.png` });
  }
  await page.setViewportSize({ width: 1440, height: 900 });
  await setTheme(page, "light");

  // Escape mit Änderungen fragt nach; «Weiter bearbeiten» lässt den Dialog offen
  await page.keyboard.press("Escape");
  const confirmDialog = page.getByRole("alertdialog");
  await expect(confirmDialog).toBeVisible();
  await page.screenshot({ path: `${SHOTS}/verwerfen-1440-light.png` });
  await page.getByRole("button", { name: "Weiter bearbeiten" }).click();
  await expect(dialog).toBeVisible();

  // Leerer Zustand der Suche
  await search.fill(`xyz-${suffix}`);
  await expect(dialog.getByText("Niemand gefunden")).toBeVisible();
  await page.screenshot({ path: `${SHOTS}/leer-1440-light.png` });
  await dialog.getByRole("button", { name: "Suche zurücksetzen" }).click();

  // Speichern per Tastatur
  const save = dialog.getByRole("button", { name: "Speichern" });
  await save.focus();
  await page.keyboard.press("Enter");
  await expect(dialog).toBeHidden();
  const saved = (await (await request.get(`/api/templates/${template.id}/participants`)).json()) as { id: string; exclude_from_attendance?: boolean }[];
  expect(saved.map((entry) => entry.id).sort()).toEqual([anna.id, beat.id].sort());
  expect(saved.find((entry) => entry.id === beat.id)?.exclude_from_attendance).toBe(true);
});
