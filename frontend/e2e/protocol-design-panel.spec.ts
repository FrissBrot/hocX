import { test, expect } from "@playwright/test";

// «Design ändern» im Protokoll (Designer D4, 1.15): Panel öffnen, Stil per Tastatur wählen,
// Abschnitt ausblenden, «So übernehmen» (eigene Kopie für die Sitzungsvorlage), danach gilt die
// Gestaltung allein dieser Sitzungsvorlage. Screenshots Light/Dark bei 1440 px.

test("Protokoll: Design ändern und übernehmen", async ({ page, request }) => {
  test.setTimeout(240_000);
  const suffix = `${Date.now()}-${Math.round(Math.random() * 1e6)}`;
  const template = await (await request.post("/api/templates", {
    data: { name: `E2E Design ${suffix}`, protocol_number_pattern: "DS-{n}", title_pattern: "Design {dd.mm.yyyy}", auto_create_next_protocol: false },
  })).json();
  const protocolResponse = await request.post("/api/protocols/from-template", {
    data: { template_id: template.id, protocol_date: new Date().toISOString().slice(0, 10), title: `E2E Design ${suffix}` },
  });
  expect(protocolResponse.ok(), await protocolResponse.text()).toBeTruthy();
  const protocol = await protocolResponse.json();
  try {
    await page.setViewportSize({ width: 1440, height: 1000 });
    for (const theme of ["light", "dark"] as const) {
      await page.goto(`/protocols/${protocol.id}`);
      await page.evaluate((value) => localStorage.setItem("hocx-theme", value), theme);
      await page.reload();
      await page.getByRole("button", { name: "Design ändern" }).click();
      const panel = page.getByRole("dialog", { name: "Design ändern" });
      await expect(panel.getByRole("radiogroup", { name: "Stil" })).toBeVisible({ timeout: 60_000 });
      await expect(panel.locator(".protocol-design-preview img")).toBeVisible({ timeout: 60_000 });
      const styles = panel.getByRole("radiogroup", { name: "Stil" });
      for (const image of await styles.locator("img").all()) await image.scrollIntoViewIfNeeded();
      await panel.locator(".modal-content").evaluate((element) => element.scrollTo(0, 0));
      await page.screenshot({ path: `test-results/protocol-design-panel-open-${theme}-1440.png` });

      if (theme === "light") {
        // Tastatur: Stil wählen
        const alpin = styles.getByRole("radio", { name: /Alpin/ });
        await alpin.focus();
        await page.keyboard.press("Enter");
        await expect(alpin).toHaveAttribute("aria-checked", "true");
        const sections = panel.getByRole("group", { name: "Abschnitte" });
        const firstOn = sections.getByRole("button", { pressed: true }).last();
        await firstOn.click();
        await expect(panel.getByRole("button", { name: "So übernehmen" })).toBeEnabled();
        await panel.getByRole("button", { name: "So übernehmen" }).click();
        await expect(panel.locator(".status-success")).toBeVisible({ timeout: 60_000 });
        await expect(panel.getByText(/Gilt für die Sitzungsvorlage «E2E Design/)).toBeVisible();
        await expect(panel.locator(".protocol-design-preview img")).toBeVisible({ timeout: 60_000 });
        await page.waitForTimeout(1500);
        await page.screenshot({ path: `test-results/protocol-design-panel-applied-${theme}-1440.png` });
        // Escape schliesst, der Fokus geht zurück auf den Knopf
        await page.keyboard.press("Escape");
        await expect(panel).toBeHidden();
        await expect(page.getByRole("button", { name: "Design ändern" })).toBeFocused();
      } else {
        await page.waitForTimeout(500);
        await page.screenshot({ path: `test-results/protocol-design-panel-applied-${theme}-1440.png` });
      }
      const designs = await (await request.get(`/api/document-studio/session-templates/${template.id}/designs`)).json();
      expect(designs.find((item: { document_type: string }) => item.document_type === "protocol").owned).toBe(true);
    }
  } finally {
    await request.delete(`/api/protocols/${protocol.id}`);
  }
});
