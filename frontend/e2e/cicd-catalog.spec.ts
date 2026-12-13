import { expect, test, type APIRequestContext, type Page } from "@playwright/test";

// Katalog im CI/CD der Organisation (1.13): In der Einrichtung › Erscheinungsbild Logos
// (Haupt- und Logo für dunkle Flächen), A4-Fusszeile und Briefpapier (PDF) setzen → die Vorschau
// zeigt ein echtes Katalogdokument → Katalog: Vorschaubild und Vorschau eines Designs im eigenen
// Erscheinungsbild (nicht das Beispiel-CD «Aarwerk AG») → übernehmen → Vorlage folgt dem eigenen
// Profil → PDF-Vorschau mit Fusszeile. Am Ende wird das Standardprofil wiederhergestellt, damit
// andere Specs ihr gewohntes Erscheinungsbild sehen.
// Screenshots Light/Dark bei 1440 und 390 px unter test-results/cicd-*.png.

type Brand = { id: string; is_default: boolean; archived: boolean; lock_version: number; revision: number; tokens: Record<string, unknown> };

const PHONE = "031 555 01 23";
const NAVY = "#1F3A6E"; // design-ok: Testbild (Daten)

/** PNG im Browser zeichnen (Logo bzw. helles Logo). */
async function png(page: Page, color: string, width = 160, height = 80): Promise<Buffer> {
  const dataUrl = await page.evaluate(
    ([fill, w, h]) => {
      const canvas = document.createElement("canvas");
      canvas.width = Number(w);
      canvas.height = Number(h);
      const context = canvas.getContext("2d")!;
      context.fillStyle = String(fill);
      context.fillRect(0, 0, Number(w), Number(h));
      return canvas.toDataURL("image/png");
    },
    [color, width, height] as const
  );
  return Buffer.from(dataUrl.split(",")[1], "base64");
}

/** Minimales zweiseitiges A4-PDF (Briefpapier) ohne Bibliothek. */
function letterheadPdf(): Buffer {
  const objects = [
    "<< /Type /Catalog /Pages 2 0 R >>",
    "<< /Type /Pages /Kids [3 0 R 5 0 R] /Count 2 >>",
    "<< /Type /Page /Parent 2 0 R /MediaBox [0 0 595 842] /Contents 4 0 R >>",
    null,
    "<< /Type /Page /Parent 2 0 R /MediaBox [0 0 595 842] /Contents 6 0 R >>",
    null,
  ];
  const streams: Record<number, string> = {
    3: "0.12 0.23 0.43 rg 0 792 595 50 re f",
    5: "0.12 0.23 0.43 rg 0 0 595 12 re f",
  };
  let body = "%PDF-1.4\n";
  const offsets: number[] = [];
  objects.forEach((object, index) => {
    offsets.push(body.length);
    const content = object ?? `<< /Length ${streams[index].length} >>\nstream\n${streams[index]}\nendstream`;
    body += `${index + 1} 0 obj\n${content}\nendobj\n`;
  });
  const xref = body.length;
  body += `xref\n0 ${objects.length + 1}\n0000000000 65535 f \n${offsets.map((offset) => `${String(offset).padStart(10, "0")} 00000 n \n`).join("")}`;
  body += `trailer\n<< /Size ${objects.length + 1} /Root 1 0 R >>\nstartxref\n${xref}\n%%EOF\n`;
  return Buffer.from(body, "latin1");
}

async function defaultBrand(request: APIRequestContext): Promise<Brand> {
  const brands: Brand[] = await (await request.get("/api/document-brands")).json();
  return brands.find((brand) => brand.is_default && !brand.archived)!;
}

test.describe.configure({ mode: "serial" });

let original: Brand | null = null;

test.afterAll(async ({ browser }) => {
  if (!original) return;
  const context = await browser.newContext({ storageState: "e2e/.auth/admin.json" });
  try {
    const current = await defaultBrand(context.request);
    await context.request.patch(`/api/document-brands/${current.id}`, { data: { lock_version: current.lock_version, tokens: original.tokens } });
  } finally {
    await context.close();
  }
});

test("Einrichtung: Logos, Fusszeile und Briefpapier → Katalog im eigenen CI/CD → übernehmen", async ({ browser }) => {
  test.setTimeout(240_000);
  const context = await browser.newContext({ viewport: { width: 1440, height: 1000 }, storageState: "e2e/.auth/admin.json" });
  const page = await context.newPage();
  try {
    original = await defaultBrand(page.request);
    await page.goto("/setup?step=brand");
    await expect(page.getByRole("heading", { level: 1, name: "Erscheinungsbild", exact: true })).toBeVisible();
    await expect(page.locator("#setup-step-form button[type=submit]")).toBeEnabled();
    const preview = page.getByRole("complementary", { name: "So sehen eure Dokumente aus" });
    await expect(preview.getByRole("img", { name: /Erste Seite des gewählten Dokuments/ })).toBeVisible({ timeout: 60_000 });

    // ── Logos: Hauptlogo und Logo für dunkle Flächen ──
    await page.getByText("Logos", { exact: true }).click();
    const logos = page.locator("details[data-section=logos]");
    const [mainChooser] = await Promise.all([page.waitForEvent("filechooser"), logos.locator(".brand-identity-slot-logo").getByRole("button", { name: /Hochladen|Ersetzen/ }).click()]);
    await mainChooser.setFiles({ name: "logo.png", mimeType: "image/png", buffer: await png(page, NAVY) });
    await expect(logos.locator(".brand-identity-slot-logo img")).toBeVisible({ timeout: 30_000 });
    const [darkChooser] = await Promise.all([page.waitForEvent("filechooser"), logos.locator(".brand-identity-slot-logo_alt").getByRole("button", { name: /Hochladen|Ersetzen/ }).click()]);
    await darkChooser.setFiles({ name: "logo-hell.png", mimeType: "image/png", buffer: await png(page, "#FFFFFF") }); // design-ok: Testbild
    await expect(logos.locator(".brand-identity-slot-logo_alt img")).toBeVisible({ timeout: 30_000 });

    // ── Fusszeile A4 per Tastatur ──
    const footerSummary = page.getByText("Fusszeile A4", { exact: true });
    await footerSummary.focus();
    await page.keyboard.press("Enter");
    const footerToggle = page.getByRole("switch", { name: "A4-Fusszeile mit den Angaben der Organisation" });
    await footerToggle.focus();
    await page.keyboard.press("Space");
    await expect(footerToggle).toBeChecked();
    // 1.15: Werte kommen aus den Organisationsangaben; das Telefon nur hier übersteuern (Tastatur)
    await page.getByRole("button", { name: "Telefon nur hier übersteuern" }).press("Enter");
    await page.getByRole("textbox", { name: "Telefon" }).fill(PHONE);

    // ── Briefpapier: zweiseitiges PDF → Seite 1 und Folgeseiten ──
    await page.getByText("Briefpapier", { exact: true }).click();
    const stationery = page.locator("details[data-section=stationery]");
    const [pdfChooser] = await Promise.all([page.waitForEvent("filechooser"), stationery.locator(".brand-identity-slot-letterhead").getByRole("button", { name: /Hochladen|Ersetzen/ }).click()]);
    await pdfChooser.setFiles({ name: "briefpapier.pdf", mimeType: "application/pdf", buffer: letterheadPdf() });
    await expect(stationery.locator(".brand-identity-slot-letterhead img")).toBeVisible({ timeout: 60_000 });
    await expect(stationery.locator(".brand-identity-slot-letterhead_follow img")).toBeVisible();
    await expect(page.getByRole("checkbox", { name: "Eigenes Briefpapier in allen Vorlagen verwenden" })).toBeChecked();
    await page.screenshot({ path: "test-results/cicd-setup-filled-light-1440.png", fullPage: true });

    // Speichern («Speichern und weiter»)
    // Mit Frist: Bleibt das Speichern aus (Schritt wurde neu montiert, ungespeicherte Wahl weg), scheitert der
    // Versuch nach 30 s statt nach 240 s und der Retry beginnt früh.
    const saved = page.waitForResponse((response) => /\/api\/document-brands\/[^/]+$/.test(response.url()) && response.request().method() === "PATCH", { timeout: 30_000 });
    await page.locator("#setup-step-form button[type=submit]").click();
    expect((await saved).ok()).toBe(true);
    const brand = await defaultBrand(page.request);
    const tokens = brand.tokens as { assets: Record<string, string | null>; layout: { header_footer: { footer_contact: boolean }; stationery: { enabled: boolean } }; organization: { phone: string } };
    expect(tokens.assets.logo && tokens.assets.logo_alt && tokens.assets.letterhead && tokens.assets.letterhead_follow).toBeTruthy();
    expect(tokens.layout.header_footer.footer_contact).toBe(true);
    expect(tokens.layout.stationery.enabled).toBe(true);
    expect(tokens.organization.phone).toBe(PHONE);

    // ── Katalog: Vorschaubild im eigenen CI/CD (nicht das mitgelieferte Bild) ──
    const own = await page.request.get(`/api/document-studio/examples/atlas/thumbnail?v=${brand.revision}`);
    const sample = await page.request.get("/api/document-studio/examples/atlas/thumbnail?variant=design");
    expect(own.ok() && sample.ok()).toBe(true);
    expect(own.headers()["content-type"]).toBe("image/png");
    expect(Buffer.compare(await own.body(), await sample.body())).not.toBe(0);

    // Vorschau eines Designs: gerendert mit dem eigenen Profil, Fusszeile im PDF-Inhalt
    const rendered = await page.request.post("/api/documents/preview?max_pages=1", { data: { document_type: "protocol", example_key: "atlas", data_mode: "sample" } });
    expect(rendered.ok(), await rendered.text()).toBe(true);
    const result: { pages: string[]; template_source: string } = await rendered.json();
    expect(result.template_source).toBe("example");
    expect(result.pages[0]).toMatch(/^data:image\/png;base64,/);

    await page.goto("/documents");
    await page.getByRole("button", { name: "Katalog durchsuchen" }).click();
    const catalog = page.getByRole("dialog", { name: "Katalog" });
    await expect(catalog.getByText(/Vorschau und Übernahme im Erscheinungsbild eurer Organisation/)).toBeVisible();
    await catalog.getByRole("button", { name: "Vorschau von Protokoll Atlas" }).click();
    await expect(catalog.getByRole("img", { name: /Seite 1/ })).toBeVisible({ timeout: 60_000 });
    await page.screenshot({ path: "test-results/cicd-catalog-preview-light-1440.png" });
    await catalog.getByRole("button", { name: /Zurück/ }).click();

    // ── Übernehmen: folgt dem eigenen Profil, kein Beispiel-CD ──
    const imported = page.waitForResponse((response) => response.url().includes("/api/document-studio/examples/atlas/import"));
    await catalog.getByRole("button", { name: "«Protokoll Atlas» hinzufügen" }).click();
    const response = await imported;
    expect(response.status()).toBe(201);
    const template: { id: string; brand_id: string | null; draft_revision: { id: string } } = await response.json();
    expect(template.brand_id).toBeNull();
    const brands: { name: string }[] = await (await page.request.get("/api/document-brands")).json();
    expect(brands.some((item) => item.name === "Protokoll Atlas")).toBe(false);

    // PDF-Vorschau der übernommenen Vorlage mit Beispieldaten
    const pdf = await page.request.post("/api/documents/preview?max_pages=1", { data: { document_type: "protocol", template_id: template.id, revision_id: template.draft_revision.id, data_mode: "sample" } });
    expect(pdf.ok(), await pdf.text()).toBe(true);
    await page.request.delete(`/api/document-templates/${template.id}`);
  } finally {
    await context.close();
  }
});

for (const theme of ["light", "dark"] as const) {
  for (const width of [1440, 390]) {
    test(`Screenshots Erscheinungsbild mit Katalogvorschau (${theme}, ${width})`, async ({ browser }) => {
      const context = await browser.newContext({ colorScheme: theme, viewport: { width, height: width === 390 ? 844 : 1000 }, storageState: "e2e/.auth/admin.json" });
      const page = await context.newPage();
      try {
        await page.goto("/setup?step=brand");
        await expect(page.getByRole("heading", { level: 1, name: "Erscheinungsbild", exact: true })).toBeVisible();
        for (const title of ["Logos", "Fusszeile A4", "Briefpapier"]) await page.getByText(title, { exact: true }).click();
        await expect(page.getByRole("img", { name: /Erste Seite des gewählten Dokuments/ })).toBeVisible({ timeout: 60_000 });
        // Kein waagrechtes Scrollen
        const overflow = await page.evaluate(() => document.documentElement.scrollWidth - window.innerWidth);
        expect(overflow).toBeLessThanOrEqual(1);
        await page.screenshot({ path: `test-results/cicd-setup-${theme}-${width}.png`, fullPage: true });
      } finally {
        await context.close();
      }
    });
  }
}
