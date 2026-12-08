import { test, expect, APIRequestContext, Page } from "@playwright/test";

// Aufgabenpakete (Design 2026-11-30, hocX 1.10): Paket anlegen, Aufgabe «pro Termin» mit zwei
// Termin-Tags per Tastatur erfassen, Zyklus zuweisen. Jeder Termin erzeugt genau eine Pendenz,
// auch wenn mehrere Tags gewählt sind. Screenshots Light/Dark bei 1440 und 390 px.

async function json(request: APIRequestContext, method: "post" | "put", path: string, data: unknown) {
  const response = await request[method](path, { data });
  expect(response.ok(), `${method.toUpperCase()} ${path}: ${await response.text()}`).toBeTruthy();
  return response.status() === 204 ? null : response.json();
}

function isoDay(offset: number) {
  return new Date(Date.now() + offset * 86_400_000).toISOString().slice(0, 10);
}

async function shoot(page: Page, name: string) {
  for (const theme of ["light", "dark"] as const) {
    await page.evaluate((value) => { document.documentElement.dataset.theme = value; }, theme);
    await page.waitForTimeout(400); // Farbübergänge (--dur-*) abwarten, sonst halbe Farben im Bild
    await page.screenshot({ path: `test-results/task-packages-${name}-${theme}.png`, fullPage: true });
  }
  await page.evaluate(() => { document.documentElement.dataset.theme = "light"; });
}

test("task package with two event tags creates one to-do per event", async ({ request, page }) => {
  test.setTimeout(240_000);
  const suffix = Date.now();
  const tagA = `E2E Höck ${suffix}`;
  const tagB = `E2E Sitzung ${suffix}`;
  const packageName = `E2E Paket ${suffix}`;
  // Zyklus, der vor 30 Tagen begann: die Termine der nächsten Tage liegen sicher im laufenden Zyklus
  const resetDay = new Date(Date.now() - 31 * 86_400_000);
  const cycle = await json(request, "post", "/api/cycle-configs", { name: `E2E Zyklus ${suffix}`, reset_month: resetDay.getMonth() + 1, reset_day: Math.min(resetDay.getDate(), 28) });
  const eventIds: string[] = [];
  let packageId: string | null = null;
  try {
    for (const [offset, tag] of [[3, tagA], [5, tagB], [7, tagA]] as const) {
      const event = await json(request, "post", "/api/events", { event_date: isoDay(offset), title: `${tag} Termin`, tag });
      eventIds.push(event.id);
    }

    await page.setViewportSize({ width: 1440, height: 1000 });
    const opened = await page.goto("/task-packages");
    expect(opened?.status(), "Seite /task-packages (Server-Render)").toBe(200);
    await expect(page.getByRole("heading", { name: "Aufgabenpakete", level: 1 })).toBeVisible({ timeout: 60_000 });

    // Paket anlegen
    const packageDialog = page.getByRole("dialog", { name: "Neues Aufgabenpaket" });
    await expect(async () => {
      if (!(await packageDialog.isVisible())) await page.getByRole("button", { name: "Neues Paket" }).first().click({ timeout: 5_000 });
      await expect(packageDialog).toBeVisible({ timeout: 5_000 });
    }).toPass({ timeout: 60_000 });
    await packageDialog.getByLabel("Name").fill(packageName);
    await packageDialog.getByRole("button", { name: "Erstellen" }).click();
    await expect(packageDialog).toBeHidden();
    await expect(page.getByRole("tab", { name: new RegExp(packageName) })).toHaveAttribute("aria-selected", "true");
    await expect(page.getByText("Noch keinem Zyklus zugewiesen – es entstehen keine Aufgaben.").first()).toBeVisible();

    // Aufgabe «pro Termin» mit zwei Tags – ausschliesslich per Tastatur
    await page.getByRole("button", { name: "Aufgabe hinzufügen" }).click();
    const itemDialog = page.getByRole("dialog", { name: "Neue Aufgabe" });
    await expect(itemDialog).toBeVisible();
    await itemDialog.getByLabel("Aufgabe", { exact: true }).fill("Höck vorbereiten");
    const once = itemDialog.getByRole("radio", { name: /^Einmal pro Zyklus/ });
    await once.focus();
    for (let step = 0; step < 3; step += 1) await page.keyboard.press("ArrowDown");
    await expect(itemDialog.getByRole("radio", { name: /^Pro Termin/ })).toBeChecked();
    await expect(itemDialog.getByText("Zum Speichern fehlt mindestens ein Termin-Tag.")).toBeVisible();
    await expect(itemDialog.getByRole("button", { name: "Speichern" })).toBeDisabled();
    const tagInput = itemDialog.getByPlaceholder("Tag wählen");
    await tagInput.focus();
    await page.keyboard.type(tagA);
    await page.keyboard.press("Enter");
    await itemDialog.getByPlaceholder("+ Tag").focus();
    await page.keyboard.type(tagB);
    await page.keyboard.press("Enter");
    await expect(itemDialog.getByText("3 Termine haben einen dieser Tags. Einer genügt, jeder Termin zählt einmal.")).toBeVisible();
    await page.screenshot({ path: "test-results/task-packages-item-dialog-light-1440.png" });
    await itemDialog.getByLabel("Aufgabe", { exact: true }).focus();
    await page.keyboard.press("Enter");
    await expect(itemDialog).toBeHidden();
    const row = page.getByRole("row", { name: /Höck vorbereiten/ });
    await expect(row).toContainText(`Pro Termin «${tagA}», «${tagB}»`);

    const packages = await (await request.get("/api/task-packages")).json();
    packageId = packages.find((pkg: { name: string }) => pkg.name === packageName).id;

    // Zyklus zuweisen (laufend): drei Termine → drei Pendenzen, keine doppelt
    await page.getByRole("button", { name: "Zyklus zuweisen" }).first().click();
    const assignDialog = page.getByRole("dialog", { name: new RegExp(`einem Zyklus zuweisen`) });
    // Die Auswahl erscheint nur bei mehr als einem freien Jahreszyklus (1.11), sonst gilt der einzige
    const cycleRadio = assignDialog.getByRole("radio", { name: new RegExp(`E2E Zyklus ${suffix}`) });
    if (await cycleRadio.count()) await cycleRadio.check();
    await assignDialog.getByRole("button", { name: "Zuweisen" }).click();
    await expect(assignDialog).toBeHidden();
    await expect(page.getByText("3 offen von 3 Pendenzen")).toBeVisible();
    const detail = await (await request.get(`/api/task-packages/${packageId}`)).json();
    expect(detail.todo_count).toBe(3);
    expect(detail.items[0].recurrence.event_tags).toEqual([tagA, tagB]);

    await shoot(page, "detail-1440");
    await page.getByRole("button", { name: "Vorschau" }).click();
    await expect(page.getByRole("dialog", { name: `Vorschau: ${packageName}` }).getByText("Vorhanden").first()).toBeVisible();
    await shoot(page, "preview-1440");
    await page.keyboard.press("Escape");

    await page.setViewportSize({ width: 390, height: 844 });
    const reloaded = await page.reload();
    expect(reloaded?.status(), "Seite /task-packages nach Neuladen").toBe(200);
    await expect(page.getByRole("heading", { name: "Aufgabenpakete", level: 1 })).toBeVisible({ timeout: 60_000 });
    await page.getByRole("tab", { name: new RegExp(packageName) }).click();
    await shoot(page, "detail-390");
    await page.getByRole("button", { name: "Höck vorbereiten", exact: true }).click();
    await expect(page.getByRole("dialog", { name: "Aufgabe bearbeiten" })).toBeVisible();
    await shoot(page, "item-dialog-390");
  } finally {
    if (packageId) await request.delete(`/api/task-packages/${packageId}?todos=all`);
    for (const id of eventIds) await request.delete(`/api/events/${id}`);
    await request.delete(`/api/cycle-configs/${cycle.id}`);
  }
});
