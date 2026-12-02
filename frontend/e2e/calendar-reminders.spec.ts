import { expect, test, type APIRequestContext } from "@playwright/test";

import { CONNECTIONS_PATH, openFeedRow, startByKeyboard } from "./connections-page";

// Kalender-Abo mit Tag-Filter und «Termine und Pendenzen auf dem Gerät» (CalDAV, 1.9/1.10):
// - Assistent nur per Tastatur (Einstieg, Gerät, Termine/Pendenzen, Optionen, QR-Code, Schliessen mit Fokus zurück)
// - Profil-Download über die öffentliche Seite hinter dem QR-Code (Formular-POST, einmalig)
// - CalDAV-Abruf über dieselbe Origin wie im Betrieb (PROPFIND/REPORT durch den Proxy, /.well-known/caldav)
// - Kalender-Abo mit Tag-Filter: Vorschau und Inhalt des .ics
// Screenshots (Light/Dark × 1440/390) nur mit CALDAV_SHOTS_DIR.

const baseURL = process.env.PLAYWRIGHT_BASE_URL ?? "http://127.0.0.1:13000";
const origin = new URL(baseURL).origin;
const suffix = Date.now().toString(36);
const shotsDir = process.env.CALDAV_SHOTS_DIR;

type Credentials = {
  connection: { id: string; username: string; list_url: string; events_url: string | null };
  password: string;
  profile_token: string;
};

async function createConnection(request: APIRequestContext, name: string, extra: Record<string, unknown> = {}): Promise<Credentials> {
  const response = await request.post("/api/caldav-connections", {
    headers: { Origin: origin },
    data: { name, list_name: `hocX – Pendenzen E2E ${suffix}`, todo_scope: "all", filter_tags: [], allow_complete: false, ...extra },
  });
  expect(response.status(), await response.text()).toBe(201);
  return (await response.json()) as Credentials;
}

async function removeConnection(request: APIRequestContext, id: string) {
  await request.delete(`/api/caldav-connections/${id}`, { headers: { Origin: origin } });
}

function basic(credentials: Credentials): string {
  return "Basic " + Buffer.from(`${credentials.connection.username}:${credentials.password}`).toString("base64");
}

test.describe("Termine und Pendenzen auf dem Gerät", () => {
  test("Assistent nur per Tastatur", async ({ page }) => {
    await page.goto(CONNECTIONS_PATH);
    const entry = page.getByRole("button", { name: "Termine und Pendenzen auf dem Gerät anzeigen" });
    // Ohne Gerät: «Einrichten» in der kurzen Zeile öffnet den Assistenten direkt
    await startByKeyboard(page, "reminders", /Termine und Pendenzen auf dem Gerät anzeigen|Weiteres Gerät verbinden/);
    const dialog = page.getByRole("dialog", { name: "Termine und Pendenzen auf dem Gerät anzeigen" });
    await expect(dialog).toBeVisible();

    // Gerät per Pfeiltasten (native Radiogruppe)
    const iphone = dialog.getByRole("radio", { name: /iPhone oder iPad/ });
    await iphone.focus();
    await page.keyboard.press("Space");
    await expect(iphone).toBeChecked();
    await page.keyboard.press("Tab");
    await expect(dialog.getByRole("textbox", { name: /Name des Geräts/ })).toBeFocused();
    await page.keyboard.press("ControlOrMeta+a");
    await page.keyboard.type(`E2E iPhone ${suffix}`);

    // Schritt 2 per Enter im Formular: Termine und Pendenzen vorausgewählt, Leertaste schaltet
    await page.keyboard.press("Enter");
    await expect(dialog.getByRole("heading", { name: "Was soll auf dem Gerät erscheinen?" })).toBeFocused();
    const events = dialog.getByRole("checkbox", { name: /^Termine/ });
    await expect(events).toBeChecked();
    await expect(dialog.getByRole("checkbox", { name: /^Pendenzen/ })).toBeChecked();
    await events.focus();
    await page.keyboard.press("Space");
    await expect(events).not.toBeChecked();
    await page.keyboard.press("Space");
    await expect(events).toBeChecked();

    // Schritt 3: Optionen mit Standards
    await dialog.getByRole("button", { name: "Weiter" }).focus();
    await page.keyboard.press("Enter");
    await expect(dialog.getByRole("heading", { name: "Optionen" })).toBeFocused();
    await expect(dialog.getByRole("switch", { name: /Abhaken in der App/ })).not.toBeChecked();
    await expect(dialog.getByRole("switch", { name: /Ferien & Feiertage/ })).not.toBeChecked();

    await dialog.getByRole("button", { name: "Einrichten" }).focus();
    await page.keyboard.press("Enter");
    await expect(dialog.getByRole("heading", { name: "Auf dem iPhone oder iPad einrichten" })).toBeFocused();
    await expect(dialog.getByText(/eigenes Passwort nur für dieses Gerät/)).toBeVisible();
    await expect(dialog.getByRole("img", { name: /QR-Code/ })).toBeVisible();
    await expect(dialog.getByText(/Warte auf das Gerät/)).toBeVisible();
    const manual = dialog.getByRole("button", { name: "Lieber von Hand einrichten" });
    await manual.focus();
    await page.keyboard.press("Enter");
    await expect(dialog.getByText("Benutzername")).toBeVisible();

    if (shotsDir) await page.screenshot({ path: `${shotsDir}/wizard-setup-keyboard.png`, fullPage: true });

    await page.keyboard.press("Escape");
    await expect(dialog).toBeHidden();
    await expect(entry.or(page.getByRole("button", { name: "Weiteres Gerät verbinden" }))).toBeFocused();
    await expect(page.getByText(`E2E iPhone ${suffix}`)).toBeVisible();

    // Aufräumen
    const list = (await (await page.request.get("/api/caldav-connections")).json()) as { id: string; name: string }[];
    for (const item of list.filter((entryItem) => entryItem.name === `E2E iPhone ${suffix}`)) await removeConnection(page.request, item.id);
  });

  test("Profil-Download über die Seite hinter dem QR-Code, einmalig", async ({ page, browser }) => {
    const credentials = await createConnection(page.request, `E2E Profil ${suffix}`);
    // Das iPhone ist nicht angemeldet: neuer Kontext ohne Sitzung
    const anonymous = await browser.newContext({ storageState: { cookies: [], origins: [] } });
    const phone = await anonymous.newPage();
    await phone.goto(`/connections/apple-profile#t=${credentials.profile_token}`);
    // Ticket bleibt bis zum Tippen in der Adresszeile («In Safari öffnen» nimmt es mit)
    await expect(phone.getByRole("button", { name: "Profil laden" })).toBeVisible();
    expect(phone.url()).toContain("#t=");
    await expect(phone.getByText(/Kompass-Symbol/)).toBeVisible();
    // POST -> 303 -> GET-Download (Safari auf iOS lädt Dateien aus POST-Antworten per GET nach)
    const profileRequests: string[] = [];
    phone.on("request", (request) => {
      if (request.url().includes("/api/public/caldav-profile")) profileRequests.push(`${request.method()} ${new URL(request.url()).pathname}`);
    });
    const download = phone.waitForEvent("download");
    await phone.getByRole("button", { name: "Profil laden" }).click();
    const file = await download;
    expect(profileRequests[0]).toBe("POST /api/public/caldav-profile");
    expect(profileRequests[1]).toMatch(/^GET \/api\/public\/caldav-profile\/d\/[^/]+\/hocx-pendenzen\.mobileconfig$/);
    expect(phone.url()).not.toContain("#t=");
    // Ein GET auf die POST-Route endet auf der Seite statt in «Method Not Allowed»
    const stray = await anonymous.request.get("/api/public/caldav-profile", { maxRedirects: 0 });
    expect(stray.status()).toBe(303);
    expect(stray.headers()["location"]).toBe("/connections/apple-profile");
    const path = await file.path();
    const fs = await import("node:fs");
    const content = fs.readFileSync(path, "utf-8");
    expect(content).toContain("com.apple.caldav.account");
    expect(content).toContain(credentials.connection.username);
    expect(file.suggestedFilename()).toMatch(/\.mobileconfig$/);

    // Zweiter Versuch mit demselben Ticket: verständliche Meldung statt Profil
    await phone.goto(`/connections/apple-profile#t=${credentials.profile_token}`);
    await phone.getByRole("button", { name: "Profil laden" }).click();
    await expect(phone.getByText(/abgelaufen oder wurde schon benutzt/)).toBeVisible();
    await anonymous.close();
    await removeConnection(page.request, credentials.connection.id);
  });

  test("CalDAV über dieselbe Origin: well-known, PROPFIND, REPORT, Widerruf", async ({ page, playwright }) => {
    const todo = await page.request.post("/api/todos", { headers: { Origin: origin }, data: { task: `E2E CalDAV ${suffix}` } });
    expect(todo.ok(), await todo.text()).toBeTruthy();
    const credentials = await createConnection(page.request, `E2E DAV ${suffix}`);
    const dav = await playwright.request.newContext({ baseURL, storageState: { cookies: [], origins: [] } });

    const wellKnown = await dav.fetch("/.well-known/caldav", { method: "PROPFIND", maxRedirects: 0, headers: { Depth: "0" } });
    expect([301, 308]).toContain(wellKnown.status());
    expect(wellKnown.headers()["location"]).toMatch(/\/api\/caldav\/$/);

    const unauthenticated = await dav.fetch("/api/caldav/", { method: "PROPFIND", headers: { Depth: "0" } });
    expect(unauthenticated.status()).toBe(401);

    const propfind = await dav.fetch(new URL(credentials.connection.list_url).pathname, {
      method: "PROPFIND",
      headers: { Depth: "1", Authorization: basic(credentials), "Content-Type": "application/xml" },
      data: '<?xml version="1.0"?><d:propfind xmlns:d="DAV:"><d:prop><d:getetag/><d:displayname/></d:prop></d:propfind>',
    });
    expect(propfind.status()).toBe(207);
    const body = await propfind.text();
    expect(body).toContain(`E2E CalDAV ${suffix}`);

    const report = await dav.fetch(new URL(credentials.connection.list_url).pathname, {
      method: "REPORT",
      headers: { Depth: "1", Authorization: basic(credentials), "Content-Type": "application/xml" },
      data: '<?xml version="1.0"?><d:sync-collection xmlns:d="DAV:" xmlns:c="urn:ietf:params:xml:ns:caldav"><d:sync-token/><d:sync-level>1</d:sync-level><d:prop><d:getetag/><c:calendar-data/></d:prop></d:sync-collection>',
    });
    expect(report.status()).toBe(207);
    expect(await report.text()).toContain("BEGIN:VTODO");

    await removeConnection(page.request, credentials.connection.id);
    const revoked = await dav.fetch("/api/caldav/", { method: "PROPFIND", headers: { Depth: "0", Authorization: basic(credentials) } });
    expect(revoked.status()).toBe(401);
    await dav.dispose();
  });

  test("Sammlung «Termine»: im Home gelistet, VEVENT, nur lesend", async ({ page, playwright }) => {
    const date = new Date(Date.now() + 2 * 86400000).toISOString().slice(0, 10);
    const created = await page.request.post("/api/events", { headers: { Origin: origin }, data: { title: `E2E DAV-Termin ${suffix}`, event_date: date } });
    expect(created.ok(), await created.text()).toBeTruthy();
    const credentials = await createConnection(page.request, `E2E DAV Termine ${suffix}`, {
      include_events: true,
      event_list_name: `hocX – Termine E2E ${suffix}`,
    });
    expect(credentials.connection.events_url).toBeTruthy();
    const eventsPath = new URL(credentials.connection.events_url!).pathname;
    const dav = await playwright.request.newContext({ baseURL, storageState: { cookies: [], origins: [] } });
    const headers = { Authorization: basic(credentials), "Content-Type": "application/xml" };

    const home = await dav.fetch(eventsPath.replace(/events\/$/, ""), {
      method: "PROPFIND",
      headers: { ...headers, Depth: "1" },
      data: '<?xml version="1.0"?><d:propfind xmlns:d="DAV:" xmlns:c="urn:ietf:params:xml:ns:caldav"><d:prop><d:displayname/><c:supported-calendar-component-set/><d:current-user-privilege-set/></d:prop></d:propfind>',
    });
    expect(home.status()).toBe(207);
    const homeBody = await home.text();
    expect(homeBody).toContain(`hocX – Termine E2E ${suffix}`);
    expect(homeBody).toContain('name="VEVENT"');
    expect(homeBody).toContain('name="VTODO"');

    const report = await dav.fetch(eventsPath, {
      method: "REPORT",
      headers: { ...headers, Depth: "1" },
      data: '<?xml version="1.0"?><d:sync-collection xmlns:d="DAV:" xmlns:c="urn:ietf:params:xml:ns:caldav"><d:sync-token/><d:sync-level>1</d:sync-level><d:prop><d:getetag/><c:calendar-data/></d:prop></d:sync-collection>',
    });
    expect(report.status()).toBe(207);
    const reportBody = await report.text();
    expect(reportBody).toContain("BEGIN:VEVENT");
    expect(reportBody).toContain(`E2E DAV-Termin ${suffix}`);
    const href = /<d:href>([^<]*event-[^<]*\.ics)<\/d:href>/.exec(reportBody)?.[1];
    expect(href).toBeTruthy();

    const put = await dav.fetch(href!, { method: "PUT", headers: { Authorization: basic(credentials), "Content-Type": "text/calendar" }, data: "BEGIN:VCALENDAR\r\nEND:VCALENDAR\r\n" });
    expect(put.status()).toBe(403);
    expect(await put.text()).toContain("need-privileges");
    const remove = await dav.fetch(href!, { method: "DELETE", headers: { Authorization: basic(credentials) } });
    expect(remove.status()).toBe(403);

    await removeConnection(page.request, credentials.connection.id);
    await dav.dispose();
  });
});

test.describe("Kalender-Abo mit Tag-Filter", () => {
  test("Tag wählen, Vorschau, nur passende Termine im .ics", async ({ page }) => {
    const tag = `E2E-Tag-${suffix}`;
    const today = new Date();
    const date = new Date(today.getTime() + 3 * 86400000).toISOString().slice(0, 10);
    for (const [title, eventTag] of [[`E2E Mit Tag ${suffix}`, tag], [`E2E Ohne Tag ${suffix}`, null]] as const) {
      const response = await page.request.post("/api/events", { headers: { Origin: origin }, data: { title, event_date: date, tag: eventTag } });
      expect(response.ok(), await response.text()).toBeTruthy();
    }
    await page.goto(CONNECTIONS_PATH);
    const card = await openFeedRow(page, "events");
    const trigger = card.getByRole("button", { name: "Nur mit diesen Tags" });
    await trigger.focus();
    await page.keyboard.press("Enter");
    // Fokus liegt nach dem Öffnen im Suchfeld (SearchableMultiSelect-Vertrag)
    await page.keyboard.type(tag);
    await page.keyboard.press("Enter");
    await page.keyboard.press("Escape");
    await expect(card.getByRole("button", { name: `Tag «${tag}» entfernen` })).toBeVisible();
    await expect(card.getByText(/Zurzeit passt 1 Termin/)).toBeVisible();

    const enable = card.getByRole("button", { name: "Abo erstellen" });
    if (await enable.isVisible()) await enable.click();
    await expect(card.getByText("Abo-URL")).toBeVisible();
    if (shotsDir) await page.screenshot({ path: `${shotsDir}/feed-tag-filter.png`, fullPage: true });

    const feeds = (await (await page.request.get("/api/calendar-feeds")).json()) as { kind: string; path: string; filter_tags: string[] }[];
    const events = feeds.find((feed) => feed.kind === "events");
    expect(events?.filter_tags).toEqual([tag]);
    const ics = await (await page.request.get(events!.path)).text();
    expect(ics).toContain(`E2E Mit Tag ${suffix}`);
    expect(ics).not.toContain(`E2E Ohne Tag ${suffix}`);

    // Filter wieder leeren: gleiche URL
    await card.getByRole("button", { name: `Tag «${tag}» entfernen` }).click();
    await expect.poll(async () => ((await (await page.request.get("/api/calendar-feeds")).json()) as { kind: string; path: string; filter_tags: string[] }[]).find((feed) => feed.kind === "events")?.filter_tags).toEqual([]);
    const after = ((await (await page.request.get("/api/calendar-feeds")).json()) as { kind: string; path: string }[]).find((feed) => feed.kind === "events");
    expect(after?.path).toBe(events?.path);
  });
});

test.describe("Screenshots Verbindungen", () => {
  test.skip(!shotsDir, "nur mit CALDAV_SHOTS_DIR");
  test.setTimeout(240_000);

  test("Light/Dark × 1440/390", async ({ browser }) => {
    for (const scheme of ["light", "dark"] as const) {
      // 390 px: Assistent auf dem Smartphone in profile-mobile.spec.ts (1.11)
      for (const width of [1440]) {
        const context = await browser.newContext({ storageState: "e2e/.auth/admin.json", colorScheme: scheme, viewport: { width, height: width > 600 ? 900 : 844 } });
        const page = await context.newPage();
        await page.goto(CONNECTIONS_PATH);
        await page.evaluate((value) => document.documentElement.setAttribute("data-theme", value), scheme);
        await page.waitForLoadState("networkidle").catch(() => undefined);
        await page.screenshot({ path: `${shotsDir}/connections-${scheme}-${width}.png`, fullPage: true });

        await startByKeyboard(page, "reminders", /Termine und Pendenzen auf dem Gerät anzeigen|Weiteres Gerät verbinden/);
        const dialog = page.getByRole("dialog");
        await dialog.getByRole("radio", { name: /iPhone oder iPad/ }).check();
        await dialog.getByRole("textbox", { name: /Name des Geräts/ }).fill(`Screenshot ${scheme} ${width}`);
        await page.screenshot({ path: `${shotsDir}/wizard-device-${scheme}-${width}.png`, fullPage: false });
        await dialog.getByRole("button", { name: "Weiter" }).click();
        await page.screenshot({ path: `${shotsDir}/wizard-content-${scheme}-${width}.png`, fullPage: false });
        await dialog.getByRole("button", { name: "Weiter" }).click();
        await page.screenshot({ path: `${shotsDir}/wizard-options-${scheme}-${width}.png`, fullPage: false });
        await dialog.getByRole("button", { name: "Einrichten" }).click();
        await expect(dialog.getByRole("heading", { name: "Auf dem iPhone oder iPad einrichten" })).toBeVisible();
        await page.waitForTimeout(300);
        await page.screenshot({ path: `${shotsDir}/wizard-setup-${scheme}-${width}.png`, fullPage: false });
        await dialog.getByRole("button", { name: "Später fertigstellen" }).click();

        const list = (await (await page.request.get("/api/caldav-connections")).json()) as { id: string; name: string }[];
        for (const item of list.filter((entry) => entry.name.startsWith("Screenshot "))) {
          if (item.name !== `Screenshot ${scheme} ${width}`) continue;
          await page.reload();
          await page.evaluate((value) => document.documentElement.setAttribute("data-theme", value), scheme);
          await page.screenshot({ path: `${shotsDir}/connections-with-device-${scheme}-${width}.png`, fullPage: true });
          await page.request.delete(`/api/caldav-connections/${item.id}`, { headers: { Origin: origin } });
        }

        const anonymous = await browser.newContext({ storageState: { cookies: [], origins: [] }, colorScheme: scheme, viewport: { width, height: width > 600 ? 900 : 844 } });
        const phone = await anonymous.newPage();
        await phone.goto("/connections/apple-profile#t=abcdefghijklmnopqrstuvwxyz012345");
        await phone.evaluate((value) => document.documentElement.setAttribute("data-theme", value), scheme);
        await phone.screenshot({ path: `${shotsDir}/apple-profile-${scheme}-${width}.png`, fullPage: true });
        await anonymous.close();
        await context.close();
      }
    }
    // Zugangslinks mit Vereinseinstellung
    for (const scheme of ["light", "dark"] as const) {
      for (const width of [1440, 390]) {
        const context = await browser.newContext({ storageState: "e2e/.auth/admin.json", colorScheme: scheme, viewport: { width, height: width > 600 ? 900 : 844 } });
        const page = await context.newPage();
        await page.goto("/tenant-settings/links");
        await page.evaluate((value) => document.documentElement.setAttribute("data-theme", value), scheme);
        await page.waitForLoadState("networkidle").catch(() => undefined);
        await page.screenshot({ path: `${shotsDir}/tenant-links-${scheme}-${width}.png`, fullPage: true });
        await context.close();
      }
    }
  });
});
