import { expect, test, type APIRequestContext, type Locator, type Page } from "@playwright/test";

import { authFiles } from "./auth";
import { openProtocol } from "./protocol-page";

// 1.6: Wechsel zwischen Desktop- und Mobilansicht (gedrehtes Tablet, schmal gezogenes Fenster,
// Breakpoint 900 px) darf die Seite nicht neu mounten. Vorher tauschte die AppShell den ganzen Baum
// (Sidebar-Rahmen <-> Mobile-Shell) und ResponsiveView die Seitenvariante: halb ausgefüllte
// Eingaben, offene Dialoge und der Schritt im Datei-Import gingen verloren.
test.use({ storageState: authFiles.admin });

const DESKTOP = { width: 1440, height: 900 };
const MOBILE = { width: 390, height: 844 };

/** Breite ändern und warten, bis die Shell umgeschaltet hat (Rahmen bzw. Tableiste). */
async function resizeTo(page: Page, size: { width: number; height: number }) {
  await page.setViewportSize(size);
  if (size.width > 900) {
    await expect(page.locator(".app-frame")).toBeVisible();
    await expect(page.locator(".mobile-shell")).toHaveCount(0);
  } else {
    await expect(page.locator(".mobile-tabbar")).toBeVisible();
    await expect(page.locator(".app-frame")).toHaveCount(0);
  }
}

/** Merkt sich den DOM-Knoten - ist er nach dem Wechsel nicht mehr im Dokument, wurde neu gemountet. */
async function markNode(locator: Locator) {
  await locator.evaluate((node) => {
    (window as unknown as { __shellMarker?: Element }).__shellMarker = node;
  });
}

async function post(request: APIRequestContext, path: string, data: unknown) {
  const response = await request.post(path, { data });
  expect(response.ok(), `POST ${path}: ${await response.text()}`).toBeTruthy();
  return response.json();
}

/** Protokoll mit einem Punkt und einem Textblock (wie protocol-editor-1a.spec.ts). */
async function textProtocol(request: APIRequestContext) {
  const suffix = `${Date.now()}-${Math.round(Math.random() * 1e6)}`;
  const template = await post(request, "/api/templates", { name: `E2E Shell ${suffix}`, protocol_number_pattern: "S-{n}", title_pattern: "Shell {dd.mm.yyyy}", auto_create_next_protocol: false });
  const definition = await post(request, "/api/element-definitions", {
    title: "Begrüssung",
    blocks: [{ id: 1, title: "Text", block_title: "Text", element_type_id: 1, render_type_id: 2, sort_index: 10, configuration_json: {} }],
  });
  await post(request, `/api/templates/${template.id}/elements`, { element_definition_id: definition.id, sort_index: 10 });
  return post(request, "/api/protocols/from-template", { template_id: template.id, protocol_date: new Date().toISOString().slice(0, 10), title: `E2E Shell ${suffix}` });
}

async function protocolText(request: APIRequestContext, protocolId: string): Promise<string> {
  const elements = (await (await request.get(`/api/protocols/${protocolId}/elements`)).json()) as { blocks: { text_content: string | null }[] }[];
  return elements.flatMap((element) => element.blocks).map((block) => block.text_content ?? "").join("|");
}

async function markedNodeStillMounted(page: Page): Promise<boolean> {
  return page.evaluate(() => Boolean((window as unknown as { __shellMarker?: Element }).__shellMarker?.isConnected));
}

test.describe("Wechsel Desktop/Mobil behält den Seitenzustand", () => {
  test.setTimeout(120_000);

  test("Personenseite: Eingabe und Fokus bleiben bei 1440 -> 390 -> 1440 erhalten", async ({ page, request }) => {
    const name = `Shell-Wechsel ${Date.now()}`;
    const response = await request.post("/api/participants", { data: { display_name: name } });
    expect(response.ok(), await response.text()).toBeTruthy();
    const participant = await response.json();
    try {
      await page.setViewportSize(DESKTOP);
      await page.goto(`/participants/${participant.id}`);
      await page.locator("#person-master").getByRole("button", { name: "Bearbeiten", exact: true }).click();
      const field = page.getByLabel("Anzeigename");
      await expect(field).toHaveValue(name, { timeout: 30_000 });
      await markNode(field);
      await field.fill(`${name} geändert`);

      await resizeTo(page, MOBILE);
      await expect(page.getByLabel("Anzeigename")).toHaveValue(`${name} geändert`);
      await expect(page.getByLabel("Anzeigename")).toBeFocused();
      expect(await markedNodeStillMounted(page)).toBe(true);

      await resizeTo(page, DESKTOP);
      await expect(page.getByLabel("Anzeigename")).toHaveValue(`${name} geändert`);
      await expect(page.getByLabel("Anzeigename")).toBeFocused();
      expect(await markedNodeStillMounted(page)).toBe(true);
      // Tastatur geht weiter ins selbe Feld
      await page.keyboard.type("!");
      await expect(page.getByLabel("Anzeigename")).toHaveValue(`${name} geändert!`);
    } finally {
      await request.delete(`/api/participants/${participant.id}`);
    }
  });

  // Seit 1.7 stehen die Grundeinstellungen (Dateitypen, GPS …) im Schritt «Regeln & Vorschau», also
  // erst nach dem Anlegen eines Auftrags. Aufträge legt nur das Projekt «tenant-import» an (ein Import
  // je Mandant): dass die Grundeinstellungen den Wechsel überstehen, prüft deshalb file-import.spec.ts.
  test("Datei-Import: gewählte Quelle bleibt erhalten", async ({ page }) => {
    await page.setViewportSize(DESKTOP);
    // Der Assistent lädt die Aufträge beim Öffnen neu. Parallel legt das Projekt «tenant-import» im
    // selben Mandanten Importe an: taucht einer mitten im Test auf, wechselt der Assistent zu Recht
    // zu diesem Import und die Quellenwahl verschwindet. Geprüft wird hier nur der Zustand im
    // Browser, deshalb sieht diese Seite keine Aufträge.
    await page.route("**/api/cloud-import/jobs", (route) => (route.request().method() === "GET" ? route.fulfill({ json: [] }) : route.continue()));
    const reloaded = page.waitForResponse((response) => new URL(response.url()).pathname === "/api/cloud-import/jobs" && response.request().method() === "GET");
    await page.goto("/files/import");
    await expect(page.getByRole("heading", { name: "Dateien importieren" })).toBeVisible({ timeout: 30_000 });
    await reloaded;
    const folder = page.getByRole("radio", { name: /Ordner hochladen/ });
    await expect(folder).toBeVisible();
    await markNode(page.getByRole("heading", { name: "Dateien importieren" }));
    const aside = page.getByRole("complementary", { name: "Dein Import" });
    // nicht die vorgewählte Quelle: sonst sähe ein neu gemounteter Assistent gleich aus
    await folder.click();
    await expect(folder).toHaveAttribute("aria-checked", "true");
    await expect(aside.getByText("von diesem Gerät")).toBeVisible();

    for (const size of [MOBILE, DESKTOP]) {
      await resizeTo(page, size);
      expect(await markedNodeStillMounted(page)).toBe(true);
      await expect(folder).toHaveAttribute("aria-checked", "true");
      // Knopf und Seitenleiste folgen der Auswahl (unter 900 px steht die Seitenleiste unter dem Schritt)
      await expect(page.getByRole("button", { name: "Ordner wählen", exact: true })).toBeVisible();
      await expect(aside.getByText("von diesem Gerät")).toBeVisible();
    }
  });

  test("Pendenz-Dialog: offener Dialog und Eingabe bleiben erhalten, danach folgt die Mobilansicht", async ({ page }) => {
    const task = `Shell-Wechsel Pendenz ${Date.now()}`;
    await page.setViewportSize(DESKTOP);
    await page.goto("/todos");
    await page.getByRole("button", { name: "+ Pendenz" }).first().click();
    const dialog = page.getByRole("dialog");
    await expect(dialog.getByText("Neue Pendenz")).toBeVisible({ timeout: 30_000 });
    await dialog.getByRole("textbox", { name: "Aufgabe" }).fill(task);

    await resizeTo(page, MOBILE);
    await expect(dialog.getByRole("textbox", { name: "Aufgabe" })).toHaveValue(task);
    await resizeTo(page, DESKTOP);
    await expect(dialog.getByRole("textbox", { name: "Aufgabe" })).toHaveValue(task);

    // Aufgeschobener Wechsel: bei 390 px mit offenem Dialog bleibt die Desktop-Variante stehen,
    // nach dem Schliessen kommt die Mobil-Variante der Seite.
    await resizeTo(page, MOBILE);
    await expect(dialog.getByRole("textbox", { name: "Aufgabe" })).toHaveValue(task);
    await dialog.getByRole("button", { name: "Abbrechen" }).click();
    const discard = page.getByRole("alertdialog");
    if (await discard.isVisible().catch(() => false)) {
      await discard.getByRole("button").last().click();
    }
    await expect(page.getByRole("dialog")).toHaveCount(0);
    await expect(page.locator(".mobile-shell-content .mobile-page")).toBeVisible();
  });

  test("Termin-Dialog: Titel bleibt beim Wechsel erhalten", async ({ page }) => {
    const title = `Shell-Wechsel Termin ${Date.now()}`;
    await page.setViewportSize(DESKTOP);
    await page.goto("/events");
    await page.getByRole("button", { name: /Termin$/ }).first().click();
    const dialog = page.getByRole("dialog").filter({ has: page.getByRole("tab", { name: "Übersicht" }) });
    await expect(dialog).toBeVisible({ timeout: 30_000 });
    await dialog.getByLabel("Titel", { exact: true }).fill(title);

    await resizeTo(page, MOBILE);
    await expect(dialog.getByLabel("Titel", { exact: true })).toHaveValue(title);
    await resizeTo(page, DESKTOP);
    await expect(dialog.getByLabel("Titel", { exact: true })).toHaveValue(title);
  });

  test("Protokoll-Editor: Text gleich nach dem Verlassen des Blocks gespeichert, auch wenn der Editor wechselt", async ({ page, request }) => {
    const text = `Shell-Wechsel Protokoll ${Date.now()}`;
    const protocol = await textProtocol(request);
    await page.setViewportSize(DESKTOP);
    await openProtocol(page, protocol.id);
    const block = page.locator('.editor-block-card[data-block-type="text"]').first();
    await block.getByRole("button", { name: /bearbeiten$/ }).click();
    await expect(block.locator(".rich-text-editor-content")).toBeFocused();
    await page.keyboard.type(text);

    // Feld verlassen und sofort auf 390 px: der Desktop-Editor verschwindet noch innerhalb der
    // Entprellzeit (700 ms). Die wartende Speicherung geht dann sofort raus, nicht erst über die
    // Outbox (1,5 s) oder gar nicht.
    const saved = page.waitForRequest((req) => req.method() === "PUT" && /\/api\/protocol-element-blocks\/[^/]+\/text$/.test(req.url()), { timeout: 1_200 });
    await page.keyboard.press("Escape");
    await page.setViewportSize(MOBILE);
    expect(String((await saved).postDataJSON()?.content ?? "")).toContain(text);
    await expect(page.locator(".mobile-tabbar")).toBeVisible();
    await expect.poll(() => protocolText(request, protocol.id), { timeout: 15_000 }).toContain(text);

    // Neu laden (jetzt Mobil-Editor): der Text ist da
    await page.reload();
    await expect(page.getByText(text)).toBeVisible({ timeout: 30_000 });
  });
});
