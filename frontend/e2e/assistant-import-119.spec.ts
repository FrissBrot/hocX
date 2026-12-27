import { mkdirSync } from "node:fs";
import { test, expect, request as playwrightRequest, type APIRequestContext, type Page, type Route } from "@playwright/test";
import { authFiles } from "./auth";

// 1.19 I6: Termine über den Assistenten importieren – Tabelle mit Teilimport und Rückgängig, Foto über die lokale
// Texterkennung, Angebot und Ergebnis der KI-Deutung. Im E2E-Stack gibt es keinen KI-Anbieter: der Status des
// Assistenten ist abgefangen, die Deutung selbst ist ECHT – die Dock-Routen werden an die gleichwertigen Routen der
// Terminseite weitergereicht (dieselbe lokale Deutung `event_free_import`), Übernehmen und Rückgängig laufen über
// die normalen Import-Routen. Die KI-Antwort (Form B) wird aus der echten lokalen Deutung gebaut und nur im Browser
// ergänzt (die Prüfung von Schema/Belegen deckt tests/test_assistant_import_ai.py ab). Nur Testdaten.

const SHOTS = process.env.ASSISTANT_IMPORT_SHOTS ?? "test-results/assistant-import-119";
const suffix = `${Date.now()}-${Math.round(Math.random() * 1e6)}`;
const year = new Date().getFullYear() + 2;

async function mockStatus(page: Page) {
  await page.route("**/api/assistant/status", (route) => route.fulfill({
    json: {
      available: true, reason: null, max_question_chars: 2000, data_available: false, data_confidential: false, history_days: 0, quota: null,
      tariffs: { S: 1, M: 5, L: 25 }, import_available: true, import_targets: ["events"], import_ai_available: true,
    },
  }));
}

/** Dock-Routen an die gleichwertigen Routen der Terminseite (gleiche lokale Deutung, Recht «Termine bearbeiten»). */
async function proxyAnalysis(page: Page, extend?: (analysis: Record<string, unknown>, body: string) => Record<string, unknown>) {
  const forward = async (route: Route, target: string) => {
    const response = await route.fetch({ url: new URL(target, page.url()).toString() });
    const body = route.request().postData() ?? "";
    if (!response.ok() || !extend) return route.fulfill({ response });
    return route.fulfill({ response, json: extend(await response.json(), body) });
  };
  await page.route("**/api/assistant/import/analyze-text", (route) => forward(route, "/api/events/import-free/analyze-text"));
  await page.route("**/api/assistant/import/analyze-file", (route) => {
    const body = route.request().postDataBuffer()?.toString("latin1") ?? "";
    return forward(route, /filename="[^"]+\.(png|jpe?g|pdf)"/i.test(body) ? "/api/events/import-free/analyze-image" : "/api/events/import-free/analyze-file");
  });
}

async function attachFile(page: Page, file: { name: string; mimeType: string; buffer: Buffer }) {
  await page.getByRole("button", { name: "Datei oder Text anhängen" }).click();
  const chooser = page.waitForEvent("filechooser");
  await page.getByRole("menuitem", { name: "Datei oder Foto anhängen" }).click();
  await (await chooser).setFiles(file);
  await page.getByRole("button", { name: "Vorschlag erstellen" }).click();
}

/** Assistent öffnen: Knopf in der Kopfzeile, auf dem Smartphone (ohne Knopf) über das Tastenkürzel. */
async function openAssistant(page: Page) {
  const input = page.getByRole("textbox", { name: "Deine Frage" });
  if ((page.viewportSize()?.width ?? 1440) > 640) {
    await page.getByRole("button", { name: /Assistent öffnen/ }).click();
  } else {
    // Das Kürzel greift, sobald der (abgefangene) Status geladen ist
    await expect.poll(async () => {
      if (!(await input.isVisible())) await page.keyboard.press("Control+Alt+X");
      return input.isVisible();
    }, { timeout: 20_000 }).toBe(true);
  }
  await expect(input).toBeVisible();
}

async function shots(page: Page, name: string) {
  mkdirSync(SHOTS, { recursive: true });
  for (const theme of ["light", "dark"] as const) {
    await page.evaluate((value) => document.documentElement.setAttribute("data-theme", value), theme);
    await page.waitForTimeout(300);
    await page.screenshot({ path: `${SHOTS}/${name}-${page.viewportSize()?.width}-${theme}.png` });
  }
  await page.evaluate(() => document.documentElement.setAttribute("data-theme", "light"));
}

async function cleanup(request: APIRequestContext, titlePart: string) {
  const response = await request.get(`/api/events?search=${encodeURIComponent(titlePart)}`);
  if (!response.ok()) return;
  const data = (await response.json()) as { id: string; title: string }[] | { items?: { id: string; title: string }[] };
  const items = Array.isArray(data) ? data : data.items ?? [];
  for (const event of items.filter((item) => item.title.includes(titlePart))) await request.delete(`/api/events/${event.id}`);
}

test.describe.configure({ mode: "serial" });

test.describe("Importe über den Assistenten (1.19)", () => {
  let platform: APIRequestContext;
  let tenantId = "";
  let featuresBefore: string[] = [];

  test.beforeAll(async () => {
    platform = await playwrightRequest.newContext({ baseURL: process.env.PLAYWRIGHT_BASE_URL, storageState: authFiles.platformAdmin });
    const tenant = await playwrightRequest.newContext({ baseURL: process.env.PLAYWRIGHT_BASE_URL, storageState: authFiles.admin });
    const session = (await (await tenant.get("/api/auth/session")).json()) as { current_tenant: { id: string; enabled_features: string[] } };
    await tenant.dispose();
    tenantId = session.current_tenant.id;
    featuresBefore = session.current_tenant.enabled_features;
    if (!featuresBefore.includes("assistant")) {
      const response = await platform.put(`/api/admin/tenants/${tenantId}/features`, { data: { enabled_codes: [...featuresBefore, "assistant"] } });
      expect(response.ok(), await response.text()).toBeTruthy();
    }
  });

  test.afterAll(async () => {
    if (!featuresBefore.includes("assistant")) {
      await platform.put(`/api/admin/tenants/${tenantId}/features`, { data: { enabled_codes: featuresBefore } }).catch(() => undefined);
    }
    await platform.dispose();
  });

  test("Tabelle: Vorschlag, Teilimport mit ausgelassener Fehlerzeile, Ergebnis und Rückgängig", async ({ browser }) => {
    test.setTimeout(180_000);
    const context = await browser.newContext({ storageState: authFiles.admin, viewport: { width: 1440, height: 900 } });
    const page = await context.newPage();
    const title = `E2E Dock ${suffix}`;
    try {
      await mockStatus(page);
      await page.goto("/events");
      await proxyAnalysis(page);
      await openAssistant(page);
      // Drei Termine, einer mit unmöglichem Datum (Fehler, ausgelassen), einer wird abgewählt
      const csv = [`Datum;Anlass;Ort`, `14.03.${year};${title} Waldtag;Pfarreiheim`, `21.03.${year};${title} Höck;Pfadiheim`,
        `31.02.${year};${title} Unmöglich;Wald`, `28.03.${year};${title} Abgewählt;Wald`].join("\n");
      await attachFile(page, { name: "jahresprogramm.csv", mimeType: "text/csv", buffer: Buffer.from(csv, "utf-8") });
      const card = page.getByRole("region", { name: "Importvorschlag: Termine" });
      await expect(card).toBeVisible({ timeout: 30_000 });
      await expect(card.getByText("Ohne KI gedeutet")).toBeVisible();
      await expect(card.getByText("Noch nichts angelegt.")).toBeVisible();
      await shots(page, "vorschlag");
      await card.getByRole("button", { name: "Vorschau öffnen" }).click();
      await expect(page.getByRole("heading", { name: "Vorschau: Termine" })).toBeVisible();
      // Tastatur: eine Karte per Leertaste abwählen
      const skip = page.getByRole("checkbox", { name: new RegExp(`${title} Abgewählt`) });
      await skip.focus();
      await page.keyboard.press("Space");
      await expect(skip).not.toBeChecked();
      await shots(page, "vorschau");
      const created = page.waitForResponse((response) => response.url().endsWith("/api/events/import-rows") && response.request().method() === "POST");
      await page.getByRole("button", { name: "2 Termine importieren" }).click();
      const confirmDialog = page.getByRole("alertdialog");
      await expect(confirmDialog.getByText(/2 Termine anlegen · 2 Zeilen werden ausgelassen/)).toBeVisible();
      await confirmDialog.getByRole("button", { name: "Anlegen" }).click();
      const result = await (await created).json();
      expect(result.created_count).toBe(2);
      await expect(page.getByText("2 Termine angelegt")).toBeVisible({ timeout: 20_000 });
      await shots(page, "ergebnis");

      await page.getByRole("button", { name: "Rückgängig" }).click();
      const undo = page.getByRole("alertdialog");
      await expect(undo.getByText("2 Termine werden gelöscht.")).toBeVisible({ timeout: 20_000 });
      await undo.getByRole("button", { name: "2 Termine löschen" }).click();
      await expect(page.getByText(/Rückgängig gemacht: 2 gelöscht/)).toBeVisible({ timeout: 20_000 });
    } finally {
      await cleanup(context.request, title);
      await context.close();
    }
  });

  test("Foto: lokale Texterkennung liest die Terminliste, nichts geht an einen Anbieter", async ({ browser }) => {
    test.setTimeout(180_000);
    const context = await browser.newContext({ storageState: authFiles.admin, viewport: { width: 1440, height: 900 } });
    const page = await context.newPage();
    const title = `Foto${suffix.replace(/-/g, "")}`;
    const outgoing: string[] = [];
    page.on("request", (request) => {
      if (/\/api\/assistant\/(ask|import)/.test(request.url())) outgoing.push(request.url());
    });
    try {
      // Terminliste als Bild: im Browser gerendert und als PNG aufgenommen (nur Testdaten)
      const sheet = await context.newPage();
      await sheet.setViewportSize({ width: 1400, height: 500 });
      await sheet.setContent(`<body style="margin:40px;background:#fff;color:#000;font:48px/1.6 Arial,sans-serif">
        <div>14.03.${year} ${title} Waldtag</div><div>21.03.${year} ${title} Höck</div></body>`);
      const image = await sheet.screenshot({ type: "png" });
      await sheet.close();

      await mockStatus(page);
      await page.goto("/events");
      await proxyAnalysis(page);
      await openAssistant(page);
      await attachFile(page, { name: "programm.png", mimeType: "image/png", buffer: image });
      const card = page.getByRole("region", { name: "Importvorschlag: Termine" });
      await expect(card).toBeVisible({ timeout: 60_000 });
      await expect(card.getByText(new RegExp(`${title} Waldtag`))).toBeVisible();
      await expect(card.getByText("Ohne KI gedeutet")).toBeVisible();
      // Nur die Deutungs-Route des Docks (lokal), keine Frage an den Anbieter
      expect(outgoing.every((url) => url.includes("/api/assistant/import/"))).toBe(true);
    } finally {
      await cleanup(context.request, title);
      await context.close();
    }
  });

  test("KI-Deutung: Angebot mit Satz je Datei, erst der Klick deutet, Ergebnis mit Quelle je Termin (auch 390 px)", async ({ browser }) => {
    test.setTimeout(150_000);
    for (const width of [1440, 390]) {
      const context = await browser.newContext({ storageState: authFiles.admin, viewport: { width, height: 900 } });
      const page = await context.newPage();
      const title = `E2E KI ${suffix}`;
      const requests: Record<string, unknown>[] = [];
      try {
        await mockStatus(page);
        await page.goto("/events");
        await proxyAnalysis(page, (analysis, body) => {
          const sent = JSON.parse(body) as Record<string, unknown>;
          requests.push(sent);
          const ai = { form: "text", offered: true, blocked: null, used: false, error: null, dropped: 0, provider: "Infomaniak", tariff: 5, replay: null };
          if (!sent.ai) return { ...analysis, ai };
          const preview = analysis.preview as { rows: Record<string, unknown>[] };
          const rows = preview.rows.map((row) => ({ ...row, evidence_line: row.source_row ?? 1 }));
          return { ...analysis, preview: { ...preview, rows }, ai: { ...ai, offered: false, used: true, dropped: 1 } };
        });
        await openAssistant(page);
        await page.getByRole("button", { name: "Datei oder Text anhängen" }).click();
        await page.getByRole("menuitem", { name: "Text als Terminliste deuten" }).click();
        await page.getByRole("textbox", { name: "Deine Frage" }).fill(`14.3.${year} ${title} Waldweihnacht Pfarreiheim`);
        await page.getByRole("button", { name: "Vorschlag erstellen" }).click();
        const card = page.getByRole("region", { name: "Importvorschlag: Termine" });
        await expect(card.getByText(/geht der erkannte Text pseudonymisiert an Infomaniak \(Schweiz\)/)).toBeVisible({ timeout: 30_000 });
        expect(requests[0].ai).toBeUndefined();
        await shots(page, "ki-angebot");
        await card.getByRole("button", { name: "Mit KI deuten" }).click();
        await expect(card.getByText("Mit KI gedeutet")).toBeVisible();
        expect(requests[1]).toMatchObject({ ai: true, ai_ack: true });
        await expect(card.getByText("1 Angabe ohne Beleg in der Datei verworfen.")).toBeVisible();
        await card.getByRole("button", { name: "Vorschau öffnen" }).click();
        await expect(page.getByText(/^Quelle: Zeile 1 · /)).toBeVisible();
        await shots(page, "ki-ergebnis");
      } finally {
        await cleanup(context.request, title);
        await context.close();
      }
    }
  });
});
