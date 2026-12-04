import { expect, test, type APIRequestContext, type Page } from "@playwright/test";

import { authFiles } from "./auth";

// 1.13 «Jetzt abgleichen» und «Fehlen im letzten Abruf» in der Seitenleiste einer Mitglieder-Verbindung,
// gegen die nachgebaute jubla.db des E2E-Stacks (CONNECTIONS_FAKE_PROVIDERS). Eine Kindergruppe fällt
// aus der Auswahl → ihre Kinder fehlen im nächsten Abruf; der Austritt wird erst beim zweiten Lauf
// übernommen. Tastatur (Knopf per Enter, Ergebnis als Statusmeldung), hell/dunkel, 1440 und 390 px.
test.use({ storageState: authFiles.admin });
test.describe.configure({ mode: "serial" });

const DIR = "external-sources-hitomissing";
// Fester Wert der nachgebauten Instanz (kein Geheimnis, gilt nur gegen den Fake)
const FAKE_TOKEN = `fakehitobito${"0".repeat(38)}`;
const TYPES = ["Group::ChildGroup::Child", "Group::ChildGroup::Leader", "Group::Flock::CampLeader", "Group::Flock::Leader", "Group::Flock::President", "Group::Flock::Treasurer"];

async function removeHitobitoConnections(api: APIRequestContext) {
  const response = await api.get("/api/integrations/connections");
  expect(response.ok()).toBeTruthy();
  for (const connection of (await response.json()) as { id: string; provider: string }[]) {
    if (connection.provider === "hitobito") await api.delete(`/api/integrations/connections/${connection.id}`);
  }
}

async function connectAndDropGroup(api: APIRequestContext) {
  await removeHitobitoConnections(api);
  const created = await api.post("/api/integrations/hitobito/connections", {
    data: {
      host: "db.jubla.ch", token: FAKE_TOKEN, consent: true, decisions: [],
      selection: { layer_group_id: "100", group_ids: ["100", "101", "102"], role_types: TYPES },
    },
    timeout: 60_000,
  });
  expect(created.ok(), await created.text()).toBeTruthy();
  const id = ((await created.json()) as { connection: { id: string } }).connection.id;
  // Kindergruppe «Mickey» (102) nicht mehr zählen: ihre Kinder fehlen beim nächsten Abruf
  const changed = await api.patch(`/api/integrations/hitobito/connections/${id}`, {
    data: { selection: { layer_group_id: "100", group_ids: ["100", "101"], role_types: TYPES } },
    timeout: 60_000,
  });
  expect(changed.ok(), await changed.text()).toBeTruthy();
}

async function shoot(page: Page, name: string, width: number) {
  await page.mouse.move(0, 0);
  for (const theme of ["light", "dark"] as const) {
    await page.evaluate((value) => document.documentElement.setAttribute("data-theme", value), theme);
    await page.waitForTimeout(150);
    await page.screenshot({ path: `test-results/${DIR}/${name}-${theme}-${width}.png`, fullPage: true });
  }
  await page.evaluate(() => document.documentElement.setAttribute("data-theme", "light"));
  expect.soft(await page.evaluate(() => document.documentElement.scrollWidth), `${name}: Seitenbreite bei ${width} px`).toBeLessThanOrEqual(width);
}

for (const width of [1440, 390]) {
  test(`Jetzt abgleichen und «Fehlen im letzten Abruf» (${width} px)`, async ({ page, request }) => {
    test.setTimeout(180_000);
    await page.setViewportSize({ width, height: width > 640 ? 900 : 844 });
    await connectAndDropGroup(request);

    await page.goto("/tenant-settings/external-sources");
    await page.getByRole("button", { name: "Jungwacht Muster" }).first().click();
    const drawer = page.getByRole("dialog", { name: "Jungwacht Muster" });
    await expect(drawer).toBeVisible();
    await expect(drawer.getByRole("region", { name: "Fehlen im letzten Abruf" })).toHaveCount(0);

    // «Jetzt abgleichen» per Tastatur
    const sync = drawer.getByRole("button", { name: "Jetzt abgleichen" });
    await sync.focus();
    await expect(sync).toBeFocused();
    await page.keyboard.press("Enter");
    await expect(drawer.getByRole("status").filter({ hasText: /^Letzter Abgleich: / })).toBeVisible({ timeout: 60_000 });

    const missing = drawer.getByRole("region", { name: "Fehlen im letzten Abruf" });
    await expect(missing).toBeVisible({ timeout: 30_000 });
    await expect(missing.getByRole("cell", { name: "Leo Moser", exact: true })).toBeVisible();
    await expect(missing.getByText(/^wird beim Abgleich am /).first()).toBeVisible();
    await expect(missing.getByText(/5 Personen sind in jubla\.db nicht mehr/)).toBeVisible();
    await expect(drawer.getByText(/hitobito/i)).toHaveCount(0);
    await missing.scrollIntoViewIfNeeded();
    await shoot(page, `01-fehlen-${width > 640 ? "desktop" : "mobil"}`, width);

    // Zweiter Lauf ohne sie: Austritt übernommen, Abschnitt verschwindet, «davon ausgetreten»
    // (Austrittsdatum = zuletzt gesehen = heute → erst ab morgen «ausgetreten»; hier nur der Abschnitt)
    await sync.focus();
    await page.keyboard.press("Enter");
    await expect(missing).toHaveCount(0, { timeout: 60_000 });
    await shoot(page, `02-uebernommen-${width > 640 ? "desktop" : "mobil"}`, width);
    await page.keyboard.press("Escape");
    await removeHitobitoConnections(request);
  });
}
