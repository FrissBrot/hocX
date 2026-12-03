import { test, expect, type Page } from "@playwright/test";
import { authFiles } from "./auth";

// Bildschirmfotos für den Abgleich mit dem Design «hocX Ablage Aktionen» (Artboard 53288f050355):
// Fotos, Dateien, Verlauf, Papierkorb und Termin-Dialog je Light/Dark und 1440/390 px.
// Nur Aufnahmen, keine Abläufe (die stehen in ablage-actions.spec.ts).
test.use({ storageState: authFiles.admin });

const PREFIX = process.env.DESIGN_SHOT_PREFIX ?? "design-5328";

async function shots(page: Page, name: string, open?: () => Promise<void>) {
  for (const width of [1440, 390]) {
    await page.setViewportSize({ width, height: width > 600 ? 1000 : 844 });
    if (open) await open();
    await page.waitForTimeout(800);
    for (const theme of ["light", "dark"] as const) {
      await page.evaluate((value) => document.documentElement.setAttribute("data-theme", value), theme);
      await page.screenshot({ path: `test-results/${PREFIX}-${name}-${theme}-${width}.png` });
    }
    await page.evaluate(() => document.documentElement.setAttribute("data-theme", "light"));
  }
}

test("Design 53288f050355: Ablage und Termin aufnehmen", async ({ page, request }) => {
  test.setTimeout(240_000);
  const stamp = Date.now();
  const title = `E2E Lager ${stamp}`;
  const event = await request.post("/api/events", { data: { event_date: "2026-12-20", event_end_date: "2026-12-22", title } });
  expect(event.ok(), await event.text()).toBeTruthy();
  const eventId = (await event.json()).id as string;
  const markers: string[] = [];
  for (const [day, from, to, name] of [["20", "09:00", "11:30", "Anreise"], ["20", "14:00", "17:00", "Postenlauf"], ["21", "08:00", "16:00", "Wanderung"]]) {
    const created = await request.post("/api/time-markers", {
      data: { title: `${name} ${stamp}`, starts_at: `2026-12-${day}T${from}`, ends_at: `2026-12-${day}T${to}`, location: "Lagerplatz" },
    });
    expect(created.ok(), await created.text()).toBeTruthy();
    markers.push((await created.json()).id);
  }
  try {
    for (const [name, url] of [["fotos", "/photos"], ["dateien", "/files"], ["fotos-verlauf", "/photos/uploads"], ["dateien-verlauf", "/files/uploads"]] as const) {
      await page.goto(url);
      await expect(page.locator("h1").first()).toBeVisible();
      await shots(page, name);
    }
    for (const name of ["fotos-papierkorb", "dateien-papierkorb"] as const) {
      await page.goto(name.startsWith("fotos") ? "/photos/trash" : "/files/trash");
      if (await page.locator("h1").first().isVisible().catch(() => false)) await shots(page, name);
    }
    // Hinzufügen-Menü (neu) bzw. Kopf (vorher)
    await page.goto("/photos");
    const more = page.getByRole("button", { name: "Weitere Wege zum Hinzufügen" });
    if (await more.isVisible().catch(() => false)) {
      await shots(page, "fotos-menu", async () => {
        if (!(await page.getByRole("menu").isVisible().catch(() => false))) await page.getByRole("button", { name: "Weitere Wege zum Hinzufügen" }).click();
      });
    }
    // Termin-Dialog
    await page.goto(`/events?open=${eventId}`);
    let dialog = page.getByRole("dialog").filter({ has: page.getByRole("tab", { name: "Übersicht" }) });
    if (!(await dialog.isVisible().catch(() => false))) {
      await page.goto("/events");
      await page.getByText(title).first().click();
    }
    dialog = page.getByRole("dialog").filter({ has: page.getByRole("tab", { name: "Übersicht" }) });
    await expect(dialog).toBeVisible();
    await shots(page, "termin");
    const acts = dialog.getByRole("tab", { name: /Aktivitäten/ });
    if (await acts.isVisible().catch(() => false)) {
      await acts.click();
      await shots(page, "termin-aktivitaeten");
    }
  } finally {
    for (const id of markers) await request.delete(`/api/time-markers/${id}`).catch(() => {});
    await request.delete(`/api/events/${eventId}`).catch(() => {});
  }
});
