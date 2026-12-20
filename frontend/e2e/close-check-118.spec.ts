import { openProtocol } from "./protocol-page";
import { expect, test, type APIRequestContext } from "@playwright/test";

// Abschluss-Check (hocX 1.18, Entscheide Nr. 22/24): Hinweise im Dialog «Protokoll abschliessen» (nur
// Empfehlungen, das Abschliessen geht immer), Ignorieren mit Rückgängig, Pendenz direkt aus der Karte und der
// Seitenbereich «Protokoll prüfen» im Menü «⋯». Screenshots unter test-results/close-check-118/.

const SHOTS = "test-results/close-check-118";

async function post(request: APIRequestContext, path: string, data: unknown) {
  const response = await request.post(path, { data });
  expect(response.ok(), `POST ${path}: ${await response.text()}`).toBeTruthy();
  return response.json();
}

type Element = { id: string; section_name_snapshot: string; blocks: { id: string; element_type_code: string }[] };

/** Protokoll mit Text- und Pendenzpunkt; eine Schnell-Pendenz ohne Frist und ohne Person löst Hinweise aus. */
async function protocolWithTodo(request: APIRequestContext, label: string) {
  const suffix = `${Date.now()}-${Math.round(Math.random() * 1e6)}`;
  const template = await post(request, "/api/templates", { name: `E2E Check ${label} ${suffix}`, protocol_number_pattern: "C-{n}", title_pattern: `${label} {dd.mm.yyyy}`, auto_create_next_protocol: false });
  const points = [
    { title: "Begrüssung", blocks: [{ title: "Text", type: 1 }] },
    { title: "Pendenzen", blocks: [{ title: "Aufgaben", type: 2 }] },
  ];
  for (const [index, point] of points.entries()) {
    const definition = await post(request, "/api/element-definitions", {
      title: point.title,
      blocks: point.blocks.map((block, blockIndex) => ({ id: blockIndex + 1, title: block.title, block_title: block.title, element_type_id: block.type, render_type_id: 2, sort_index: (blockIndex + 1) * 10, configuration_json: {} })),
    });
    await post(request, `/api/templates/${template.id}/elements`, { element_definition_id: definition.id, sort_index: (index + 1) * 10 });
  }
  const protocol = await post(request, "/api/protocols/from-template", { template_id: template.id, protocol_date: new Date().toISOString().slice(0, 10), title: `E2E Check ${label} ${suffix}` });
  await post(request, `/api/protocols/${protocol.id}/quick-todos`, { task: "Lieferantenofferten einholen" });
  const elements = (await (await request.get(`/api/protocols/${protocol.id}/elements`)).json()) as Element[];
  return { protocol, elements };
}

async function toStatus(request: APIRequestContext, protocolId: string, statuses: string[]) {
  for (const status of statuses) {
    const response = await request.patch(`/api/protocols/${protocolId}`, { data: { status } });
    expect(response.ok(), await response.text()).toBeTruthy();
  }
}

test.describe("Abschluss-Check 1.18", () => {
  test.beforeEach(async ({ page }) => {
    await page.setViewportSize({ width: 1440, height: 900 });
  });

  test("Abschluss mit Hinweisen: ruhige Zeile, nur Empfehlung, Ignorieren mit Rückgängig, trotzdem abschliessen", async ({ request, page }) => {
    const { protocol } = await protocolWithTodo(request, "Hinweise");
    await toStatus(request, protocol.id, ["vorbereitet", "durchgeführt"]);
    await openProtocol(page, protocol.id);
    await page.getByRole("button", { name: "Protokoll abschliessen" }).click();
    const dialog = page.getByRole("dialog", { name: "Protokoll abschliessen?" });

    // Ruhige Zeile, standardmässig zugeklappt; «Protokoll abschliessen» ist von Anfang an bedienbar
    const row = dialog.getByRole("button", { name: /\d+ Hinweise?/ });
    await expect(row).toBeVisible();
    await expect(row).toHaveAttribute("aria-expanded", "false");
    await expect(dialog.getByRole("button", { name: "Protokoll abschliessen" })).toBeEnabled();
    await page.screenshot({ path: `${SHOTS}/dialog-zu-light-1440.png` });

    await row.click();
    await expect(dialog.getByText("Nur Empfehlungen – das Abschliessen geht trotzdem.")).toBeVisible();
    const card = dialog.locator(".close-check-card", { hasText: "Pendenz ohne Frist" });
    await expect(card).toBeVisible();
    expect(await dialog.locator(".close-check-card").count()).toBeLessThanOrEqual(5);
    await page.screenshot({ path: `${SHOTS}/dialog-offen-light-1440.png` });

    // Ignorieren: Karte weg, Zeile «1 ignoriert» mit Name/Datum und Rückgängig
    await card.getByRole("button", { name: "Ignorieren" }).click();
    await expect(card).toHaveCount(0);
    await dialog.getByRole("button", { name: /1 ignoriert/ }).click();
    await expect(dialog.getByText("Ein ignorierter Hinweis kommt nur wieder, wenn sich die Stelle deutlich ändert.")).toBeVisible();
    await dialog.getByRole("button", { name: "Rückgängig" }).click();
    await expect(dialog.locator(".close-check-card", { hasText: "Pendenz ohne Frist" })).toBeVisible();

    // Trotzdem abschliessen: ein Hinweis hält nie auf
    await dialog.getByRole("button", { name: "Protokoll abschliessen" }).click();
    const done = page.getByRole("dialog", { name: "Protokoll abgeschlossen" });
    await expect(done.getByText("Eingefroren")).toBeVisible({ timeout: 30_000 });
    expect((await (await request.get(`/api/protocols/${protocol.id}`)).json()).status).toBe("abgeschlossen");
  });

  test("Pendenz direkt aus der Karte anlegen (kein zweiter Dialog)", async ({ request, page }) => {
    const { protocol, elements } = await protocolWithTodo(request, "Karte");
    await toStatus(request, protocol.id, ["vorbereitet", "durchgeführt"]);
    const element = elements.find((entry) => entry.section_name_snapshot === "Begrüssung")!;
    // Die Regel «Pendenz im Text» läuft ab Werk im Schatten; die Antwort der Prüfung wird hier vorgegeben,
    // Ignorieren/Übernehmen und das Anlegen laufen gegen den echten Server.
    const finding = {
      key: "text_todo:e2e1", rule: "text_todo", group: "suggestion", level: "notice", presentation: "normal", block_id: element.blocks[0].id, element_id: element.id,
      object_ref: null, excerpt: "Sarah klärt bis Ende Januar, ob die Turnhalle frei ist.", reason: { code: "text_todo", params: {} },
      action: { type: "create_todo", prefill: { task: "Turnhalle klären (E2E-Karte)", assignee_id: null, due_date: "2027-01-31" } },
      confidence: 0.8, source: "local", content_hash: "b".repeat(32),
    };
    let created = false;
    await page.route(/\/api\/protocols\/[^/]+\/close-check$/, async (route) => {
      if (route.request().method() !== "POST") return route.fallback();
      await route.fulfill({
        json: {
          protocol_id: protocol.id, checked_at: new Date().toISOString(), findings: created ? [] : [finding], decided: [], ignored_count: 0,
          counts: { incomplete: 0, suggestion: created ? 0 : 1 },
        },
      });
    });
    await page.route(/\/api\/protocols\/[^/]+\/close-check\/decisions$/, async (route) => {
      await route.fulfill({ status: 201, json: { key: finding.key, decision: "accepted" } });
    });
    await openProtocol(page, protocol.id);
    await page.getByRole("button", { name: "Protokoll abschliessen" }).click();
    const dialog = page.getByRole("dialog", { name: "Protokoll abschliessen?" });
    await dialog.getByRole("button", { name: /1 Hinweis/ }).click();
    const card = dialog.locator(".close-check-card", { hasText: "Pendenz im Text" });
    await expect(card).toBeVisible();
    await expect(card.getByText("31.01.2027")).toBeVisible();

    created = true;
    await card.getByRole("button", { name: "Als Pendenz anlegen" }).click();
    await expect(card).toHaveCount(0);
    // Kein zweiter Dialog über dem Abschlussdialog
    await expect(page.getByRole("dialog")).toHaveCount(1);

    // Die neue Pendenz hängt an einem Pendenzen-Block des Protokolls, mit der Frist aus der Karte
    const fresh = (await (await request.get(`/api/protocols/${protocol.id}/elements`)).json()) as Element[];
    const todoBlocks = fresh.flatMap((entry) => entry.blocks).filter((block) => block.element_type_code === "todo");
    const found: { task: string; due_date: string | null }[] = [];
    for (const block of todoBlocks) {
      found.push(...((await (await request.get(`/api/protocol-element-blocks/${block.id}/todos`)).json()) as { task: string; due_date: string | null }[]));
    }
    expect(found.find((todo) => todo.task === "Turnhalle klären (E2E-Karte)")?.due_date).toBe("2027-01-31");
  });

  test("Menü «⋯ › Protokoll prüfen»: Seitenbereich ohne Abdunkelung, Protokoll bleibt bedienbar", async ({ request, page }) => {
    const { protocol } = await protocolWithTodo(request, "Menue");
    await openProtocol(page, protocol.id);
    await page.getByRole("button", { name: "Weitere Aktionen" }).click();
    await page.getByRole("menuitem", { name: "Protokoll prüfen" }).click();

    const panel = page.getByRole("dialog", { name: "Protokoll prüfen" });
    await expect(panel).toBeVisible();
    await expect(panel).toHaveAttribute("aria-modal", "false");
    await expect(panel.getByText(/Prüfung von \d{2}:\d{2} · nur Empfehlungen/)).toBeVisible();
    await expect(panel.locator(".close-check-card", { hasText: "Pendenz ohne Frist" })).toBeVisible();
    await expect(panel.getByRole("button", { name: "Nochmals prüfen" })).toBeEnabled();
    await page.screenshot({ path: `${SHOTS}/seitenbereich-light-1440.png` });

    // Das Protokoll daneben bleibt bedienbar (keine Abdunkelung, keine Fokusfalle)
    await page.getByRole("textbox", { name: "Traktandum hinzufügen" }).fill("Varia");
    await page.getByRole("textbox", { name: "Traktandum hinzufügen" }).press("Enter");
    await expect(page.locator(".protocol-doc-section-title", { hasText: "Varia" })).toBeVisible();

    // Zur Stelle springen: der Bereich bleibt am Desktop offen
    await panel.locator(".close-check-card", { hasText: "Pendenz ohne Frist" }).getByRole("button", { name: "Zur Stelle springen" }).click();
    await expect(panel).toBeVisible();
    await panel.getByRole("button", { name: "Schliessen" }).click();
    await expect(panel).toHaveCount(0);
  });

  test("abgeschlossenes Protokoll: kein Menüpunkt «Protokoll prüfen»", async ({ request, page }) => {
    const { protocol } = await protocolWithTodo(request, "Zu");
    await toStatus(request, protocol.id, ["vorbereitet", "durchgeführt", "abgeschlossen"]);
    await openProtocol(page, protocol.id);
    await page.getByRole("button", { name: "Weitere Aktionen" }).click();
    await expect(page.getByRole("menuitem", { name: "Protokoll prüfen" })).toHaveCount(0);
  });
});

