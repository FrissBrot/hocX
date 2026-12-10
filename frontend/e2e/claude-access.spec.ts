import crypto from "node:crypto";
import fs from "node:fs/promises";
import path from "node:path";

import { expect, request, test, type APIRequestContext, type BrowserContext } from "@playwright/test";
import { CONNECTIONS_PATH, startByKeyboard } from "./connections-page";

import { authFiles, platformAdminSpecPasskeyFile, tenantTotpFile } from "./auth";
import { SoftPasskey, STEP_UP_WINDOW_MS, stepUpHeaders } from "./soft-passkey";
import { confirmedRequest, confirmStepUpDialog, confirmTenantStepUp, withTenantStepUp } from "./step-up";
import { freshTotpCode, markTotpCounterUsed } from "./totp";
import { uniquePng } from "./unique-fixture";

// Claude-Zugriff 1.8/1.10 (MCP-Connector, nur lesend) mit Schein-OAuth-Client (Plan Paket 14):
// Verein schaltet frei, Person legt die Verbindung per Tastatur an, verbindet über die
// Zustimmungsseite (echter Browser: /oauth/authorize → /claude-connect → Formular-POST mit
// complete_token → 303 an den Client), ruft über /mcp ab, ändert den Filter, verliert ein Recht,
// der Plattform-Admin sperrt global, die Person widerruft.
//
// Der Connector läuft im E2E-Stack ohne TLS auf 127.0.0.1:18100, heisst nach aussen aber
// https://connect-e2e.test (docker-compose.e2e.yml): der Browser-Kontext leitet diese Origin per
// route.fetch dorthin um. So laufen CSP (form-action), __Secure-Cookie und die https-Prüfung der
// Zustimmungsseite wie produktiv. Der Client (https://claude-e2e.test) existiert nur als Route.
// Eigenes Projekt «tenant-claude» (playwright.config.ts): schaltet Feature, Plattform-Schalter und
// Vereinseinstellungen des Demo-Mandanten um.

const ADMIN_EMAIL = process.env.E2E_USER_EMAIL ?? "admin@hocx.local";
const baseURL = process.env.PLAYWRIGHT_BASE_URL ?? "http://127.0.0.1:13000";
const origin = new URL(baseURL).origin;
const CONNECTOR_PUBLIC = "https://connect-e2e.test";
const CONNECTOR_DIRECT = process.env.E2E_CLAUDE_CONNECTOR_URL ?? "http://127.0.0.1:18100";
const CLIENT_ID = "https://claude-e2e.test/client-metadata";
const REDIRECT_URI = "https://claude-e2e.test/callback";
const RESOURCE = `${CONNECTOR_PUBLIC}/mcp`;
const CONNECTION_NAME = `E2E Vorstand ${Date.now().toString(36)}`;

type Json = Record<string, any>;

async function api(storageState: string): Promise<APIRequestContext> {
  return request.newContext({ baseURL, storageState, extraHTTPHeaders: { Origin: origin } });
}

async function platformSwitch(admin: APIRequestContext, passkey: SoftPasskey, enabled: boolean) {
  const body = JSON.stringify({ enabled });
  const headers = await stepUpHeaders(admin, passkey, origin, "platform-settings", "PUT", "/api/admin/claude-access", body);
  const response = await admin.put("/api/admin/claude-access", { headers: { ...headers, "content-type": "application/json" }, data: body });
  expect(response.ok(), await response.text()).toBeTruthy();
}

async function putTenantSettings(tenant: APIRequestContext, changes: Json) {
  const current = (await (await tenant.get("/api/claude-access/tenant")).json()) as Json;
  const body = {
    enabled: current.enabled, areas: current.areas, allow_photo_originals: current.allow_photo_originals, user_mode: current.user_mode,
    max_expiry_days: current.max_expiry_days, force_name_masking: current.force_name_masking, acknowledged: true, ...changes,
  };
  const response = await withTenantStepUp(tenant, ADMIN_EMAIL, () => tenant.put("/api/claude-access/tenant", { data: body }));
  expect(response.ok(), await response.text()).toBeTruthy();
  return (await response.json()) as Json;
}

// Browser: https://connect-e2e.test → Connector im Stack (Antwort inkl. Set-Cookie und Weiterleitung
// unverändert an den Browser); https://claude-e2e.test/callback → Schein-Client, merkt sich die URL.
async function routeConnectorAndClient(context: BrowserContext): Promise<{ callbacks: URL[] }> {
  const callbacks: URL[] = [];
  await context.route(`${CONNECTOR_PUBLIC}/**`, async (route) => {
    const original = route.request();
    const target = original.url().replace(CONNECTOR_PUBLIC, CONNECTOR_DIRECT);
    const headers = { ...(await original.allHeaders()), host: new URL(CONNECTOR_PUBLIC).host };
    const response = await route.fetch({ url: target, headers, maxRedirects: 0 });
    const location = response.headers()["location"] ?? "";
    if (location.startsWith("https://claude-e2e.test/")) {
      // 303 des Connectors an den Client: Chromium bricht einer abgefangenen POST-Navigation die
      // Weiterleitung auf einen zweiten abgefangenen Host ab (chrome-error). Der Schein-Client nimmt
      // den Rücksprung deshalb hier entgegen (Code, state, iss aus derselben Antwort).
      callbacks.push(new URL(location));
      await route.fulfill({ status: 200, contentType: "text/html", body: "<!doctype html><title>E2E-Client</title><h1>E2E-Client</h1>" });
      return;
    }
    await route.fulfill({ response });
  });
  await context.route("https://claude-e2e.test/**", async (route) => {
    callbacks.push(new URL(route.request().url()));
    await route.fulfill({ status: 200, contentType: "text/html", body: "<!doctype html><title>E2E-Client</title><h1>E2E-Client</h1>" });
  });
  return { callbacks };
}

function pkce() {
  const verifier = crypto.randomBytes(48).toString("base64url");
  const challenge = crypto.createHash("sha256").update(verifier).digest("base64url");
  return { verifier, challenge };
}

async function exchangeCode(code: string, verifier: string): Promise<Json> {
  const connector = await request.newContext({ baseURL: CONNECTOR_DIRECT });
  try {
    const response = await connector.post("/oauth/token", {
      form: { grant_type: "authorization_code", code, client_id: CLIENT_ID, redirect_uri: REDIRECT_URI, code_verifier: verifier, resource: RESOURCE },
    });
    expect(response.ok(), await response.text()).toBeTruthy();
    return (await response.json()) as Json;
  } finally {
    await connector.dispose();
  }
}

// Ein Werkzeugaufruf über /mcp wie Claude (stateless, JSON-Antworten). ok = 200 und kein isError.
async function callTool(accessToken: string, name: string, args: Json = {}): Promise<{ ok: boolean; status: number; text: string }> {
  const connector = await request.newContext({ baseURL: CONNECTOR_DIRECT });
  try {
    const headers = {
      authorization: `Bearer ${accessToken}`, accept: "application/json, text/event-stream", "content-type": "application/json",
      "mcp-protocol-version": "2025-11-25", host: new URL(CONNECTOR_PUBLIC).host,
    };
    const response = await connector.post("/mcp", {
      headers, data: { jsonrpc: "2.0", id: 1, method: "tools/call", params: { name, arguments: args } },
    });
    const text = await response.text();
    if (!response.ok()) return { ok: false, status: response.status(), text };
    const result = (JSON.parse(text) as Json).result as Json | undefined;
    const content = (result?.content ?? []) as { text?: string }[];
    return { ok: !!result && result.isError === false, status: response.status(), text: content.map((part) => part.text ?? "").join("\n") };
  } finally {
    await connector.dispose();
  }
}

// Foto in die Galerie laden (wie photo-viewer.spec.ts), liefert die Public-ID
async function uploadPng(api: APIRequestContext, name: string, eventId?: string): Promise<string> {
  const buffer = uniquePng(await fs.readFile(path.join("e2e/fixtures/photos/sample.png")));
  const multipart: Record<string, any> = { files: { name, mimeType: "image/png", buffer } };
  if (eventId) multipart.event_id = eventId;
  const response = await api.post("/api/files/gallery-uploads", { multipart });
  expect(response.ok(), await response.text()).toBeTruthy();
  const job = (await response.json()) as Json;
  await expect
    .poll(async () => ((await (await api.get(`/api/files/gallery-upload-jobs/${job.id}`)).json()) as Json).status, { timeout: 60_000 })
    .toBe("done");
  const detail = (await (await api.get(`/api/files/gallery-upload-jobs/${job.id}`)).json()) as Json;
  return detail.imported_items[0].id as string;
}

test.describe.configure({ mode: "serial" });

test.describe("Claude-Zugriff", () => {
  let platform: APIRequestContext;
  let tenant: APIRequestContext;
  let passkey: SoftPasskey;
  let tenantId: string;
  let featuresBefore: string[] = [];

  test.beforeAll(async () => {
    // Step-ups warten bei erschöpftem Budget bis zum Fensterende (soft-passkey.ts, stepUpHeaders)
    test.setTimeout(STEP_UP_WINDOW_MS + 60_000);
    const loaded = await SoftPasskey.load(platformAdminSpecPasskeyFile("claude-access"));
    expect(loaded, "Software-Passkey aus auth.setup.ts fehlt").toBeTruthy();
    passkey = loaded!;
    platform = await api(authFiles.platformAdmin);
    tenant = await api(authFiles.admin);
    const session = (await (await tenant.get("/api/auth/session")).json()) as Json;
    tenantId = session.current_tenant.id as string;
    featuresBefore = session.current_tenant.enabled_features as string[];
    // Feature buchen (Standard: in keinem Plan) und den globalen Schalter einschalten (Standard aus)
    const features = await platform.put(`/api/admin/tenants/${tenantId}/features`, {
      data: { enabled_codes: [...new Set([...featuresBefore, "claude_access"])] },
    });
    expect(features.ok(), await features.text()).toBeTruthy();
    await platformSwitch(platform, passkey, true);
    // Höchstens 3 offene Verbindungen je Person: Reste früherer Läufe widerrufen
    const mine = await tenant.get("/api/claude-access/me/connections");
    for (const item of mine.ok() ? ((await mine.json()) as Json[]) : []) {
      if (item.status === "pending" || item.status === "active") await tenant.post(`/api/claude-access/me/connections/${item.id}/revoke`);
    }
  });

  test.afterAll(async () => {
    test.setTimeout(STEP_UP_WINDOW_MS + 60_000);
    try {
      await putTenantSettings(tenant, { enabled: false }).catch(() => undefined);
      await platformSwitch(platform, passkey, false).catch(() => undefined);
      await platform.put(`/api/admin/tenants/${tenantId}/features`, { data: { enabled_codes: featuresBefore } });
    } finally {
      await platform.dispose();
      await tenant.dispose();
    }
  });

  test("Zustimmungsseite ohne gültige Anfrage", async ({ page }) => {
    await page.goto("/claude-connect#request=e2e_unknown_request");
    await expect(page.getByRole("heading", { name: "Claude mit hocX verbinden" })).toBeVisible();
    await expect(page.getByText(/abgelaufen oder wurde schon verwendet/)).toBeVisible();
    await expect(page.getByRole("link", { name: "Zu den Verbindungen" }).first()).toBeVisible();
  });

  test("verbinden, abrufen, Filter ändern, Recht entziehen, Admin sperrt, Widerruf", async ({ page, context }) => {
    test.setTimeout(240_000 + STEP_UP_WINDOW_MS);

    // Verein: Mandant-Einstellungen › Claude-Zugriff (Freigabe mit Step-up und Hinweis)
    await putTenantSettings(tenant, { enabled: true, areas: { protocols: true, photos: true, todos: true, events: true }, user_mode: "only_listed" });
    await page.goto("/tenant-settings/claude");
    await expect(page.getByRole("heading", { level: 1 })).toBeVisible();
    // sich selbst freischalten (Modus «nur ausgewählte»)
    const users = (await (await tenant.post("/api/claude-access/tenant/users/search", { data: { q: ADMIN_EMAIL } })).json()) as Json;
    const me = (users.items as Json[]).find((item) => item.email === ADMIN_EMAIL);
    expect(me, "Admin in der Mitgliederliste").toBeTruthy();
    const allow = await withTenantStepUp(tenant, ADMIN_EMAIL, () => tenant.put(`/api/claude-access/tenant/users/${me!.id}`, { data: { state: "allowed" } }));
    expect(allow.ok(), await allow.text()).toBeTruthy();

    // Person: Mein Profil › Verbindungen › Claude (Zeile «Einrichten» bzw. «Claude verbinden»), nur Tastatur
    await confirmTenantStepUp(page.request, ADMIN_EMAIL);
    await page.goto(CONNECTIONS_PATH);
    await startByKeyboard(page, "claude", "Claude verbinden");
    const dialog = page.getByRole("dialog", { name: "Claude verbinden" });
    await expect(dialog).toBeVisible();
    // 1.11: Schritt «Zweck und Laufzeit», Vorlage «Protokolle zusammenfassen» vorgewählt
    await expect(dialog.getByRole("radio", { name: /Protokolle zusammenfassen/ })).toBeChecked();
    const nameField = dialog.getByRole("textbox", { name: /Name der Verbindung/ });
    await nameField.fill(CONNECTION_NAME);
    await nameField.press("Enter");
    // Bereiche: Protokolle und Pendenzen aus der Vorlage; Termine per Leertaste an und wieder aus
    await expect(dialog.getByRole("heading", { name: "Was darf Claude lesen?" })).toBeFocused();
    await expect(dialog.getByRole("checkbox", { name: /Protokolle/ })).toBeChecked();
    await expect(dialog.getByRole("checkbox", { name: /Pendenzen/ })).toBeChecked();
    const events = dialog.getByRole("checkbox", { name: /Termine/ });
    await events.focus();
    await page.keyboard.press("Space");
    await expect(events).toBeChecked();
    await page.keyboard.press("Space");
    await expect(events).not.toBeChecked();
    // Live-Vorschau mit echten Zahlen
    const preview = dialog.getByRole("complementary", { name: "Was Claude sehen würde" });
    await expect(preview.getByText("Protokolle", { exact: true })).toBeVisible();
    await expect(preview.locator(".claude-preview-number").first()).toHaveText(/^\d/);
    await dialog.getByRole("button", { name: "Weiter" }).press("Enter");
    await expect(dialog.getByText(/Maskiert werden nur bekannte Namen/).first()).toBeVisible();
    await expect(dialog.getByRole("switch", { name: /Nur offene Pendenzen/ })).toBeChecked();
    // 1.11 Standard «nichts»: ohne Freigabe geht es nicht weiter, Vorschau zeigt 0
    await expect(dialog.getByText(/Noch nichts freigegeben/).first()).toBeVisible();
    await dialog.getByRole("button", { name: "Weiter" }).press("Enter");
    await expect(dialog.getByRole("status").filter({ hasText: /Wähle bei Protokolle aus/ })).toBeVisible();
    // Freigabe per Tastatur: «Alle Vorlagen» und «Alle Pendenzen» (Leertaste auf dem Schalter)
    for (const name of ["Alle Vorlagen freigeben", "Alle Pendenzen freigeben"]) {
      const release = dialog.getByRole("switch", { name });
      await release.focus();
      await page.keyboard.press("Space");
      await expect(release).toBeChecked();
    }
    await expect(dialog.getByText(/Weit offen: Claude sieht alle abgeschlossenen Protokolle/)).toBeVisible();
    await dialog.getByRole("button", { name: "Weiter" }).press("Enter");
    // Prüfen: ohne Hinweis-Bestätigung geht es nicht weiter
    await dialog.getByRole("button", { name: "Verbindung anlegen" }).press("Enter");
    await expect(dialog.getByRole("status").filter({ hasText: "Bestätige zuerst den Hinweis." })).toBeVisible();
    await dialog.getByRole("checkbox", { name: /gebe diese Daten/ }).press("Space");
    await dialog.getByRole("button", { name: "Verbindung anlegen" }).press("Enter");
    // 1.13: neue Verbindung = Bestätigung genau dieser Anfrage (auch bei frischer Sitzung)
    await confirmStepUpDialog(page, ADMIN_EMAIL);
    await expect(dialog.getByRole("heading", { name: "In Claude verbinden" })).toBeVisible();
    await expect(dialog.getByText("Warte auf Claude.")).toBeVisible();
    await expect(dialog.getByText(RESOURCE, { exact: true })).toBeVisible();

    // Schein-Client in einem zweiten Tab: /oauth/authorize → Zustimmungsseite → Formular-POST → Code
    const { callbacks } = await routeConnectorAndClient(context);
    const { verifier, challenge } = pkce();
    const state = crypto.randomBytes(12).toString("hex");
    const authorize = new URL(`${CONNECTOR_PUBLIC}/oauth/authorize`);
    for (const [key, value] of Object.entries({
      response_type: "code", client_id: CLIENT_ID, redirect_uri: REDIRECT_URI, code_challenge: challenge, code_challenge_method: "S256",
      state, resource: RESOURCE, scope: "hocx.read",
    })) authorize.searchParams.set(key, value);
    const claudeTab = await context.newPage();
    await claudeTab.goto(authorize.toString());
    await expect(claudeTab).toHaveURL(/\/claude-connect#request=/);
    await expect(claudeTab.getByRole("heading", { name: "Claude mit hocX verbinden" })).toBeVisible();
    await expect(claudeTab.getByText("claude-e2e.test").first()).toBeVisible();
    // Mehrere vorbereitete Verbindungen: Auswahl als Radio; eine einzige steht direkt da
    const choice = claudeTab.getByRole("radio", { name: new RegExp(CONNECTION_NAME) });
    if (await choice.count()) await choice.check();
    else await expect(claudeTab.getByText(CONNECTION_NAME).first()).toBeVisible();
    await expect(claudeTab.getByText("Claude ändert und löscht nichts")).toBeVisible();
    await expect(claudeTab.getByRole("region", { name: "Was Claude lesen darf" }).getByText("Alle Vorlagen")).toBeVisible();
    // Zustimmung gibt Claude Zugriff: Bestätigung genau dieser Zustimmung (1.13); Abbrechen steht vor Verbinden
    await claudeTab.getByRole("button", { name: "Verbinden" }).click();
    await confirmStepUpDialog(claudeTab, ADMIN_EMAIL);
    await expect.poll(() => callbacks.length, { timeout: 20_000 }).toBeGreaterThan(0);
    const callback = callbacks[callbacks.length - 1];
    expect(callback.searchParams.get("state")).toBe(state);
    const code = callback.searchParams.get("code");
    expect(code, callback.toString()).toBeTruthy();
    expect(claudeTab.url()).not.toContain("complete_token");
    await claudeTab.close();

    // Token holen: danach merkt der Assistent im ersten Tab die Verbindung selbst (Abfrage alle 4 s)
    const issued = await exchangeCode(code!, verifier);
    const accessToken = issued.access_token as string;
    await expect(dialog.getByRole("heading", { name: "Verbunden" })).toBeVisible({ timeout: 20_000 });
    await expect(dialog.getByText(/Claude kann jetzt die freigegebenen Daten lesen/)).toBeVisible();
    await dialog.getByRole("button", { name: "Fertig" }).press("Enter");
    await expect(dialog).toHaveCount(0);
    await expect(page.getByText(CONNECTION_NAME).first()).toBeVisible();

    // Abrufen: nur abgeschlossene Protokolle (Abgleich mit dem Status in der App), Namen maskiert
    const listed = await callTool(accessToken, "protocols_list");
    expect(listed.ok, listed.text).toBeTruthy();
    const appProtocols = (await (await page.request.get("/api/protocols?limit=500")).json()) as Json[];
    const statusById = new Map(appProtocols.map((item) => [String(item.id), String(item.status)]));
    const listedIds = [...listed.text.matchAll(/"id":\s*"([0-9a-f-]{36})"/g)].map((match) => match[1]);
    for (const id of listedIds) expect(statusById.get(id), `Protokoll ${id} über Claude sichtbar`).toBe("abgeschlossen");
    for (const [id, status] of statusById) {
      if (status !== "abgeschlossen") expect(listedIds, `Entwurf ${id} darf nie erscheinen`).not.toContain(id);
    }
    if (listedIds.length > 0) {
      const sessionInfo = (await (await page.request.get("/api/auth/session")).json()) as Json;
      const ownName = String(sessionInfo.user?.display_name ?? "");
      const protocol = await callTool(accessToken, "protocol_get", { protocol_id: listedIds[0] });
      expect(protocol.ok, protocol.text).toBeTruthy();
      expect(protocol.text).toMatch(/"namen_maskiert":\s*true/);
      if (ownName.length >= 3) expect(protocol.text).not.toContain(ownName);
    }
    // Pendenzen freigegeben, Termine nicht (nur in der Obergrenze, nicht in der Verbindung)
    const todoList = await callTool(accessToken, "todos_list");
    expect(todoList.ok, todoList.text).toBeTruthy();
    expect(todoList.text).not.toMatch(/"(fine|busse|tarif|betrag)[a-z_]*":/i);
    expect((await callTool(accessToken, "events_list")).ok).toBeFalsy();
    // Zugangslinks des Vereins zeigen die aktive Verbindung
    await page.goto("/tenant-settings/links");
    await expect(page.getByText(/Claude-Verbindung/).first()).toBeVisible();
    // Fotos sind in der Verbindung nicht freigegeben
    expect((await callTool(accessToken, "photos_search")).ok).toBeFalsy();

    // Filter ändern: Fotos dazu (Erweitern mit Step-up), danach abrufbar
    const mine = (await (await page.request.get("/api/claude-access/me/connections")).json()) as Json[];
    const connection = mine.find((item) => item.name === CONNECTION_NAME)!;
    expect(connection.effective_status).toBe("active");
    // Erweitern: Bestätigung genau dieser Änderung (1.13)
    const widened = await confirmedRequest(page.request, ADMIN_EMAIL, "PATCH", `/api/claude-access/me/connections/${connection.id}`, {
      data: { config: { ...connection.config, photos: { album_ids: [], file_ids: [], all_photos: true, sources: [], tags_any: [], date_from: null, date_to: null, allow_originals: false } } },
      headers: { Origin: origin },
    });
    expect(widened.ok(), await widened.text()).toBeTruthy();
    const photos = await callTool(accessToken, "photos_search");
    expect(photos.ok, photos.text).toBeTruthy();

    // 1.11: Fotos nach Termin - ein Foto ohne sprechenden Namen am Termin «Schneetag …» finden
    const snowTitle = `Schneetag ${Date.now().toString(36)}`;
    const snowEvent = await tenant.post("/api/events", { data: { event_date: "2026-01-17", title: snowTitle } });
    expect(snowEvent.ok(), await snowEvent.text()).toBeTruthy();
    const snowEventId = ((await snowEvent.json()) as Json).id as string;
    const snowPhoto = await uploadPng(tenant, `IMG_${Date.now()}.png`, snowEventId);
    for (const args of [{ query: snowTitle }, { event: snowTitle }, { event_id: snowEventId }]) {
      const found = await callTool(accessToken, "photos_search", args);
      expect(found.ok, found.text).toBeTruthy();
      expect(found.text, JSON.stringify(args)).toContain(snowPhoto);
      expect(found.text).toContain(`"titel": "${snowTitle}"`);
    }

    // 1.11: Originaldatei per Download-Link (Schein-Client lädt die Datei wie Claudes Code-Umgebung)
    const stem = `claude-original-${Date.now()}`;
    const uploaded = await uploadPng(tenant, `${stem}.png`);
    await putTenantSettings(tenant, { allow_photo_originals: true });
    const withOriginals = await confirmedRequest(page.request, ADMIN_EMAIL, "PATCH", `/api/claude-access/me/connections/${connection.id}`, {
      data: { config: { ...connection.config, photos: { album_ids: [], file_ids: [], all_photos: true, sources: [], tags_any: [], date_from: null, date_to: null, allow_originals: true } } },
      headers: { Origin: origin },
    });
    expect(withOriginals.ok(), await withOriginals.text()).toBeTruthy();
    const original = await callTool(accessToken, "photo_get_original_file", { photo_id: uploaded });
    expect(original.ok, original.text).toBeTruthy();
    const downloadUrl = /"download_url":\s*"([^"]+)"/.exec(original.text)?.[1] ?? "";
    expect(downloadUrl.startsWith(`${CONNECTOR_PUBLIC}/download/hcxd_`), original.text).toBeTruthy();
    expect(original.text).toMatch(/"format":\s*"image\/png"/);
    const fetcher = await request.newContext();
    try {
      const direct = downloadUrl.replace(CONNECTOR_PUBLIC, CONNECTOR_DIRECT);
      const file = await fetcher.get(direct, { headers: { host: new URL(CONNECTOR_PUBLIC).host } });
      expect(file.status(), await file.text()).toBe(200);
      expect(file.headers()["content-type"]).toBe("image/png");
      expect(file.headers()["content-disposition"]).toMatch(/^attachment;/);
      expect(file.headers()["cache-control"]).toContain("no-store");
      expect(file.headers()["x-content-type-options"]).toBe("nosniff");
      const body = await file.body();
      expect(body.subarray(0, 8).toString("hex")).toBe("89504e470d0a1a0a");
      // Einmalig: der zweite Abruf ist dieselbe 404 wie ein unbekannter Link
      const again = await fetcher.get(direct, { headers: { host: new URL(CONNECTOR_PUBLIC).host } });
      const unknown = await fetcher.get(`${CONNECTOR_DIRECT}/download/hcxd_${"A".repeat(43)}`, { headers: { host: new URL(CONNECTOR_PUBLIC).host } });
      expect(again.status()).toBe(404);
      expect(await again.text()).toBe(await unknown.text());
    } finally {
      await fetcher.dispose();
    }

    // Recht entziehen: der Verein nimmt Protokolle aus der Obergrenze → sofort abgelehnt
    await putTenantSettings(tenant, { areas: { protocols: false, photos: true } });
    expect((await callTool(accessToken, "protocols_list")).ok).toBeFalsy();
    expect((await callTool(accessToken, "photos_search")).ok).toBeTruthy();
    await putTenantSettings(tenant, { areas: { protocols: true, photos: true } });

    // Plattform-Admin sperrt global (Notschalter) → nichts mehr abrufbar, danach wieder
    await platformSwitch(platform, passkey, false);
    expect((await callTool(accessToken, "protocols_list")).ok).toBeFalsy();
    await platformSwitch(platform, passkey, true);
    expect((await callTool(accessToken, "protocols_list")).ok).toBeTruthy();

    // Zugriffsprotokoll des Vereins ohne Objekt-IDs
    const adminList = (await (await tenant.get("/api/claude-access/tenant/connections")).json()) as Json;
    const adminRow = (adminList.items as Json[]).find((item) => item.id === connection.id)!;
    const log = (await (await tenant.get(`/api/claude-access/tenant/connections/${adminRow.id}/log`)).json()) as Json;
    expect((log.items as Json[]).length).toBeGreaterThan(0);
    expect(JSON.stringify(log)).not.toContain("object_ids");

    // Vereinsansicht per Tastatur (Design 1.10): Speicherleiste erscheint und verwirft, Reiter mit
    // Pfeiltasten, Details-Schublade «Was Claude sieht», von dort ins Zugriffsprotokoll
    await page.goto("/tenant-settings/claude");
    await expect(page.getByRole("switch", { name: "Claude-Zugriff erlauben" })).toBeChecked();
    for (const area of ["Protokolle", "Fotos", "Pendenzen", "Termine", "Dateien", "Abgaben"]) {
      await expect(page.getByRole("switch", { name: area, exact: true })).toBeVisible();
    }
    const masking = page.getByRole("switch", { name: "Personennamen immer ausblenden" });
    const maskingBefore = await masking.isChecked();
    await masking.focus();
    await page.keyboard.press("Space");
    const saveBar = page.getByRole("region", { name: "Ungespeicherte Änderungen" });
    await expect(saveBar).toBeVisible();
    await saveBar.getByRole("button", { name: "Verwerfen" }).press("Enter");
    await expect(saveBar).toHaveCount(0);
    expect(await masking.isChecked()).toBe(maskingBefore);
    const settingsTab = page.getByRole("tab", { name: "Einstellungen" });
    await settingsTab.focus();
    await page.keyboard.press("ArrowRight");
    await expect(page.getByRole("tab", { name: /Mitglieder/ })).toHaveAttribute("aria-selected", "true");
    await page.keyboard.press("ArrowRight");
    await expect(page.getByRole("tab", { name: /Verbindungen/ })).toHaveAttribute("aria-selected", "true");
    await page.getByRole("button", { name: CONNECTION_NAME, exact: true }).press("Enter");
    const drawer = page.getByRole("dialog", { name: CONNECTION_NAME });
    await expect(drawer.getByRole("heading", { name: "Was Claude sieht" })).toBeVisible();
    await expect(drawer.getByText("Nur abgeschlossene Protokolle, nie Entwürfe")).toBeVisible();
    await drawer.getByRole("button", { name: "Zugriffe ansehen" }).press("Enter");
    const logDrawer = page.getByRole("dialog", { name: `Zugriffe: ${CONNECTION_NAME}` });
    await expect(logDrawer.getByRole("cell", { name: "Protokolle auflisten" }).first()).toBeVisible();
    await expect(logDrawer.getByRole("cell", { name: "Originaldatei heruntergeladen" }).first()).toBeVisible();
    await expect(logDrawer.getByRole("cell", { name: "Download-Link Originaldatei" }).first()).toBeVisible();
    await page.keyboard.press("Escape");
    await expect(logDrawer).toHaveCount(0);

    // Widerruf durch die Person in der Oberfläche → Token wirkungslos
    await page.goto(CONNECTIONS_PATH);
    // Aktionsmenü der Verbindung per Tastatur: öffnen, «Widerrufen», Rückfrage bestätigen
    const menu = page.getByRole("button", { name: `Aktionen für ${CONNECTION_NAME}` });
    await menu.focus();
    await page.keyboard.press("Enter");
    await page.getByRole("menuitem", { name: "Widerrufen" }).click();
    await page.getByRole("alertdialog").getByRole("button", { name: "Widerrufen" }).click();
    await expect(menu).toHaveCount(0);
    const after = await callTool(accessToken, "protocols_list");
    expect(after.ok).toBeFalsy();
  });

  // Bugfix 1.12: Erweitern (Cloud-Importe freigeben) bei abgelaufener Bestätigung. Das Backend antwortet
  // dann 403 action_confirmation_required (1.13: Bestätigung im Vorgang); für die ersten beiden PATCH nachgestellt
  // (dieselbe Antwort wie action_confirm ohne Header, Backend-Test test_legacy_config_is_returned_with_…),
  // Bestätigung und Speichern laufen echt. Nur Tastatur. Abbrechen → bleibende Meldung im Editor,
  // «Bestätigen und speichern» → Dialog → TOTP → gespeichert, Karte und Editor zeigen den Server-Stand.
  test("Erweitern mit abgelaufener Bestätigung: Dialog oder bleibende Meldung, nie still", async ({ browser }) => {
    test.setTimeout(300_000);
    const shots = "test-results/claude-stepup-shots";
    await putTenantSettings(tenant, {
      enabled: true, areas: { protocols: true, photos: true, todos: true, events: true, files: true, submissions: false },
      user_mode: "only_listed", allow_photo_originals: false,
    });
    const users = (await (await tenant.post("/api/claude-access/tenant/users/search", { data: { q: ADMIN_EMAIL } })).json()) as Json;
    const admin = (users.items as Json[]).find((item) => item.email === ADMIN_EMAIL)!;
    const allow = await withTenantStepUp(tenant, ADMIN_EMAIL, () => tenant.put(`/api/claude-access/tenant/users/${admin.id}`, { data: { state: "allowed" } }));
    expect(allow.ok(), await allow.text()).toBeTruthy();
    const secret = (JSON.parse(await fs.readFile(tenantTotpFile, "utf-8")) as Record<string, string>)[ADMIN_EMAIL];

    const combos = [["light", 1440], ["dark", 1440], ["light", 390], ["dark", 390]] as const;
    for (const [scheme, width] of combos) {
      const tag = `${scheme}-${width}`;
      const full = tag === "light-1440";
      const context = await browser.newContext({ baseURL, storageState: authFiles.admin, colorScheme: scheme, viewport: { width, height: width > 600 ? 960 : 844 } });
      const page = await context.newPage();
      for (const item of ((await (await page.request.get("/api/claude-access/me/connections")).json()) as Json[])) {
        if (item.status === "pending" || item.status === "active") await page.request.post(`/api/claude-access/me/connections/${item.id}/revoke`, { headers: { Origin: origin } });
      }
      await confirmTenantStepUp(page.request, ADMIN_EMAIL);
      const name = `Dateien ${tag}`;
      const created = await confirmedRequest(page.request, ADMIN_EMAIL, "POST", "/api/claude-access/me/connections", {
        headers: { Origin: origin },
        data: { name, expires_in_days: 30, acknowledged: true, config: { schema_version: 1,
          files: { sources: [], tags_any: [], file_ids: [], all_files: true, date_from: null, date_to: null, mask_names: true, exclude_cloud_imports: true } } },
      });
      expect(created.ok(), await created.text()).toBeTruthy();
      const id = ((await created.json()) as Json).id as string;
      // Abgelaufene Bestätigung nachstellen: die ersten zwei PATCH antworten wie die Bestätigung im Vorgang ohne Header
      let patches = 0;
      await page.route(`**/api/claude-access/me/connections/${id}`, async (route) => {
        if (route.request().method() === "PATCH" && (patches += 1) <= 2) {
          await route.fulfill({ status: 403, contentType: "application/json",
            json: { detail: { code: "action_confirmation_required", message: "Bitte bestätige diese Aktion", action: "claude_access.connection_widen" } } });
          return;
        }
        await route.continue();
      });

      await page.goto(width > 600 ? CONNECTIONS_PATH : `${CONNECTIONS_PATH}?view=claude`);
      await page.evaluate((value) => document.documentElement.setAttribute("data-theme", value), scheme);
      const menu = page.getByRole("button", { name: `Aktionen für ${name}` });
      await menu.focus();
      await page.keyboard.press("Enter");
      await page.getByRole("menuitem", { name: /^Ändern/ }).press("Enter");
      const editor = page.getByRole("dialog", { name: "Verbindung ändern" });
      await expect(editor).toBeVisible();
      await editor.getByRole("button", { name: "Weiter" }).press("Enter");
      await editor.getByRole("button", { name: "Weiter" }).press("Enter");
      const cloud = editor.getByRole("switch", { name: /Cloud-Importe/ });
      await expect(cloud).not.toBeChecked();
      await cloud.focus();
      await page.keyboard.press("Space");
      await expect(cloud).toBeChecked();
      await editor.getByRole("button", { name: "Weiter" }).press("Enter");
      await editor.getByRole("checkbox", { name: /gebe diese Daten/ }).press("Space");
      await editor.getByRole("button", { name: "Änderungen speichern" }).press("Enter");

      // Faktor-Dialog liegt über dem Editor; Escape bricht ab
      const stepUp = page.getByRole("dialog", { name: "Identität bestätigen" });
      await expect(stepUp).toBeVisible();
      await expect(stepUp.getByRole("textbox", { name: /Code aus der Authenticator-App/ })).toBeFocused();
      await page.keyboard.press("Escape");
      await expect(stepUp).toHaveCount(0);
      // Nicht gespeichert: bleibende Meldung im Editor, Fokus auf «Bestätigen und speichern»
      await expect(editor).toBeVisible();
      await expect(editor.getByRole("alert")).toHaveText(/Nicht gespeichert – bitte mit Passkey oder Code bestätigen/);
      const retry = editor.getByRole("button", { name: "Bestätigen und speichern" });
      await expect(retry).toBeFocused();
      await page.screenshot({ path: `${shots}/nicht-gespeichert-${tag}.png`, animations: "disabled" });
      const server = async () => ((await (await page.request.get("/api/claude-access/me/connections")).json()) as Json[]).find((item) => item.id === id)!;
      expect((await server()).config.files.exclude_cloud_imports).toBe(true);

      if (full) {
        // Erneut: Dialog, TOTP per Tastatur, dann echt gespeichert. Genau ein Versuch mit einem Code
        // aus einem unverbrauchten Fenster: confirmTenantStepUp oben hat das aktuelle verbraucht, ein
        // Code daraus würde abgelehnt und als Fehlversuch gezählt (Anti-Replay, Grenze mfa_locked).
        // Ein «Nochmal mit dem nächsten Fenster» gibt es deshalb nicht.
        const { code, counter } = await freshTotpCode(secret);
        await page.keyboard.press("Enter");
        await expect(stepUp).toBeVisible();
        const codeField = stepUp.getByRole("textbox", { name: /Code aus der Authenticator-App/ });
        await expect(codeField).toBeFocused();
        await expect(codeField).toHaveValue("");
        await page.keyboard.type(code);
        await expect(codeField).toHaveValue(code);
        const confirmed = page.waitForResponse((response) => response.url().endsWith("/api/auth/step-up") && response.request().method() === "POST");
        await page.keyboard.press("Enter");
        const confirmResponse = await confirmed;
        await markTotpCounterUsed(secret, counter);
        expect(confirmResponse.ok(), await confirmResponse.text()).toBeTruthy();
        await expect(stepUp).toHaveCount(0);
        await expect(editor).toHaveCount(0);
        expect(patches).toBe(3);
        expect((await server()).config.files.exclude_cloud_imports).toBe(false);
        // Karte zeigt den Server-Stand, der Editor ebenso
        const card = page.locator("li.claude-connection", { hasText: name });
        await card.getByText("Filter anzeigen").click();
        await expect(card.getByText(/Cloud-Importe: Microsoft, Dropbox, WebDAV freigegeben/)).toBeVisible();
        await menu.focus();
        await page.keyboard.press("Enter");
        await page.getByRole("menuitem", { name: /^Ändern/ }).press("Enter");
        await editor.getByRole("button", { name: "Weiter" }).press("Enter");
        await editor.getByRole("button", { name: "Weiter" }).press("Enter");
        await expect(editor.getByRole("switch", { name: /Cloud-Importe/ })).toBeChecked();
        await page.keyboard.press("Escape");
      }
      await page.request.post(`/api/claude-access/me/connections/${id}/revoke`, { headers: { Origin: origin } });
      await context.close();
    }
  });

  // Design 1.11 «Claude verbinden»: alle Schritte, «Verbunden», Bearbeiten und die Zustimmungsseite
  // (eine, mehrere, keine vorbereitete Verbindung, abgelaufen) in Light/Dark × 1440/390.
  // Bilder unter test-results/claude-connect-shots (Playwright-Ausgabeordner).
  test("Design: Schritte und Zustimmung, Light/Dark × 1440/390", async ({ browser }) => {
    test.setTimeout(900_000);
    const shots = "test-results/claude-connect-shots";
    await putTenantSettings(tenant, {
      enabled: true, areas: { protocols: true, photos: true, todos: true, events: true, files: true, submissions: false },
      user_mode: "only_listed", allow_photo_originals: false,
    });
    const users = (await (await tenant.post("/api/claude-access/tenant/users/search", { data: { q: ADMIN_EMAIL } })).json()) as Json;
    const admin = (users.items as Json[]).find((item) => item.email === ADMIN_EMAIL)!;
    const allow = await withTenantStepUp(tenant, ADMIN_EMAIL, () => tenant.put(`/api/claude-access/tenant/users/${admin.id}`, { data: { state: "allowed" } }));
    expect(allow.ok(), await allow.text()).toBeTruthy();

    for (const scheme of ["light", "dark"] as const) {
      for (const width of [1440, 390]) {
        const tag = `${scheme}-${width}`;
        const context = await browser.newContext({ baseURL, storageState: authFiles.admin, colorScheme: scheme, viewport: { width, height: width > 600 ? 960 : 844 } });
        const page = await context.newPage();
        const theme = () => page.evaluate((value) => document.documentElement.setAttribute("data-theme", value), scheme);
        const shot = async (target: typeof page, name: string) => {
          await target.evaluate((value) => document.documentElement.setAttribute("data-theme", value), scheme);
          await target.waitForTimeout(250);
          await target.screenshot({ path: `${shots}/${name}-${tag}.png` });
        };
        const { callbacks } = await routeConnectorAndClient(context);
        // Reste früherer Durchgänge widerrufen (höchstens drei offene Verbindungen)
        for (const item of ((await (await page.request.get("/api/claude-access/me/connections")).json()) as Json[])) {
          if (item.status === "pending" || item.status === "active") await page.request.post(`/api/claude-access/me/connections/${item.id}/revoke`, { headers: { Origin: origin } });
        }
        await confirmTenantStepUp(page.request, ADMIN_EMAIL);
        await page.goto(CONNECTIONS_PATH);
        await theme();
        await startByKeyboard(page, "claude", "Claude verbinden");
        const dialog = page.getByRole("dialog", { name: "Claude verbinden" });
        await expect(dialog.getByRole("heading", { name: "Wofür ist die Verbindung?" })).toBeVisible();
        await dialog.getByRole("textbox", { name: /Name der Verbindung/ }).fill(`Design ${tag}`);
        await shot(page, "1-zweck");
        await dialog.getByRole("button", { name: "Weiter" }).click();
        await dialog.getByRole("checkbox", { name: /Fotos/ }).check();
        await expect(dialog.locator(".claude-preview-number, .claude-wizard-mprev strong").first()).toHaveText(/\d/);
        await shot(page, "2-bereiche");
        await dialog.getByRole("button", { name: "Weiter" }).click();
        await expect(dialog.getByRole("region", { name: "Fotos" })).toBeVisible();
        await shot(page, "3-eingrenzen-nichts");
        for (const name of ["Alle Vorlagen freigeben", "Alle eigenen Fotos freigeben", "Alle Pendenzen freigeben"]) {
          // Schalter liegt unter der Schiene (Optik): per Tastatur umschalten wie im Haupttest
          const release = dialog.getByRole("switch", { name });
          await release.focus();
          await page.keyboard.press("Space");
          await expect(release).toBeChecked();
        }
        await shot(page, "3-eingrenzen");
        await dialog.getByRole("button", { name: "Weiter" }).click();
        await dialog.getByRole("checkbox", { name: /gebe diese Daten/ }).check();
        await shot(page, "4-pruefen");
        await dialog.getByRole("button", { name: "Verbindung anlegen" }).click();
        await confirmStepUpDialog(page, ADMIN_EMAIL);
        await expect(dialog.getByText("Warte auf Claude.")).toBeVisible();
        await shot(page, "5-in-claude-verbinden");

        // Zweite vorbereitete Verbindung (API) → Zustimmungsseite mit Auswahl
        const second = await confirmedRequest(page.request, ADMIN_EMAIL, "POST", "/api/claude-access/me/connections", {
          headers: { Origin: origin },
          data: { name: `Lager ${tag}`, expires_in_days: 90, acknowledged: true, config: { schema_version: 1, events: { date_from: null, date_to: null, tags_any: [], all_events: true, mask_names: true }, todos: { only_mine: true, only_open: true, tags_any: [], mask_names: true } } },
        });
        expect(second.ok(), await second.text()).toBeTruthy();
        const { verifier, challenge } = pkce();
        const authorize = new URL(`${CONNECTOR_PUBLIC}/oauth/authorize`);
        for (const [key, value] of Object.entries({
          response_type: "code", client_id: CLIENT_ID, redirect_uri: REDIRECT_URI, code_challenge: challenge, code_challenge_method: "S256",
          state: crypto.randomBytes(8).toString("hex"), resource: RESOURCE, scope: "hocx.read",
        })) authorize.searchParams.set(key, value);
        const claudeTab = await context.newPage();
        await claudeTab.goto(authorize.toString());
        await expect(claudeTab.getByRole("group", { name: "Welche Verbindung?" })).toBeVisible();
        await shot(claudeTab, "6-bestaetigung-mehrere");
        await claudeTab.getByRole("radio", { name: new RegExp(`Design ${tag}`) }).check();
        await shot(claudeTab, "6-bestaetigung-eine");
        const before = callbacks.length;
        await claudeTab.getByRole("button", { name: "Verbinden" }).click();
        await confirmStepUpDialog(claudeTab, ADMIN_EMAIL);
        await expect.poll(() => callbacks.length, { timeout: 20_000 }).toBeGreaterThan(before);
        await exchangeCode(callbacks[callbacks.length - 1].searchParams.get("code")!, verifier);
        await expect(dialog.getByRole("heading", { name: "Verbunden" })).toBeVisible({ timeout: 20_000 });
        await shot(page, "5-verbunden");
        await dialog.getByRole("button", { name: "Fertig" }).click();
        // «Weit offen – jetzt eingrenzen» in der Liste
        await expect(page.getByText(/Weit offen: .* geben alles frei/).first()).toBeVisible();
        await shot(page, "8-liste-weit-offen");

        // Bearbeiten
        await page.getByRole("button", { name: `Aktionen für Design ${tag}` }).click();
        await page.getByRole("menuitem", { name: "Ändern" }).click();
        const edit = page.getByRole("dialog", { name: "Verbindung ändern" });
        await expect(edit.getByRole("radio", { name: "Unverändert" })).toBeChecked();
        await shot(page, "7-bearbeiten");
        await page.keyboard.press("Escape");

        // Keine vorbereitete Verbindung, dann abgelaufene Anfrage
        for (const item of ((await (await page.request.get("/api/claude-access/me/connections")).json()) as Json[])) {
          if (item.status === "pending" || item.status === "active") await page.request.post(`/api/claude-access/me/connections/${item.id}/revoke`, { headers: { Origin: origin } });
        }
        await claudeTab.goto(authorize.toString().replace(/state=[^&]+/, `state=${crypto.randomBytes(8).toString("hex")}`));
        await expect(claudeTab.getByText("Noch keine Verbindung vorbereitet")).toBeVisible();
        await shot(claudeTab, "6-bestaetigung-keine");
        // Nur das Fragment zu ändern lädt die Seite nicht neu: zuerst weg navigieren
        await claudeTab.goto("about:blank");
        await claudeTab.goto(`${baseURL}/claude-connect#request=e2e_unknown_request`);
        await expect(claudeTab.getByText("Anfrage abgelaufen")).toBeVisible();
        await shot(claudeTab, "6-bestaetigung-abgelaufen");
        await context.close();
      }
    }
  });
});
