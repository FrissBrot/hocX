import { expect, test } from "@playwright/test";

import { locales } from "../i18n/locale-config.generated";
import claims from "../lib/website/security-claims.generated.json";

// Sicherheitsseite der Website (/security, 1.13): ohne Sitzung erreichbar, alle Sprachen ohne
// fehlende Schlüssel, jede Aussage aus security-claims.json sichtbar im DOM, Tastatur (Abschnitts-
// navigation, Aufklappen der Grenzen/Belege, Link kopieren), Light/Dark bei 1440 und 390 px ohne
// horizontales Scrollen, /.well-known/security.txt mit GitHub-Meldeweg. Im E2E-Stack gibt es keine
// Website-Domain, deshalb /website/security. Screenshots: test-results/website-security-*.png.

test.use({ storageState: { cookies: [], origins: [] } });

const PATH = "/website/security";
const baseURL = process.env.PLAYWRIGHT_BASE_URL ?? "http://127.0.0.1:13000";
type Claim = { id: string; text: Record<string, string> };

for (const locale of locales) {
  test(`Sicherheitsseite auf ${locale}: alle Aussagen, keine fehlenden Texte`, async ({ context, page }) => {
    test.setTimeout(90_000);
    await context.addCookies([{ name: "hocx_locale", value: locale, url: baseURL }]);
    const response = await page.goto(PATH);
    expect(response?.status()).toBe(200);
    await expect(page.getByRole("heading", { level: 1 })).toBeVisible();
    await expect(page.getByText(/MISSING_MESSAGE|website\.securityPage\./)).toHaveCount(0);
    const content = ((await page.locator("main").textContent()) ?? "").replace(/\s+/g, " ");
    const missing = (claims.claims as Claim[]).filter((claim) => !content.includes(claim.text[locale].replace(/\s+/g, " "))).map((claim) => claim.id);
    expect(missing).toEqual([]);
  });
}

test("Sicherheitsseite: Tastatur, Meldeweg, Light/Dark 1440/390", async ({ page }) => {
  test.setTimeout(180_000);
  await page.goto(PATH);
  await expect(page.getByRole("heading", { level: 1 })).toBeVisible();

  // Abschnittsnavigation per Tastatur
  const sectionNav = page.getByRole("navigation", { name: "Abschnitte dieser Seite" });
  await sectionNav.getByRole("link", { name: "Mandantentrennung" }).focus();
  await page.keyboard.press("Enter");
  await expect(page).toHaveURL(/#mandanten$/);
  await expect(page.locator("#mandanten-t")).toBeInViewport();

  // «Geltungsbereich und Grenzen» und «Belege» klappen per Tastatur auf
  const section = page.locator("#mandanten");
  const limits = section.locator("details.ws-sec-scope summary");
  await limits.focus();
  await page.keyboard.press("Enter");
  await expect(section.locator("details.ws-sec-scope")).toHaveAttribute("open", "");
  const evidence = section.locator("details.ws-sec-evidence summary");
  await evidence.focus();
  await page.keyboard.press("Space");
  const evidenceLinks = section.locator("details.ws-sec-evidence a");
  await expect(evidenceLinks.first()).toBeVisible();
  expect(await evidenceLinks.first().getAttribute("href")).toMatch(/^https:\/\/github\.com\/FrissBrot\/hocX\/blob\/main\//);

  // Geplantes ist als geplant markiert - im Abschnitt der ersten geplanten Aussage (seit 1.14 haben
  // Mandantentrennung und Konten nichts Geplantes mehr)
  const planned = (claims.claims as { section: string; status: string }[]).find((claim) => claim.status === "geplant");
  if (planned) {
    await expect(page.locator(`#${planned.section}`).getByText(/^Geplant · hocX \d+\.\d+$/).first()).toBeVisible();
  }

  // Meldeweg: GitHub «Private vulnerability reporting»
  await expect(page.getByRole("link", { name: "Vertraulich melden" })).toHaveAttribute("href", claims.report_url);

  // Link kopieren per Tastatur
  await page.context().grantPermissions(["clipboard-read", "clipboard-write"]);
  const copy = page.getByRole("button", { name: "Link kopieren" });
  await copy.focus();
  await page.keyboard.press("Enter");
  await expect(page.getByText("Link kopiert.")).toBeVisible();

  // Fusszeile und Rechtstexte verlinken die Seite
  await expect(page.locator("footer").locator(`a[href="${PATH}"]`)).toHaveCount(1);
  await page.goto("/website/privacy");
  await expect(page.locator(`a[href="${PATH}"]`).first()).toBeVisible();

  for (const theme of ["light", "dark"]) {
    for (const width of [1440, 390]) {
      await page.setViewportSize({ width, height: width > 640 ? 900 : 844 });
      await page.goto(PATH);
      await page.evaluate((value) => localStorage.setItem("hocx-theme", value), theme);
      await page.reload();
      await expect(page.getByRole("heading", { level: 1 })).toBeVisible();
      await expect(page.locator("html")).toHaveAttribute("data-theme", theme);
      // Alle Details offen, damit der Screenshot alles zeigt und nichts überläuft
      await page.evaluate(() => document.querySelectorAll("details").forEach((item) => item.setAttribute("open", "")));
      const overflow = await page.evaluate(() => document.documentElement.scrollWidth - document.documentElement.clientWidth);
      expect(overflow, `${theme} ${width}px scrollt horizontal`).toBeLessThanOrEqual(0);
      await page.screenshot({ path: `test-results/website-security-${theme}-${width}.png`, fullPage: true });
    }
  }
});

test("security.txt nennt den GitHub-Meldeweg und ein Ablaufdatum", async ({ request }) => {
  const response = await request.get("/.well-known/security.txt");
  expect(response.status()).toBe(200);
  expect(response.headers()["content-type"]).toContain("text/plain");
  const body = await response.text();
  expect(body).toContain(`Contact: ${claims.report_url}`);
  const expires = /^Expires: (.+)$/m.exec(body)?.[1] ?? "";
  expect(new Date(expires).getTime()).toBeGreaterThan(Date.now());
  expect(body).toContain("Policy: https://github.com/FrissBrot/hocX/blob/main/SECURITY.md");
});
