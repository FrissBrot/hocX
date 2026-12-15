import { expect, test, type Page } from "@playwright/test";

// 1.6.2 (Abnahme r99): In der Protokollliste auf dem Handy stand der Status «Geplant» als nackter
// Text statt als farbige Pille. Die Regeln .mobile-editor-status* lagen im Editor-CSS
// (protocol.css, nur protocols/[id]), die Liste (/protocols) lädt es nicht. Seite direkt laden,
// nicht vom Editor her navigieren - sonst bliebe dessen CSS im Dokument und verdeckte den Fehler.
// Screenshots unter test-results/protocol-list-390/.

const SHOTS = "test-results/protocol-list-390";

async function setTheme(page: Page, theme: "light" | "dark") {
  await page.evaluate((value) => document.documentElement.setAttribute("data-theme", value), theme);
  // Farbübergänge (--dur-base) abwarten, sonst zeigt der Screenshot Mischfarben
  await page.waitForTimeout(400);
}

test.describe("Protokollliste bei 390 px", () => {
  test.use({ viewport: { width: 390, height: 844 } });

  test("Status «In Vorbereitung» ist eine farbige Pille, hell und dunkel", async ({ page, request }) => {
    const suffix = `${Date.now()}-${Math.round(Math.random() * 1e6)}`;
    const templateResponse = await request.post("/api/templates", {
      data: { name: `E2E Liste 390 ${suffix}`, protocol_number_pattern: "L-{n}", title_pattern: "Liste {dd.mm.yyyy}", auto_create_next_protocol: false },
    });
    expect(templateResponse.ok(), await templateResponse.text()).toBeTruthy();
    const template = await templateResponse.json();
    const title = `E2E Liste 390 ${suffix}`;
    const protocolResponse = await request.post("/api/protocols/from-template", {
      data: { template_id: template.id, protocol_date: new Date().toISOString().slice(0, 10), title },
    });
    expect(protocolResponse.ok(), await protocolResponse.text()).toBeTruthy();
    const protocol = await protocolResponse.json();
    expect((await (await request.get(`/api/protocols/${protocol.id}`)).json()).status).toBe("geplant");

    await page.goto("/protocols");
    await page.locator(".mobile-page-list input").first().fill(title);
    const row = page.locator(".mobile-list-row", { hasText: title });
    await expect(row).toHaveCount(1);
    const pill = row.locator(".mobile-editor-status");
    await expect(pill).toHaveText("In Vorbereitung");

    for (const theme of ["light", "dark"] as const) {
      await setTheme(page, theme);
      await page.screenshot({ path: `${SHOTS}/protocol-list-390-${theme}.png` });
      const style = await pill.evaluate((element) => {
        const computed = getComputedStyle(element);
        const rowStyle = getComputedStyle(element.closest(".mobile-list-row") ?? document.body);
        return {
          background: computed.backgroundColor,
          rowBackground: rowStyle.backgroundColor,
          radius: parseFloat(computed.borderTopLeftRadius),
          paddingLeft: parseFloat(computed.paddingLeft),
        };
      });
      // Pille: eigene Hintergrundfarbe (nicht transparent, nicht die der Zeile), runde Ecken, Innenabstand.
      // soft: beide Themes prüfen und fotografieren, auch wenn das erste scheitert
      expect.soft(style.background, `${theme}: Hintergrund`).not.toMatch(/^rgba\(0, 0, 0, 0\)$|^transparent$/);
      expect.soft(style.background, `${theme}: Hintergrund wie die Zeile`).not.toBe(style.rowBackground);
      expect.soft(style.radius, `${theme}: Eckenradius`).toBeGreaterThan(4);
      expect.soft(style.paddingLeft, `${theme}: Innenabstand`).toBeGreaterThan(0);
    }
  });
});
