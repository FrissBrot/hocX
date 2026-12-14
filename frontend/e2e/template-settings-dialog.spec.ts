import { expect, test, type Page } from "@playwright/test";

// Vorlagen-Einstellungen (1.16): Bereiche, Standardmuster «Pro Zyklus» für neue Vorlagen, Vorschlag
// mit «Übernehmen» für bestehende Vorlagen mit leeren Feldern, Live-Vorschau aus dem Backend,
// unbekannte Platzhalter, Rückfrage beim Verwerfen. Screenshots Light/Dark, 1440 und 390 px.

async function openSettings(page: Page, templateId: string, width: number) {
  await page.goto(`/templates/${templateId}`);
  if (width > 900) {
    await page.locator(".session-studio-header-actions").getByRole("button", { name: "Einstellungen" }).click();
  } else {
    await page.getByRole("button", { name: /Protokollnummer-Muster/ }).click();
  }
  const dialog = page.getByRole("dialog");
  await expect(dialog.getByRole("tablist", { name: "Bereiche" })).toBeVisible({ timeout: 60_000 });
  return dialog;
}

test("Vorlagen-Einstellungen: Standardmuster, Vorschau, Platzhalter und Verwerfen", async ({ page }) => {
  test.setTimeout(240_000);
  const stamp = Date.now();
  // Neue Vorlage bekommt das Schema «Pro Zyklus»
  const created = await (await page.request.post("/api/templates", { data: { name: `E2E Vorstand ${stamp}` } })).json();
  expect(created.protocol_number_pattern).toBe("[cycle_yyyy_start]/[n_cycle]");
  expect(created.title_pattern).toBe("{vorlage} {n_cycle} – {date:DD.MM.YYYY}");
  // Bestehende Vorlage mit leeren Feldern (wie vor 1.16): bleibt leer, Dialog schlägt vor
  const legacy = await (await page.request.post("/api/templates", { data: { name: `E2E Alt ${stamp}` } })).json();
  const cleared = await page.request.patch(`/api/templates/${legacy.id}`, { data: { protocol_number_pattern: null, title_pattern: null } });
  expect(cleared.ok()).toBeTruthy();
  // Speichern mit unbekanntem Platzhalter: 422 mit dem Token
  const rejected = await page.request.patch(`/api/templates/${legacy.id}`, { data: { title_pattern: "Sitzung {datum}" } });
  expect(rejected.status()).toBe(422);
  expect((await rejected.json()).detail.token).toBe("{datum}");

  try {
    await page.setViewportSize({ width: 1440, height: 1000 });
    let dialog = await openSettings(page, legacy.id, 1440);
    await dialog.getByRole("tab", { name: /Nummer & Titel/ }).click();
    await expect(dialog.getByText(/^\d{4}\/\d+$/).first()).toBeVisible();
    await dialog.getByRole("button", { name: "Vorschlag für die Protokollnummer übernehmen" }).click();
    await expect(dialog.getByLabel(/^Protokollnummer/)).toHaveValue("[cycle_yyyy_start]/[n_cycle]");
    await expect(dialog.getByText("1 Bereich geändert")).toBeVisible();

    // Kleinschreibung gilt, Unbekanntes wird sofort markiert und lässt sich ersetzen
    const title = dialog.getByLabel(/^Titel/);
    await title.fill("1. Sitzung vom {date:dd.mm.yyyy} {datum}");
    await expect(dialog.getByText("Unbekannter Platzhalter {datum}. Meinst du {date:DD.MM.YYYY}?")).toBeVisible();
    await expect(title).toHaveAttribute("aria-invalid", "true");
    await dialog.getByRole("button", { name: "{datum} durch {date:DD.MM.YYYY} ersetzen" }).click();
    await expect(title).not.toHaveAttribute("aria-invalid", "true");
    await expect(dialog.getByText(/^1\. Sitzung vom \d{2}\.\d{2}\.\d{4} \d{2}\.\d{2}\.\d{4}$/).first()).toBeVisible();

    // Alle Platzhalter mit Beispielwerten aus dem Backend
    await dialog.getByRole("button", { name: "Alle Platzhalter ansehen" }).click();
    await expect(dialog.getByRole("cell", { name: "[vorlage]" })).toBeVisible();

    // Schliessen mit Änderungen fragt nach; «Weiter bearbeiten» behält den Entwurf
    await dialog.getByRole("button", { name: "Abbrechen" }).click();
    const confirmDialog = page.getByRole("alertdialog", { name: "Änderungen verwerfen?" });
    await expect(confirmDialog.getByText(/«Nummer & Titel»/)).toBeVisible();
    await confirmDialog.getByRole("button", { name: "Weiter bearbeiten" }).click();
    await expect(dialog.getByLabel(/^Protokollnummer/)).toHaveValue("[cycle_yyyy_start]/[n_cycle]");

    // Tastatur: Bereiche mit Pfeiltasten
    await dialog.getByRole("tab", { name: /Nummer & Titel/ }).focus();
    await page.keyboard.press("ArrowDown");
    await expect(dialog.getByRole("tab", { name: /Zugriff/ })).toHaveAttribute("aria-selected", "true");

    const saved = page.waitForResponse((response) => response.url().endsWith(`/api/templates/${legacy.id}`) && response.request().method() === "PATCH");
    await dialog.getByRole("button", { name: "Speichern" }).click();
    expect((await saved).ok()).toBeTruthy();
    const stored = await (await page.request.get(`/api/templates/${legacy.id}`)).json();
    expect(stored.protocol_number_pattern).toBe("[cycle_yyyy_start]/[n_cycle]");
    expect(stored.title_pattern).toBe("1. Sitzung vom {date:dd.mm.yyyy} {date:DD.MM.YYYY}");

    // Screenshots der neuen Vorlage, je Bereich Nummer & Titel und Zugriff
    for (const width of [1440, 390]) {
      for (const theme of ["light", "dark"]) {
        await page.setViewportSize({ width, height: width > 900 ? 1000 : 844 });
        await page.goto(`/templates/${created.id}`);
        await page.evaluate((value) => localStorage.setItem("hocx-theme", value), theme);
        dialog = await openSettings(page, created.id, width);
        await dialog.getByRole("tab", { name: /Nummer & Titel/ }).click();
        await expect(dialog.getByText(/^\d{4}\/\d+$/).first()).toBeVisible();
        await page.screenshot({ path: `test-results/template-settings-numbering-${theme}-${width}.png` });
        await dialog.getByRole("tab", { name: /Zugriff/ }).click();
        await expect(dialog.getByRole("radiogroup")).toBeVisible();
        await page.screenshot({ path: `test-results/template-settings-access-${theme}-${width}.png` });
        await dialog.getByRole("tab", { name: /Allgemein/ }).click();
        await dialog.getByLabel(/^Name der Vorlage/).fill("");
        await dialog.getByRole("button", { name: "Speichern" }).click();
        await expect(dialog.getByText("Gib der Vorlage einen Namen.")).toBeVisible();
        await page.screenshot({ path: `test-results/template-settings-error-${theme}-${width}.png` });
      }
    }
  } finally {
    await page.request.delete(`/api/templates/${created.id}`);
    await page.request.delete(`/api/templates/${legacy.id}`);
  }
});
