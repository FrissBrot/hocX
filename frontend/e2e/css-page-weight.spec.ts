import { expect, test, type Page } from "@playwright/test";

// CSS je Seite wie in der Test-Host-Abnahme TH-22 (scripts/testhost/browser-checks.mjs, loadMetrics):
// Seite hart laden, 3 s warten, dann die Summe von decodedBodySize aller .css-Ressourcen. Das umfasst
// auch CSS, das Next.js beim Vorladen (Prefetch) verlinkter Routen per <link rel="preload" as="style">
// mitlädt (Layouts bis zur ersten loading.tsx, z. B. todos.css über «Meine Aufgaben»), und CSS
// nachgeladener Komponenten, die beim Laden erscheinen. scripts/check-bundle-budget.py rechnet die
// Seitenleiste statisch nach, nicht aber datenabhängige Links (Protokolle auf der Startseite).
// Fund 1.16.0: Build-Prüfung 369 KB, Abnahme 403 KB auf der Protokollseite.
// Grenze = FAIL-Grenze der Abnahme. Nicht anheben: eine Seite darüber fällt in der Abnahme durch.
const ABNAHME_CSS_KB = 400;

type CssResource = { name: string; kb: number; initiator: string };

async function cssOnLoad(page: Page, target: string) {
  await page.goto(target, { waitUntil: "load" });
  await page.mouse.move(720, 400);
  await page.waitForTimeout(3000);
  return page.evaluate(() =>
    performance
      .getEntriesByType("resource")
      .filter((item) => item.name.includes(".css"))
      .map((item) => {
        const entry = item as PerformanceResourceTiming;
        return { name: new URL(entry.name).pathname, kb: (entry.decodedBodySize || 0) / 1024, initiator: entry.initiatorType };
      }),
  ) as Promise<CssResource[]>;
}

async function post(page: Page, url: string, data: unknown) {
  const response = await page.request.post(url, { data });
  expect(response.ok(), `POST ${url}: ${await response.text()}`).toBeTruthy();
  return response.json();
}

// Protokoll mit den häufigsten Bausteinen (Text, Pendenzen, Bilder, Aufzählung, Anwesenheit, Datum,
// Notizen) - die Abnahme misst ihr grösstes Protokoll mit Pendenzenblock (pickProtocol).
async function protocolWithBlocks(page: Page): Promise<string> {
  const suffix = `${Date.now()}-${Math.round(Math.random() * 1e6)}`;
  const blocks = [[1, "Text"], [2, "Pendenzen"], [3, "Bilder"], [8, "Aufzählung"], [9, "Anwesenheit"], [10, "Datum"], [17, "Notizen"]] as const;
  const template = await post(page, "/api/templates", { name: `E2E CSS ${suffix}`, protocol_number_pattern: "P-{n}", title_pattern: "CSS {dd.mm.yyyy}", auto_create_next_protocol: false });
  const definition = await post(page, "/api/element-definitions", {
    title: `CSS ${suffix}`,
    blocks: blocks.map(([type, title], index) => ({ id: index + 1, title, block_title: title, element_type_id: type, render_type_id: 2, sort_index: (index + 1) * 10, configuration_json: {} })),
  });
  await post(page, `/api/templates/${template.id}/elements`, { element_definition_id: definition.id, sort_index: 10 });
  const protocol = await post(page, "/api/protocols/from-template", { template_id: template.id, protocol_date: new Date().toISOString().slice(0, 10), title: `E2E CSS ${suffix}` });
  return protocol.id;
}

test.describe("CSS je Seite wie in der Abnahme (TH-22)", () => {
  test.use({ viewport: { width: 1440, height: 1000 } });

  test("Protokollseite und Hauptseiten bleiben unter der Abnahme-Grenze", async ({ page }, testInfo) => {
    const protocolId = await protocolWithBlocks(page);
    const targets = ["/", "/events", "/participants", "/todos", `/protocols/${protocolId}`];
    const problems: string[] = [];
    const lines: string[] = [];
    for (const target of targets) {
      const resources = await cssOnLoad(page, target);
      const total = resources.reduce((sum, item) => sum + item.kb, 0);
      const preloaded = resources.filter((item) => item.initiator === "link" || item.initiator === "other");
      lines.push(`${target}: ${total.toFixed(1)} KB in ${resources.length} Dateien`);
      for (const item of [...resources].sort((a, b) => b.kb - a.kb)) lines.push(`  ${item.kb.toFixed(1).padStart(6)} KB ${item.initiator.padEnd(6)} ${item.name}`);
      if (Math.round(total) > ABNAHME_CSS_KB) problems.push(`${target}: CSS ${Math.round(total)} KB > ${ABNAHME_CSS_KB} KB (${preloaded.length} Dateien über <link>)`);
    }
    const report = lines.join("\n");
    console.log(report);
    await testInfo.attach("css-je-seite.txt", { body: report, contentType: "text/plain" });
    expect(problems, report).toEqual([]);
  });
});
