import { expect, test, type Page } from "@playwright/test";

// Termine › Import › «Liste frei deuten» (1.19 I2): Text einfügen, lokal deuten (Monats-Überschrift,
// Jahr aus der Überschrift, «14–17 Uhr», Wiederholung bis Enddatum), Wiederholung einzeln abwählen
// (Tastatur: Leertaste), übernehmen und rückgängig machen. Screenshots Light/Dark 1440 px.

async function shot(page: Page, name: string) {
  for (const theme of ["light", "dark"] as const) {
    await page.evaluate((value) => document.documentElement.setAttribute("data-theme", value), theme);
    await page.waitForTimeout(500);
    await page.screenshot({ path: `test-results/event-free-import-${name}-${theme}-${page.viewportSize()?.width}.png` });
  }
  await page.evaluate(() => document.documentElement.setAttribute("data-theme", "light"));
}

test("Freie Terminliste einfügen, Wiederholung auflösen und übernehmen", async ({ page }) => {
  test.setTimeout(240_000);
  await page.setViewportSize({ width: 1440, height: 1000 });
  const suffix = `${Date.now()}`;
  const year = new Date().getFullYear() + 2;
  const created: string[] = [];
  // Dienstage vom 1. bis 22. Juni (drei oder vier, je nach Jahr)
  const tuesdays = Array.from({ length: 22 }, (_, index) => new Date(year, 5, index + 1)).filter((day) => day.getDay() === 2).length;
  const plural = (count: number) => (count === 1 ? "Termin" : "Termine");
  try {
    // Mit mindestens einem Termin zeigt die Seite die Kopf-Aktionen (Import)
    const anchor = await page.request.post("/api/events", { data: { title: `E2E Anker ${suffix}`, event_date: `${year}-02-01` } });
    expect(anchor.ok(), await anchor.text()).toBeTruthy();
    created.push((await anchor.json()).id);
    await page.goto("/events");
    await page.getByRole("button", { name: "Import (CSV/Excel)" }).click();
    await page.getByRole("dialog", { name: "Termine importieren (CSV/Excel)" }).getByRole("button", { name: "Liste frei deuten" }).click();
    const dialog = page.getByRole("dialog", { name: "Termine aus einer Liste übernehmen" });
    await dialog.getByLabel(/^Deine Liste/).fill(
      [`Jahresprogramm ${year}`, "März", `14. E2E Waldtag ${suffix} 14–17 Uhr Pfarreiheim`,
        `jeden Dienstag 19–21 Uhr E2E Probe ${suffix} ab 1.6.${year} bis 22.6.${year}`].join("\n"),
    );
    await dialog.getByRole("button", { name: "Vorschlag erstellen" }).click();
    await expect(dialog.getByText(`Jahr: ${year} aus der Überschrift`)).toBeVisible({ timeout: 30_000 });
    await expect(dialog.getByText(`E2E Waldtag ${suffix}`)).toBeVisible();
    const series = dialog.getByRole("checkbox", { name: /Alle Termine der Wiederholung/ });
    await expect(series).toBeChecked();
    await shot(page, "preview");

    // Termine der Wiederholung aufklappen (Design 1.19 Nr. 122), dann eine Probe per Leertaste abwählen
    await dialog.getByRole("button", { name: `${tuesdays} Termine zeigen` }).click();
    const rows = dialog.getByRole("checkbox", { name: new RegExp(`^Zeile .*E2E Probe ${suffix}`) });
    await expect(rows).toHaveCount(tuesdays);
    await rows.nth(1).focus();
    await page.keyboard.press("Space");
    await expect(rows.nth(1)).not.toBeChecked();
    await expect(series).not.toBeChecked();

    const response = page.waitForResponse((r) => r.url().endsWith("/api/events/import-rows") && r.request().method() === "POST");
    const chosen = tuesdays; // Waldtag + alle Proben ausser einer
    await dialog.getByRole("button", { name: `${chosen} Termine übernehmen` }).click();
    const confirmDialog = page.getByRole("alertdialog");
    await expect(confirmDialog.getByText(new RegExp(`${chosen} ${plural(chosen)} anlegen\\s+1 Zeile wird ausgelassen`))).toBeVisible();
    await confirmDialog.getByRole("button", { name: "Anlegen" }).click();
    const result = await (await response).json();
    created.push(...result.events.map((event: { id: string }) => event.id));
    expect(result.created_count).toBe(chosen);
    await expect(dialog).not.toBeVisible({ timeout: 20_000 });

    await page.locator(".app-toast-action", { hasText: "Rückgängig" }).click();
    const undo = page.getByRole("dialog", { name: /^Import vom .+ rückgängig machen\?$/ });
    await expect(undo.getByText(`${chosen} Termine werden gelöscht.`)).toBeVisible({ timeout: 20_000 });
    await undo.getByRole("button", { name: `${chosen} Termine löschen` }).click();
    await expect(page.getByText(`${chosen} Termine gelöscht`)).toBeVisible({ timeout: 20_000 });
  } finally {
    for (const id of created) await page.request.delete(`/api/events/${id}`);
  }
});
