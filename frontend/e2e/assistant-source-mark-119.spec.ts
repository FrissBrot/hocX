import { mkdirSync } from "node:fs";
import { test, expect, request as playwrightRequest, type APIRequestContext, type Page } from "@playwright/test";
import { authFiles } from "./auth";

// 1.19 «Quellen markieren»: ein Klick auf eine Protokoll-Quelle unter einer Assistenten-Antwort öffnet
// das Protokoll, springt zum Block, hebt den Ausschnitt hervor (CSS Custom Highlight API), setzt den
// Fokus auf die Stelle; Escape entfernt die Markierung. Die Antwort kommt aus einem abgefangenen
// Stream (kein KI-Anbieter im E2E-Stack); Block-ID und Ausschnitt stammen aus dem echten Protokoll.
// Screenshots (nur Testdaten) Light/Dark bei 1440 und 390 px nach SOURCE_MARK_SHOTS bzw. test-results.

const SHOTS = process.env.SOURCE_MARK_SHOTS ?? "test-results/assistant-source-mark-119";
const suffix = `${Date.now()}-${Math.round(Math.random() * 1e6)}`;
const QUOTE = `Das Sommerlager ${suffix} findet in Hasliberg statt`;

type Block = { id: string; text_content: string | null };
type Element = { id: string; blocks: Block[] };

async function post<T = { id: string }>(request: APIRequestContext, url: string, data: unknown): Promise<T> {
  const response = await request.post(url, { data });
  expect(response.ok(), `${url}: ${await response.text()}`).toBeTruthy();
  return (await response.json()) as T;
}

async function setTheme(page: Page, theme: "light" | "dark") {
  await page.evaluate((value) => document.documentElement.setAttribute("data-theme", value), theme);
  await page.waitForTimeout(300);
}

/** Abgeschlossenes Protokoll mit zwei Textblöcken; liefert Protokoll, Traktandum und Block mit dem Ausschnitt. */
async function closedProtocol(request: APIRequestContext) {
  const template = await post(request, "/api/templates", {
    name: `E2E Quellen ${suffix}`, protocol_number_pattern: "Q-{n}", title_pattern: "Quellen {dd.mm.yyyy}", auto_create_next_protocol: false,
  });
  const definition = await post(request, "/api/element-definitions", {
    title: "Lager",
    blocks: [1, 2].map((id) => ({ id, title: `Notiz ${id}`, element_type_id: 1, render_type_id: 2, sort_index: id * 10, configuration_json: {} })),
  });
  await post(request, `/api/templates/${template.id}/elements`, { element_definition_id: definition.id, sort_index: 10 });
  const protocol = await post(request, "/api/protocols/from-template", {
    template_id: template.id, protocol_date: new Date().toISOString().slice(0, 10), title: `E2E Quellen ${suffix}`,
  });
  const elements = (await (await request.get(`/api/protocols/${protocol.id}/elements`)).json()) as Element[];
  const element = elements.find((item) => item.blocks.length === 2)!;
  const [first, second] = element.blocks;
  for (const [block, content] of [[first, "Begrüssung durch die Leitung."], [second, `Rückblick auf das Jahr. ${QUOTE}. Anmeldung bis Ende März.`]] as const) {
    const response = await request.put(`/api/protocol-element-blocks/${block.id}/text`, { data: { content, expected_content: block.text_content ?? "" } });
    expect(response.ok(), await response.text()).toBeTruthy();
  }
  for (const status of ["vorbereitet", "durchgeführt", "abgeschlossen"]) {
    const response = await request.patch(`/api/protocols/${protocol.id}`, { data: { status } });
    expect(response.ok(), await response.text()).toBeTruthy();
  }
  return { protocolId: protocol.id, templateId: template.id, elementId: element.id, blockId: second.id };
}

async function mockAssistant(page: Page, source: Record<string, unknown>) {
  await page.route("**/api/assistant/status", (route) => route.fulfill({
    json: { available: true, reason: null, max_question_chars: 2000, data_available: true, data_confidential: false, history_days: 0, quota: null },
  }));
  const answer = {
    kind: "data_answer", question_id: null, language: "de", text: "Das Sommerlager findet in Hasliberg statt.", sources: [], target: null,
    access: null, suggestions: [], notice: null, segments: null, data_sources: [source], number_card: null, charged: 1,
    confidential: false, confidential_offer: null, data_reason: null,
  };
  await page.route("**/api/assistant/ask/stream", (route) => route.fulfill({
    status: 200, headers: { "content-type": "text/event-stream" }, body: `event: result\ndata: ${JSON.stringify(answer)}\n\n`,
  }));
}

async function highlighted(page: Page): Promise<string | null> {
  return page.evaluate(() => {
    const registry = (CSS as unknown as { highlights?: Map<string, Set<Range>> }).highlights;
    const entry = registry?.get("hocx-source");
    const range = entry ? Array.from(entry)[0] : undefined;
    return range ? range.toString().replace(/\s+/g, " ") : null;
  });
}

test.describe.configure({ mode: "serial" });

test.describe("Assistent: Quelle öffnet die Fundstelle (1.19)", () => {
  // Der Knopf «Fragen» braucht das Feature «assistant» (Recht assistant.use); Status und Antwort sind abgefangen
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

  test("Protokoll-Quelle: Block fokussiert, Ausschnitt hervorgehoben, Escape entfernt die Markierung", async ({ browser }) => {
    test.setTimeout(150_000);
    const context = await browser.newContext({ storageState: authFiles.admin, viewport: { width: 1440, height: 900 } });
    const page = await context.newPage();
    const ids = await closedProtocol(context.request);
    try {
      await mockAssistant(page, {
        area: "protocols", id: "q1", title: `E2E Quellen ${suffix}`, date: new Date().toISOString().slice(0, 10), path: `/protocols/${ids.protocolId}`,
        anchor: { element: ids.elementId, block: ids.blockId, quote: QUOTE },
      });
      await page.goto("/todos");
      await page.getByRole("button", { name: /Assistent öffnen/ }).click();
      const input = page.getByRole("textbox", { name: "Deine Frage" });
      await input.fill("Wo findet das Sommerlager statt?");
      await input.press("Enter");
      const chip = page.locator(".assistant-data-source").filter({ hasText: `E2E Quellen ${suffix}` });
      await expect(chip).toBeVisible();
      // Der Ausschnitt steht nie in der Adresse
      expect(await chip.getAttribute("href")).toBe(`/protocols/${ids.protocolId}`);
      await chip.click();

      await page.waitForURL(`**/protocols/${ids.protocolId}`);
      const block = page.locator(`[data-block-id="${ids.blockId}"]`);
      await expect(block).toHaveClass(/source-mark-target/, { timeout: 20_000 });
      await expect(block).toBeFocused();
      await expect.poll(() => highlighted(page)).toBe(QUOTE);
      expect(page.url()).not.toContain("Sommerlager");
      await expect(page.getByRole("status").filter({ hasText: "Fundstelle markiert" })).toBeAttached();
      await expect(block).toBeInViewport();

      mkdirSync(SHOTS, { recursive: true });
      for (const theme of ["light", "dark"] as const) {
        await setTheme(page, theme);
        await page.screenshot({ path: `${SHOTS}/protokoll-1440-${theme}.png` });
      }
      await setTheme(page, "light");

      await page.keyboard.press("Escape");
      await expect(block).not.toHaveClass(/source-mark-target/);
      await expect.poll(() => highlighted(page)).toBeNull();

      // Smartphone: dieselbe Stelle (gemerkt wie nach dem Klick auf die Quelle)
      const mobile = await browser.newContext({ storageState: authFiles.admin, viewport: { width: 390, height: 844 }, isMobile: true, hasTouch: true });
      const phone = await mobile.newPage();
      await phone.addInitScript((mark) => window.sessionStorage.setItem("hocx-source-mark", JSON.stringify({ ...mark, at: Date.now() })), {
        path: `/protocols/${ids.protocolId}`, quote: QUOTE, block: ids.blockId, element: ids.elementId,
      });
      await mockAssistant(phone, {});
      await phone.goto(`/protocols/${ids.protocolId}`);
      await expect.poll(() => highlighted(phone), { timeout: 20_000 }).toBe(QUOTE);
      for (const theme of ["light", "dark"] as const) {
        await setTheme(phone, theme);
        await phone.screenshot({ path: `${SHOTS}/protokoll-390-${theme}.png` });
      }
      await mobile.close();
    } finally {
      await context.request.delete(`/api/protocols/${ids.protocolId}`).catch(() => {});
      await context.request.delete(`/api/templates/${ids.templateId}`).catch(() => {});
      await context.close();
    }
  });

  test("Datei-Quelle mit PDF öffnet den Browser-Viewer mit Seite und Suchbegriff", async ({ browser }) => {
    const context = await browser.newContext({ storageState: authFiles.admin, viewport: { width: 1440, height: 900 } });
    const page = await context.newPage();
    const doc = "11111111-2222-3333-4444-555555555555";
    const pdf = `/api/documents/${doc}/versions/${doc}/files/pdf`;
    await mockAssistant(page, {
      area: "files", id: "q1", title: "Packliste.docx", date: null, path: `/files?open=${doc}`, pdf,
      anchor: { page: 2, quote: "Schlafsack und Mätteli mitnehmen" },
    });
    await page.goto("/todos");
    await page.getByRole("button", { name: /Assistent öffnen/ }).click();
    const input = page.getByRole("textbox", { name: "Deine Frage" });
    await input.fill("Was muss ins Gepäck?");
    await input.press("Enter");
    const chip = page.locator(".assistant-data-source").filter({ hasText: "Packliste.docx" });
    await expect(chip).toBeVisible();
    await expect(chip).toHaveAttribute("target", "_blank");
    const href = (await chip.getAttribute("href")) ?? "";
    expect(href.endsWith(`${pdf}#page=2&search=Schlafsack%20und%20M%C3%A4tteli%20mitnehmen&phrase=true&:~:text=Schlafsack%20und%20M%C3%A4tteli%20mitnehmen`)).toBe(true);
    mkdirSync(SHOTS, { recursive: true });
    for (const theme of ["light", "dark"] as const) {
      await setTheme(page, theme);
      await page.screenshot({ path: `${SHOTS}/dock-quellen-1440-${theme}.png` });
    }
    await context.close();
  });
});
