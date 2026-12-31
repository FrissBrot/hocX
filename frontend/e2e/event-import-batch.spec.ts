import { expect, test, type Page } from "@playwright/test";

// Termine › Import (1.19 I1): Vorschau mit Auswahl, «Gibt es schon», neuer Tag nur nach Rückfrage,
// Teilimport mit Bestätigung, danach «Rückgängig» aus dem Toast. Tastaturschritt: Zeile per
// Leertaste abwählen. Screenshots Light/Dark 1440 px.

async function shot(page: Page, name: string) {
  for (const theme of ["light", "dark"] as const) {
    await page.evaluate((value) => document.documentElement.setAttribute("data-theme", value), theme);
    await page.waitForTimeout(500);
    await page.screenshot({ path: `test-results/event-import-${name}-${theme}-${page.viewportSize()?.width}.png` });
  }
  await page.evaluate(() => document.documentElement.setAttribute("data-theme", "light"));
}

test("Termine teilweise importieren und rückgängig machen", async ({ page }) => {
  test.setTimeout(240_000);
  await page.setViewportSize({ width: 1440, height: 1000 });
  const suffix = `${Date.now()}`;
  const year = new Date().getFullYear() + 2;
  const existing = `E2E Elternabend ${suffix}`;
  const created: string[] = [];
  try {
    const response = await page.request.post("/api/events", { data: { title: existing, event_date: `${year}-03-28` } });
    expect(response.ok(), await response.text()).toBeTruthy();
    created.push((await response.json()).id);

    const csv = [
      "Startdatum;Titel;Tag",
      `14.03.${year};E2E Waldtag ${suffix};`,
      `21.03.${year};E2E Höck ${suffix};E2E-Neu-${suffix}`,
      `28.03.${year};${existing};`,
      `31.02.${year};E2E Kaputt ${suffix};`,
    ].join("\n");

    await page.goto("/events");
    await page.getByRole("button", { name: "Import (CSV/Excel)" }).click();
    const dialog = page.getByRole("dialog", { name: "Termine importieren (CSV/Excel)" });
    const chooser = page.waitForEvent("filechooser");
    await dialog.getByRole("button", { name: "Datei wählen", exact: true }).click();
    await (await chooser).setFiles({ name: "termine.csv", mimeType: "text/csv", buffer: Buffer.from(csv) });

    await expect(dialog.getByText(`Gibt es schon: ${existing}`)).toBeVisible({ timeout: 30_000 });
    await expect(dialog.getByRole("checkbox", { name: "Zeile 4 übernehmen" })).not.toBeChecked();
    await expect(dialog.getByRole("checkbox", { name: "Zeile 5 übernehmen" })).toBeDisabled();
    // Neuer Tag: Import gesperrt, bis entschieden ist
    await expect(dialog.getByRole("button", { name: "2 Termine übernehmen" })).toBeDisabled();
    await expect(dialog.getByText(`1 Entscheid fehlt noch: Wähle, was mit dem Tag «E2E-Neu-${suffix}» geschieht.`)).toBeVisible();
    await dialog.getByRole("radio", { name: "Leer lassen" }).click();
    await shot(page, "preview");

    // Tastatur: Zeile 3 per Leertaste wieder abwählen und anwählen
    const third = dialog.getByRole("checkbox", { name: "Zeile 3 übernehmen" });
    await third.focus();
    await page.keyboard.press("Space");
    await expect(third).not.toBeChecked();
    await page.keyboard.press("Space");
    await expect(third).toBeChecked();
    await expect(dialog.getByText("2 von 4 gewählt · 2 werden ausgelassen")).toBeVisible();

    const importResponse = page.waitForResponse((r) => r.url().endsWith("/api/events/import-csv") && r.request().method() === "POST");
    await dialog.getByRole("button", { name: "2 Termine übernehmen" }).click();
    const confirmDialog = page.getByRole("alertdialog");
    await expect(confirmDialog.getByText(/2 Termine anlegen\s+2 Zeilen werden ausgelassen/)).toBeVisible();
    await confirmDialog.getByRole("button", { name: "Anlegen" }).click();
    const result = await (await importResponse).json();
    created.push(...result.events.map((event: { id: string }) => event.id));
    expect(result.created_count).toBe(2);
    await expect(dialog).not.toBeVisible({ timeout: 20_000 });

    await page.locator(".app-toast-action", { hasText: "Rückgängig" }).click();
    const undo = page.getByRole("dialog", { name: /^Import vom .+ rückgängig machen\?$/ });
    await expect(undo.getByText("2 Termine werden gelöscht.")).toBeVisible({ timeout: 20_000 });
    await shot(page, "undo");
    await undo.getByRole("button", { name: "2 Termine löschen" }).click();
    await expect(page.getByText("2 Termine gelöscht")).toBeVisible({ timeout: 20_000 });
    await expect(page.getByText(`E2E Waldtag ${suffix}`)).toHaveCount(0);
  } finally {
    for (const id of created) await page.request.delete(`/api/events/${id}`);
  }
});
