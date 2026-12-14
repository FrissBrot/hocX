import { randomUUID } from "node:crypto";
import { expect, test, type APIRequestContext, type Page } from "@playwright/test";

import { authFiles } from "./auth";

// Darstellung 1.12.1 (PR #240) gegen die nachgebauten Instanzen des E2E-Stacks
// (CONNECTIONS_FAKE_PROVIDERS): dezenter hitobito-Hinweis auf der Personenseite und in «Mein Konto»,
// Externe Quellen mit drei Abschnitten (Mitglieder, Termine, Aktivitäten), langen Namen und dem
// Zustand «Passwort eingeben», Dialog «Entscheidungen» mit Einträgen und leer. Je 1440/1000/700/390 px,
// hell und dunkel; kein waagrechter Überlauf (Seite und betroffene Container), Tab-Reihenfolge in der
// mobilen Karte und Trefferfläche der Textlinks unter 640 px.
test.use({ storageState: authFiles.admin });
test.describe.configure({ mode: "serial" });

const DIR = "hitobito-layout";
const WIDTHS = [1440, 1000, 700, 390] as const;
// Fester Wert der nachgebauten Instanz (kein Geheimnis, gilt nur gegen den Fake)
const FAKE_TOKEN = `fakehitobito${"0".repeat(38)}`;
const CAMP_URL = "https://app.ecamp3.ch/camps/a1b2c3d4e5f6/SoLa26";
const LEADERS = ["Group::Flock::CampLeader", "Group::Flock::Leader", "Group::Flock::President", "Group::Flock::Treasurer"];
const HITO_NAME = "Jungwacht Blauring Musterstadt-Oberdorf – Scharleitung und Kindergruppen";
const HOLIDAY_NAME = "Schulferien und Feiertage Kanton Zürich mit allen regionalen Besonderheiten";
const ECAMP_NAME = "Sommerlager 2026 Oberdorf – Programm der Leitung mit Wanderungen und Ausflügen";

type Connection = { id: string; provider: string; display_name: string };
type Person = { id: string; display_name: string; email: string | null; first_name: string; last_name: string };

const state: { hitobito?: string; writer?: Person } = {};

async function cleanUp(api: APIRequestContext) {
  const response = await api.get("/api/integrations/connections");
  expect(response.ok()).toBeTruthy();
  for (const connection of (await response.json()) as Connection[]) {
    if (connection.provider === "hitobito" || [HOLIDAY_NAME, ECAMP_NAME].includes(connection.display_name)) {
      await api.delete(`/api/integrations/connections/${connection.id}`);
    }
  }
}

async function people(api: APIRequestContext): Promise<Person[]> {
  const response = await api.get("/api/participants?include_former=true&limit=500");
  expect(response.ok()).toBeTruthy();
  return (await response.json()) as Person[];
}

async function conflictIds(api: APIRequestContext, id: string): Promise<string[]> {
  const response = await api.get(`/api/integrations/hitobito/connections/${id}/conflicts?limit=200`);
  expect(response.ok()).toBeTruthy();
  return ((await response.json()) as { items: { id: string }[] }).items.map((item) => item.id);
}

async function shoot(page: Page, name: string, width: number) {
  await page.evaluate(() => (document.activeElement as HTMLElement | null)?.blur());
  await page.mouse.move(0, 0);
  for (const theme of ["light", "dark"] as const) {
    await page.evaluate((value) => document.documentElement.setAttribute("data-theme", value), theme);
    await page.waitForTimeout(150);
    await page.screenshot({ path: `test-results/${DIR}/${name}-${width}-${theme}.png`, fullPage: true });
  }
  await page.evaluate(() => document.documentElement.setAttribute("data-theme", "light"));
}

/** Kein waagrechter Überlauf: Seite (document.scrollingElement) und die betroffenen Container. */
async function expectNoOverflow(page: Page, label: string, selectors: string[]) {
  const sizes = await page.evaluate((list) => {
    const root = document.scrollingElement!;
    const out = [{ target: "Seite", scroll: root.scrollWidth, client: root.clientWidth }];
    for (const selector of list) {
      document.querySelectorAll<HTMLElement>(selector).forEach((element, index) => {
        if (element.offsetParent !== null) out.push({ target: `${selector}[${index}]`, scroll: element.scrollWidth, client: element.clientWidth });
      });
    }
    return out;
  }, selectors);
  for (const size of sizes) expect.soft(size.scroll, `${label}: ${size.target}`).toBeLessThanOrEqual(size.client);
}

/** Unter 640 px sind die Textlinks des Hinweises mindestens --touch-target (44 px) hoch. */
async function expectTouchTargets(page: Page, label: string, width: number) {
  if (width > 640) return;
  const heights = await page.locator(".hitobito-managed-link").evaluateAll((links) => links.map((link) => link.getBoundingClientRect().height));
  expect(heights.length, label).toBeGreaterThan(0);
  for (const height of heights) expect.soft(height, `${label}: Trefferfläche`).toBeGreaterThanOrEqual(44);
}

async function openExternalSources(page: Page, width: number) {
  await page.setViewportSize({ width, height: width > 640 ? 900 : 844 });
  await page.goto("/tenant-settings/external-sources");
  await expect(page.getByRole("button", { name: HITO_NAME }).first()).toBeVisible({ timeout: 30_000 });
}

async function openConflicts(page: Page, width: number) {
  await openExternalSources(page, width);
  await page.getByRole("button", { name: HITO_NAME }).first().click();
  await page.getByRole("dialog", { name: HITO_NAME }).getByRole("button", { name: "Entscheidungen öffnen" }).click();
  const dialog = page.getByRole("dialog", { name: `Entscheidungen – ${HITO_NAME}` });
  await expect(dialog).toBeVisible();
  await expect(dialog.getByText("Wird geladen …")).toHaveCount(0, { timeout: 30_000 });
  return dialog;
}

test.beforeAll(async ({ request }) => {
  test.setTimeout(180_000);
  await cleanUp(request);
  const writer = (await people(request)).find((person) => person.email === "writer@hocx.local");
  expect(writer, "writer@hocx.local").toBeTruthy();
  state.writer = writer;

  // Mitglieder: Leitung verknüpft (Tim Berger über E-Mail), writer@ manuell mit Lena Sommer (Mein Konto),
  // drei Kinder warten auf eine Entscheidung (Einträge im Dialog «Entscheidungen»)
  const hitobito = await request.post("/api/integrations/hitobito/connections", {
    data: {
      host: "db.jubla.ch", token: FAKE_TOKEN, consent: true,
      decisions: [
        { external_id: "1", action: "link", participant_id: writer!.id },
        { external_id: "7", action: "later" }, { external_id: "8", action: "later" }, { external_id: "9", action: "later" },
      ],
      selection: { layer_group_id: "100", group_ids: ["100", "101"], role_types: [...LEADERS, "Group::Flock::Leader", "Group::ChildGroup::Child"] },
    },
    timeout: 60_000,
  });
  expect(hitobito.ok(), await hitobito.text()).toBeTruthy();
  state.hitobito = (await hitobito.json()).connection.id as string;
  const renamed = await request.patch(`/api/integrations/hitobito/connections/${state.hitobito}`, { data: { display_name: HITO_NAME } });
  expect(renamed.ok(), await renamed.text()).toBeTruthy();

  // Termine: Feiertage mit langem Namen
  const holidays = await request.post("/api/integrations/openholidays/connections", {
    data: { display_name: HOLIDAY_NAME, config: { country: "CH", regions: [], groups: [], public: true, school: false, mode: "info" } },
    timeout: 60_000,
  });
  expect(holidays.ok(), await holidays.text()).toBeTruthy();

  // Aktivitäten: eCamp mit gespeichertem Passwort (Testpasswort zur Laufzeit, SECURITY-RULES 5.1)
  const ecamp = await request.post("/api/integrations/connections", {
    data: {
      provider: "ecamp3", camp_url: CAMP_URL, identifier: "leitung@ecamp.test", password: `ec-${randomUUID()}-E2e`,
      auth_mode: "stored", consent: true, sync_interval_minutes: 1440, display_name: ECAMP_NAME,
    },
    timeout: 60_000,
  });
  expect(ecamp.ok(), await ecamp.text()).toBeTruthy();
});

test.afterAll(async ({ request }) => {
  await cleanUp(request);
  // writer@ bekommt den eigenen Namen zurück (der Abgleich hatte ihn aus hitobito übernommen)
  if (state.writer) {
    await request.patch(`/api/participants/${state.writer.id}`, {
      data: { first_name: state.writer.first_name, last_name: state.writer.last_name, display_name: state.writer.display_name },
    });
  }
});

test("Personenseite und Mein Konto: dezenter Hinweis ohne Überlauf", async ({ page, browser, request }) => {
  test.setTimeout(240_000);
  const tim = (await people(request)).find((person) => person.display_name === "Tim Berger");
  expect(tim, "Tim Berger").toBeTruthy();
  const writerContext = await browser.newContext({ storageState: authFiles.writer });
  const writerPage = await writerContext.newPage();
  try {
    for (const width of WIDTHS) {
      await page.setViewportSize({ width, height: width > 640 ? 900 : 844 });
      await page.goto(`/participants/${tim!.id}`);
      const notice = page.getByRole("note").filter({ hasText: "Verwaltet über jubla.db" });
      await expect(notice).toBeVisible({ timeout: 30_000 });
      // Tastatur: Link «In jubla.db öffnen», danach «Verknüpfung aufheben»
      const link = notice.getByRole("link", { name: /In jubla.db öffnen/ });
      await link.focus();
      await page.keyboard.press("Tab");
      await expect(notice.getByRole("button", { name: "Verknüpfung mit jubla.db aufheben" })).toBeFocused();
      await notice.scrollIntoViewIfNeeded();
      await expectNoOverflow(page, `Personenseite ${width}`, [".hitobito-managed", ".hitobito-managed-actions"]);
      await expectTouchTargets(page, `Personenseite ${width}`, width);
      await shoot(page, "01-person", width);

      await writerPage.setViewportSize({ width, height: width > 640 ? 900 : 844 });
      await writerPage.goto("/profile/account");
      // writer@ nutzt Englisch. Die Mobile-Ansicht (Inhalt schmal) zeigt die Login-Adresse als Liste mit
      // eigenem Link «Open in jubla.db» statt des Hinweises (profile-email-change.tsx, variant «mobile»).
      await expect(writerPage.getByRole("link", { name: /Open in jubla.db/ }).first()).toBeVisible({ timeout: 30_000 });
      // Die Seitenvariante wechselt verzögert (useContentIsMobile): Ein Hinweis aus der Karten-Variante kann
      // beim Scrollen aus dem DOM verschwinden. Darum nur scrollen, wenn er sichtbar ist, mit kurzer Frist
      // statt 240 s Hängen (Auto-Wait); die Trefferflächen prüfen wir nur an sichtbaren Links.
      const own = writerPage.getByRole("note").filter({ hasText: "jubla.db" });
      if (await own.first().isVisible()) {
        await own.first().scrollIntoViewIfNeeded({ timeout: 3_000 }).catch(() => undefined);
        if (await own.first().isVisible()) await expectTouchTargets(writerPage, `Mein Konto ${width}`, width);
      }
      await expectNoOverflow(writerPage, `Mein Konto ${width}`, [".hitobito-managed", ".hitobito-managed-actions", "main section"]);
      await shoot(writerPage, "02-mein-konto", width);
    }
  } finally {
    await writerContext.close();
  }
});

test("Externe Quellen: bündige Spalten, Karten und «Passwort eingeben»", async ({ page }) => {
  test.setTimeout(240_000);
  // Gespeichertes eCamp-Passwort abgelehnt: der echte Abgleich pausiert die Verbindung (sync.pause_for_auth).
  // Der Fake nimmt jedes Passwort an, darum liefern Abgleich und Neuladen hier genau diesen Zustand.
  let paused = false;
  await page.route("**/api/integrations/connections/*/sync", async (route) => {
    paused = true;
    await route.fulfill({ status: 409, contentType: "application/json", body: JSON.stringify({ detail: { code: "auth_failed_paused", message: "auth_failed_paused" } }) });
  });
  await page.route("**/api/integrations/connections", async (route) => {
    if (route.request().method() !== "GET" || !paused) return route.fallback();
    const response = await route.fetch();
    const list = ((await response.json()) as (Connection & Record<string, unknown>)[]).map((entry) => (
      entry.display_name === ECAMP_NAME ? { ...entry, status: "needs_reauth", has_stored_password: false, last_error_code: "auth_failed" } : entry
    ));
    await route.fulfill({ response, json: list });
  });

  for (const width of WIDTHS) {
    paused = false;
    await openExternalSources(page, width);
    for (const section of ["Mitglieder", "Termine", "Aktivitäten für Fotos"]) {
      await expect(page.getByRole("heading", { level: 2, name: new RegExp(`^${section}`) })).toBeVisible();
    }
    // Spalten aller Abschnitte genau übereinander (Desktop-Tabelle)
    if (width > 640) {
      const lefts = await page.locator(".external-sources-table").evaluateAll((tables) => tables.map((table) => (
        Array.from(table.querySelectorAll("thead th")).map((cell) => Math.round(cell.getBoundingClientRect().left))
      )));
      expect(lefts.length).toBe(3);
      for (const columns of lefts.slice(1)) expect(columns).toEqual(lefts[0]);
      // Der Name bekommt den Platz (nicht die Aktionsspalte): lange Namen brechen nicht Silbe um Silbe um
      const nameWidth = await page.locator(".external-sources-table thead th").first().evaluate((cell) => cell.getBoundingClientRect().width);
      expect(nameWidth, `Namensspalte bei ${width} px`).toBeGreaterThanOrEqual(240);
    }
    await expectNoOverflow(page, `Externe Quellen ${width}`, [".external-sources-page", ".external-sources-page .table-shell", ".external-sources-table"]);
    await shoot(page, "03-externe-quellen", width);

    // eCamp: Abgleich abgelehnt -> «Passwort eingeben»
    await page.getByRole("button", { name: `${ECAMP_NAME} jetzt abgleichen` }).click();
    const enter = page.getByRole("button", { name: "Passwort eingeben" });
    await expect(enter).toBeVisible({ timeout: 30_000 });
    await expectNoOverflow(page, `Passwort eingeben ${width}`, [".external-sources-page", ".external-sources-page .table-shell", ".external-sources-table"]);
    // Meldung schliessen, damit sie die Karte nicht verdeckt
    await page.locator(".app-toast-stack").getByRole("button").first().click();
    // Sofort aufnehmen: ein späteres Neuladen der Seite (router.refresh) zeigt wieder den Stand des Fakes
    await shoot(page, "04-passwort-eingeben", width);

    // Tab-Reihenfolge in der Zeile bzw. mobilen Karte: hitobito: Name -> jetzt abgleichen -> Details;
    // eCamp: Name -> Passwort eingeben -> Details
    const hitoName = page.getByRole("button", { name: HITO_NAME, exact: true });
    await hitoName.focus();
    await page.keyboard.press("Tab");
    await expect(page.getByRole("button", { name: `${HITO_NAME} jetzt abgleichen` })).toBeFocused();
    await page.keyboard.press("Tab");
    await expect(page.getByRole("button", { name: `Details von ${HITO_NAME}` })).toBeFocused();
    const ecampName = page.getByRole("button", { name: ECAMP_NAME, exact: true });
    const ecampDetails = page.getByRole("button", { name: `Details von ${ECAMP_NAME}` });
    // Der Zustand «Passwort eingeben» kommt nur aus der abgefangenen Browser-Anfrage; ein Neuladen der
    // Serverdaten (router.refresh) zeigt wieder den Stand des Fakes. Auf langsamen Stacks passiert das
    // zwischen den Schritten - dann den Abgleich erneut auslösen und die Prüfung wiederholen.
    await expect(async () => {
      if (!(await enter.isVisible())) {
        await page.getByRole("button", { name: `${ECAMP_NAME} jetzt abgleichen` }).click();
        await expect(enter).toBeVisible({ timeout: 30_000 });
      }
      await ecampName.focus();
      await page.keyboard.press("Tab");
      await expect(enter).toBeFocused({ timeout: 2_000 });
      await page.keyboard.press("Tab");
      await expect(ecampDetails).toBeFocused({ timeout: 2_000 });
      if (width > 640) {
        // Tabelle: Knopf, Zustand und Pfeil überlappen sich nicht
        const row = page.locator("tr").filter({ has: ecampName });
        const [badge, button, details] = await Promise.all([
          row.locator(".badge").first().boundingBox(), enter.boundingBox(), row.getByRole("button", { name: `Details von ${ECAMP_NAME}` }).boundingBox(),
        ]);
        expect(button!.x, "Passwort eingeben neben dem Zustand").toBeGreaterThanOrEqual(badge!.x + badge!.width);
        expect(details!.x, "Pfeil neben Passwort eingeben").toBeGreaterThanOrEqual(button!.x + button!.width);
        expect(details!.width, "Pfeil nicht gestaucht").toBeGreaterThanOrEqual(28);
      } else {
        // Karte: «Passwort eingeben» in eigener Zeile unter dem Namen, Pfeil daneben
        const [nameBox, enterBox] = await Promise.all([ecampName.boundingBox(), enter.boundingBox()]);
        expect(enterBox!.y).toBeGreaterThan(nameBox!.y);
      }
    }).toPass({ timeout: 90_000 });
  }
});

test("Dialog «Entscheidungen» mit Einträgen und leer", async ({ page, request }) => {
  test.setTimeout(240_000);
  const ids = await conflictIds(request, state.hitobito!);
  expect(ids.length).toBeGreaterThanOrEqual(3);
  for (const width of WIDTHS) {
    const dialog = await openConflicts(page, width);
    // Name steht mehrfach im Dialog (Person, Vorschlag, «Mit … verknüpfen»), wenn es die Person in hocX schon gibt
    await expect(dialog.getByText("Lia Meier").first()).toBeVisible();
    await expect(dialog.getByRole("heading", { name: "Keine offenen Entscheidungen" })).toHaveCount(0);
    await expectNoOverflow(page, `Entscheidungen ${width}`, [".modal-shell.hitobito-conflicts", ".hitobito-conflicts .modal-content", ".hitobito-conflicts .external-sources-block:first-child .table-shell"]);
    await shoot(page, "05-entscheidungen", width);
    await page.keyboard.press("Escape");
  }

  const resolved = await request.post(`/api/integrations/hitobito/connections/${state.hitobito}/conflicts/resolve`, { data: { ids, action: "ignore" } });
  expect(resolved.ok(), await resolved.text()).toBeTruthy();
  for (const width of WIDTHS) {
    const dialog = await openConflicts(page, width);
    await expect(dialog.getByRole("heading", { name: "Keine offenen Entscheidungen" })).toBeVisible();
    await expect(dialog.getByText(/Hier erscheinen neue Personen ohne eindeutige Zuordnung/)).toBeVisible();
    // Dialog passt sich dem Inhalt an (nicht fest 760 px hoch)
    const height = await page.locator(".modal-shell.hitobito-conflicts").evaluate((element) => element.getBoundingClientRect().height);
    expect(height).toBeLessThan(width > 640 ? 700 : 844);
    await expectNoOverflow(page, `Entscheidungen leer ${width}`, [".modal-shell.hitobito-conflicts", ".hitobito-conflicts .modal-content"]);
    await shoot(page, "06-entscheidungen-leer", width);
    await page.keyboard.press("Escape");
  }
});
