import { expect, test, type APIRequestContext, type Page } from "@playwright/test";

import { authFiles } from "./auth";

// Anlässe und Lager aus hitobito (hocX 1.12) gegen die nachgebaute Instanz des E2E-Stacks
// (CONNECTIONS_FAKE_PROVIDERS, backend services/connections/hitobito/fake_events.py: «Sommerlager»
// der Jungwacht Muster mit Leitung und zehn Kindern, «Chlausabend»): Verbindung per API, Anlässe
// einschalten und abrufen, Meldung in der Glocke, Entscheid per Tastatur «mit bestehendem Termin
// verknüpfen» (Vorschlag), Zuordnung Teilnehmende → Spezial Zahl 1, Termin zeigt gesperrte Felder
// und die Anzahl, Verknüpfung aufheben. Screenshots hell/dunkel bei 1440 und 390 px.
test.use({ storageState: authFiles.admin });

const DIR = "external-sources-hitoevents";
// Fester Wert der nachgebauten Instanz (kein Geheimnis, gilt nur gegen den Fake)
const FAKE_TOKEN = `fakehitobito${"0".repeat(38)}`;
const LEADERS = [
  "Group::ChildGroup::Leader", "Group::Flock::CampLeader", "Group::Flock::Leader", "Group::Flock::President", "Group::Flock::Treasurer",
];

async function cleanUp(api: APIRequestContext) {
  const response = await api.get("/api/integrations/connections");
  expect(response.ok()).toBeTruthy();
  for (const connection of (await response.json()) as { id: string; provider: string }[]) {
    if (connection.provider === "hitobito") await api.delete(`/api/integrations/connections/${connection.id}`);
  }
  const events = (await (await api.get("/api/events?limit=500")).json()) as { id: string; title: string }[];
  for (const event of events) {
    if (event.title.startsWith("Sommerlager") || event.title === "Chlausabend") await api.delete(`/api/events/${event.id}`);
  }
}

async function shoot(page: Page, name: string, width: number) {
  for (const theme of ["light", "dark"] as const) {
    await page.evaluate((value) => document.documentElement.setAttribute("data-theme", value), theme);
    await page.waitForTimeout(150);
    await page.screenshot({ path: `test-results/${DIR}/${name}-${theme}-${width}.png`, fullPage: true });
  }
  await page.evaluate(() => document.documentElement.setAttribute("data-theme", "light"));
  expect.soft(await page.evaluate(() => document.documentElement.scrollWidth), `${name}: Seitenbreite bei ${width} px`).toBeLessThanOrEqual(width);
}

for (const width of [1440, 390]) {
  test(`hitobito-Anlass melden, verknüpfen, zuordnen und sperren (${width} px)`, async ({ page, request }) => {
    test.setTimeout(240_000);
    await page.setViewportSize({ width, height: width > 640 ? 900 : 844 });
    await cleanUp(request);
    const created = await request.post("/api/integrations/hitobito/connections", {
      data: {
        host: "db.jubla.ch", token: FAKE_TOKEN, consent: true, decisions: [],
        selection: { layer_group_id: "100", group_ids: ["100", "101", "102"], role_types: LEADERS },
      },
    });
    expect(created.ok(), await created.text()).toBeTruthy();
    const connectionId = (await created.json()).connection.id as string;

    // Bestehender Termin am Lagerbeginn: soll als Vorschlag erscheinen (nie automatisch verknüpft)
    const year = new Date().getMonth() > 6 || (new Date().getMonth() === 6 && new Date().getDate() > 20) ? new Date().getFullYear() + 1 : new Date().getFullYear();
    const existing = await request.post("/api/events", { data: { event_date: `${year}-07-12`, title: "Sommerlager", participant_count: 0 } });
    expect(existing.ok()).toBeTruthy();
    const eventId = (await existing.json()).id as string;

    // Seitenleiste › Anlässe öffnen › einschalten (Tastatur) › abrufen
    await page.goto("/tenant-settings/external-sources");
    await page.getByRole("button", { name: "Jungwacht Muster" }).first().click();
    await page.getByRole("dialog", { name: "Jungwacht Muster" }).getByRole("button", { name: "Anlässe öffnen" }).click();
    const dialog = page.getByRole("dialog", { name: /Anlässe aus hitobito/ });
    await expect(dialog).toBeVisible();
    const toggle = dialog.getByRole("switch", { name: "Anlässe und Lager übernehmen" });
    await expect(toggle).toBeEnabled({ timeout: 15_000 });
    await toggle.focus();
    const synced = page.waitForResponse((response) => response.url().includes(`/connections/${connectionId}/events/sync`));
    await page.keyboard.press("Space");
    expect((await synced).ok()).toBeTruthy();
    const camp = dialog.getByRole("row").filter({ hasText: `Sommerlager ${year}` });
    await expect(camp).toBeVisible({ timeout: 30_000 });
    await expect(camp.getByText("10 Teilnehmende")).toBeVisible();
    await shoot(page, "01-neue-anlaesse", width);

    // Meldung in der Glocke
    const inbox = await (await request.get("/api/inbox?limit=20")).json();
    expect(JSON.stringify(inbox)).toContain("hitobito.events_new");

    // Entscheid per Tastatur: Vorschlag «gleiches Datum» ist vorausgewählt
    const decide = camp.getByRole("button", { name: "Entscheiden" });
    await decide.focus();
    await page.keyboard.press("Enter");
    const mapping = page.getByRole("dialog", { name: /Anlass übernehmen/ });
    await expect(mapping.getByRole("radio", { name: "Mit bestehendem Termin verknüpfen" })).toBeChecked();
    await expect(mapping.getByText("Gleiches Datum").first()).toBeVisible();
    await mapping.getByRole("combobox", { name: "Anzahl der Rolle Teilnehmende" }).selectOption("spezial_count1");
    await shoot(page, "02-zuordnung", width);
    const decided = page.waitForResponse((response) => response.url().endsWith("/decide"));
    await mapping.getByRole("button", { name: "Verknüpfen" }).click();
    expect((await decided).ok()).toBeTruthy();
    await expect(dialog.getByRole("tab", { name: /Verknüpft/ })).toBeVisible();
    await page.keyboard.press("Escape");

    // Termin: Titel aus hitobito, gesperrt, Anzahl 10 in «Spezial Zahl 1»
    const stored = (await (await request.get("/api/events?limit=500")).json()) as Array<Record<string, unknown>>;
    const linked = stored.find((item) => item.id === eventId)!;
    expect(linked).toMatchObject({ title: `Sommerlager ${year}`, spezial_count1: 10, location: "Lagerhaus Waldegg" });
    const blocked = await request.patch(`/api/events/${eventId}`, { data: { title: "Anders" } });
    expect(blocked.status()).toBe(409);

    await page.goto("/events");
    await page.getByRole("button", { name: `Sommerlager ${year}` }).first().click();
    if (width <= 640) {
      // Smartphone: Detailblatt mit Hinweis, Bearbeiten öffnet den Termin-Dialog
      const sheet = page.getByRole("dialog", { name: `Sommerlager ${year}` });
      await expect(sheet.getByText(/Verwaltet über hitobito/).first()).toBeVisible();
      await shoot(page, "03a-detailblatt", width);
      await sheet.getByRole("button", { name: "Bearbeiten" }).first().click();
    }
    const eventDialog = page.getByRole("dialog").filter({ has: page.getByRole("tab", { name: "Übersicht" }) });
    await expect(eventDialog.getByText(/Verwaltet über hitobito/).first()).toBeVisible();
    await expect(eventDialog.getByLabel("Titel", { exact: true })).toHaveAttribute("readonly", "");
    await eventDialog.getByRole("tab", { name: "Weitere Felder" }).click();
    await expect(eventDialog.getByRole("spinbutton", { name: /Spezial Zahl 1/ })).toHaveValue("10");
    await shoot(page, "03-termin-gesperrt", width);

    // Verknüpfung aufheben: danach frei
    await eventDialog.getByRole("tab", { name: "Übersicht" }).click();
    await eventDialog.getByRole("button", { name: "Verknüpfung aufheben" }).click();
    await page.getByRole("alertdialog", { name: "Verknüpfung mit hitobito aufheben?" }).getByRole("button", { name: "Verknüpfung aufheben" }).click();
    await expect(eventDialog.getByText(/Verknüpfung mit hitobito \(.*\) ist aufgehoben/)).toBeVisible({ timeout: 15_000 });
    const free = await request.patch(`/api/events/${eventId}`, { data: { title: "Sommerlager (eigen)" } });
    expect(free.ok()).toBeTruthy();
    await shoot(page, "04-aufgehoben", width);

    await cleanUp(request);
  });
}
