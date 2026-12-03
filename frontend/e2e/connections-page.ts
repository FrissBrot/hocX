import { expect, type Locator, type Page } from "@playwright/test";

// «Mein Profil › Verbindungen» (1.9.1, vorher /connections): Arten ohne Eintrag stehen als kurze Zeile
// mit «Einrichten» da. Die Helfer öffnen den Block bzw. die Einrichtung unabhängig davon, ob ein
// früherer Test schon etwas angelegt hat.

export const CONNECTIONS_PATH = "/profile/connections";

/** Kurze Zeile einer nicht eingerichteten Art (calendar | reminders | claude), falls vorhanden. */
function kindLine(page: Page, kind: "calendar" | "reminders" | "claude"): Locator {
  return page.locator(`li#connections-${kind}`).getByRole("button", { name: "Einrichten" });
}

/** Zeile «Termine»/«Pendenzen» im Block Kalender-Abos mit aufgeklappter Einrichtung bzw. Einstellungen. */
export async function openFeedRow(page: Page, kind: "events" | "todos"): Promise<Locator> {
  const line = kindLine(page, "calendar");
  if (await line.isVisible()) await line.click();
  const row = page.locator(`li[aria-labelledby="connections-${kind}-title"]`);
  await expect(row).toBeVisible();
  const toggle = row.getByRole("button", { name: /^(Einrichten|Einstellungen|Einrichtung ausblenden|Einstellungen ausblenden)$/ });
  if ((await toggle.getAttribute("aria-expanded")) !== "true") await toggle.click();
  await expect(toggle).toHaveAttribute("aria-expanded", "true");
  return row;
}

/** Einstieg in einen Assistenten per Tastatur: «Einrichten» der kurzen Zeile öffnet ihn direkt,
 * sonst der Knopf im Block (`entryName`). */
export async function startByKeyboard(page: Page, kind: "reminders" | "claude", entryName: string | RegExp) {
  // Nicht per isVisible() vorab wählen: auf schmalen Bildschirmen steht kurz die Desktop-Ansicht da,
  // bis die Mobile-Ansicht übernimmt - die gewählte Zeile verschwindet dann. `or` löst erst beim Fokus auf.
  const target = kindLine(page, kind).or(page.getByRole("button", { name: entryName })).first();
  await target.focus();
  await page.keyboard.press("Enter");
}
