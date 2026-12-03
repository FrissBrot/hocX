import { test, expect } from "@playwright/test";
import { authFiles } from "./auth";

// Design «hocX Ablage Aktionen» (Artboard 53288f050355, 1.12): Fotos und Dateien mit gleichen Knöpfen
// (Verlauf, Papierkorb, Hauptknopf mit Pfeil für Ordner und Cloud-Import), Verlauf und Papierkorb als
// eigene Seiten mit «‹ Fotos»/«‹ Dateien», Aktivitäten unter Termine und als Reiter im Termin.
// Bedienung per Tastatur: Menüknopf mit Pfeil runter öffnen, Pfeile + Enter wählen, Escape schliesst.
test.use({ storageState: authFiles.admin });

test("Ablage: gleiche Knöpfe, Hinzufügen-Menü per Tastatur, Verlauf und Papierkorb als Seiten", async ({ page }) => {
  test.setTimeout(180_000);
  await page.goto("/photos");
  const header = page.locator(".photos-page-header");
  await expect(header.getByRole("link", { name: "Verlauf" })).toBeVisible();
  await expect(header.getByRole("link", { name: "Papierkorb" })).toBeVisible();
  await expect(header.getByRole("button", { name: "Fotos hinzufügen" })).toBeVisible();
  await expect(header.getByRole("link", { name: "Aktivitäten" })).toHaveCount(0);

  // Tastatur: Menüknopf fokussieren, Pfeil runter öffnet, Escape schliesst und gibt den Fokus zurück
  const more = header.getByRole("button", { name: "Weitere Wege zum Hinzufügen" });
  await more.focus();
  await page.keyboard.press("ArrowDown");
  const menu = page.getByRole("menu", { name: "Hinzufügen" });
  await expect(menu).toBeVisible();
  await expect(menu.getByRole("menuitem", { name: /Fotos und Videos auswählen/ })).toBeFocused();
  await expect(menu.getByRole("menuitem", { name: /ZIP-Archiv oder Google Takeout/ })).toBeVisible();
  await page.keyboard.press("Escape");
  await expect(menu).toHaveCount(0);
  await expect(more).toBeFocused();

  // Verlauf als eigene Seite, zurück mit «‹ Fotos»
  await header.getByRole("link", { name: "Verlauf" }).focus();
  await page.keyboard.press("Enter");
  await expect(page).toHaveURL(/\/photos\/uploads$/);
  await expect(page.getByRole("heading", { name: "Verlauf" })).toBeVisible();
  await expect(page.getByRole("tab", { name: "Cloud-Importe" })).toBeVisible();
  await page.getByRole("link", { name: "‹ Fotos" }).click();
  await expect(page).toHaveURL(/\/photos$/);

  // Papierkorb der Fotos
  await page.locator(".photos-page-header").getByRole("link", { name: "Papierkorb" }).click();
  await expect(page).toHaveURL(/\/photos\/trash$/);
  await expect(page.getByRole("heading", { name: "Papierkorb" })).toBeVisible();
  await expect(page.getByRole("link", { name: "‹ Fotos" })).toBeVisible();

  // Dateien: gleiche Reihenfolge; ZIP-Import per Tastatur aus dem Menü
  await page.goto("/files");
  const filesHeader = page.locator(".files-page-header");
  await expect(filesHeader.locator(".table-toolbar-actions > *")).toHaveText(["Verlauf", "Papierkorb", "Dateien hinzufügen"]);
  await filesHeader.getByRole("button", { name: "Weitere Wege zum Hinzufügen" }).focus();
  await page.keyboard.press("ArrowDown");
  const filesMenu = page.getByRole("menu", { name: "Hinzufügen" });
  await expect(filesMenu.getByRole("menuitem", { name: /Dateien auswählen/ })).toBeFocused();
  const zip = filesMenu.getByRole("menuitem", { name: /ZIP-Archiv oder Google Takeout/ });
  for (let step = 0; step < 10 && !(await zip.evaluate((node) => node === document.activeElement)); step += 1) {
    await page.keyboard.press("ArrowDown");
  }
  await expect(zip).toBeFocused();
  await page.keyboard.press("Enter");
  await expect(page).toHaveURL(/\/files\/import\?source=zip$/);
  await expect(page.getByRole("radio", { name: /ZIP-Archiv/ })).toBeChecked();
});

test("Termin: Reiter «Aktivitäten» mit Tagen, per Tastatur erreichbar; Liste unter Termine", async ({ page, request }) => {
  test.setTimeout(180_000);
  // Eigener Zeitraum (27.–29.12., Aufnahme-Spec nutzt 20.–22.12.), damit parallele Specs mit Aktivitäten den Zähler nicht verändern
  const stamp = Date.now();
  const title = `E2E Lager Akt ${stamp}`;
  const event = await request.post("/api/events", { data: { event_date: "2026-12-27", event_end_date: "2026-12-29", title } });
  expect(event.ok(), await event.text()).toBeTruthy();
  const eventId = (await event.json()).id as string;
  const markers: string[] = [];
  for (const [day, from, to, name] of [["27", "09:00", "11:30", "Anreise"], ["27", "14:00", "17:00", "Postenlauf"], ["28", "08:00", "16:00", "Wanderung"]]) {
    const created = await request.post("/api/time-markers", {
      data: { title: `${name} ${stamp}`, starts_at: `2026-12-${day}T${from}`, ends_at: `2026-12-${day}T${to}`, location: "Lagerplatz" },
    });
    expect(created.ok(), await created.text()).toBeTruthy();
    markers.push((await created.json()).id);
  }
  try {
    await page.goto("/events");
    await page.getByRole("button", { name: title }).click();
    const dialog = page.getByRole("dialog").filter({ has: page.getByRole("tab", { name: "Übersicht" }) });
    const tab = dialog.getByRole("tab", { name: /Aktivitäten/ });
    await expect(tab).toContainText("3");
    // Tastatur: vom Reiter «Übersicht» mit Pfeil nach rechts bis «Aktivitäten»
    await dialog.getByRole("tab", { name: "Übersicht" }).focus();
    for (let step = 0; step < 5 && (await tab.getAttribute("aria-selected")) !== "true"; step += 1) {
      await page.keyboard.press("ArrowRight");
      await page.keyboard.press("Enter");
    }
    await expect(tab).toHaveAttribute("aria-selected", "true");
    await expect(dialog.getByText(`Postenlauf ${stamp}`)).toBeVisible();
    await expect(dialog.getByText("2 Tage · 3 Aktivitäten")).toBeVisible();
    const scroll = dialog.getByLabel("Aktivitäten nach Tagen");
    await page.keyboard.press("Tab");
    await expect(dialog.getByRole("link", { name: "Aktivitäten verwalten" })).toBeFocused();
    await page.keyboard.press("Tab");
    await expect(scroll).toBeFocused();
    await dialog.getByRole("link", { name: "Aktivitäten verwalten" }).click();
    await expect(page).toHaveURL(/\/events\/activities$/);
    await expect(page.getByRole("heading", { name: "Aktivitäten" })).toBeVisible();
    await expect(page.getByRole("link", { name: "‹ Termine" })).toBeVisible();

    // Alte Adresse unter Fotos führt zur neuen Liste
    await page.goto("/photos/activities");
    await expect(page).toHaveURL(/\/events\/activities$/);
  } finally {
    for (const id of markers) await request.delete(`/api/time-markers/${id}`).catch(() => {});
    await request.delete(`/api/events/${eventId}`).catch(() => {});
  }
});
