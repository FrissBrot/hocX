import { test, expect } from "@playwright/test";

// Landing Page v3 (Design «hocX Landing Page v3»): Inhalte aus den öffentlichen Endpunkten
// (Abos, Kunden), Bedienung per Tastatur (Navigation, Produkt-Tour, Fragen), Seite «Neuigkeiten»
// über die Fusszeile. Legt Screenshots (Light/Dark, 1440 und 390 px) ab.

test("Landing Page: Daten aus dem Katalog und Bedienung per Tastatur", async ({ page }) => {
  test.setTimeout(180_000);
  const comparison = await (await page.request.get("/api/public/plan-comparison")).json();
  const customers: { name: string }[] = await (await page.request.get("/api/public/customers")).json();
  const count = await page.request.get("/api/public/customers/count");
  expect(count.ok()).toBe(true);
  expect(Object.keys(await count.json())).toEqual(["organizations_at_least"]);

  await page.setViewportSize({ width: 1440, height: 1000 });
  await page.goto("/website");
  await expect(page.getByRole("heading", { level: 1, name: /Von der Sitzung zum fertigen Protokoll/ })).toBeVisible({ timeout: 60_000 });

  // Abos genau wie im Katalog, Kunden genau wie freigegeben
  const pricing = page.locator("#preise");
  for (const plan of comparison.plans) await expect(pricing.getByRole("heading", { name: plan.name, exact: true })).toBeVisible();
  for (const customer of customers) await expect(page.getByRole("region", { name: "Im Einsatz bei" }).getByText(customer.name, { exact: true })).toBeVisible();

  // Produkt-Tour: ein Tab-Halt, Pfeiltasten wechseln den Bereich
  const firstTab = page.getByRole("tab").first();
  await firstTab.focus();
  await page.keyboard.press("ArrowRight");
  await expect(page.getByRole("tab", { name: "Pendenzen" })).toHaveAttribute("aria-selected", "true");
  await expect(page.getByRole("tab", { name: "Pendenzen" })).toBeFocused();

  // Fragen: per Tastatur auf- und zuklappen
  const question = page.locator(".ws-faq-question").nth(1);
  await question.focus();
  await page.keyboard.press("Enter");
  await expect(page.locator(".ws-faq-item").nth(1)).toHaveAttribute("open", "");

  // Hauptnavigation per Tastatur: «Funktionen» springt zum Abschnitt «Im Alltag»
  const features = page.getByRole("navigation", { name: "Hauptnavigation" }).getByRole("link", { name: "Funktionen" });
  await features.focus();
  await page.keyboard.press("Enter");
  await expect(page).toHaveURL(/#mehr$/);
  await expect(page.getByRole("heading", { level: 2, name: "Auch zwischen den Sitzungen." })).toBeInViewport();

  // Sprachwahl kompakt («Globus DE», 1.12): Menüknopf, Pfeil öffnet, Escape schliesst
  const language = page.getByRole("banner").getByRole("button", { name: "Sprache: Deutsch" });
  await expect(language).toHaveText("DE");
  await language.focus();
  await page.keyboard.press("ArrowDown");
  const languageMenu = page.getByRole("menu", { name: "Sprache" });
  await expect(languageMenu).toBeVisible();
  await expect(languageMenu.getByRole("menuitemradio", { name: "Deutsch" })).toHaveAttribute("aria-checked", "true");
  await page.keyboard.press("Escape");
  await expect(languageMenu).not.toBeVisible();
  await expect(language).toBeFocused();

  // Rechtsseite mit neuem Namen
  await expect(page.locator("#sicherheit").getByRole("link", { name: "Beigezogene Dienstleister" })).toBeVisible();

  // Neuigkeiten über die Fusszeile
  await page.getByRole("contentinfo").getByRole("link", { name: "Neuigkeiten" }).click();
  await expect(page).toHaveURL(/\/website\/changes$/);
  await expect(page.getByRole("heading", { level: 1, name: "Neue Funktionen in hocX" })).toBeVisible();
  await expect(page.locator(".ws-release").first()).toBeVisible();

  // «hocX Nonprofit» über die Fusszeile, Anfrage per E-Mail
  await page.getByRole("contentinfo").getByRole("link", { name: "hocX Nonprofit" }).click();
  await expect(page).toHaveURL(/\/website\/nonprofit$/);
  await expect(page.getByRole("heading", { level: 1, name: /Wer etwas für die Gesellschaft leistet/ })).toBeVisible();
  // Inhalt aus 1.13: Antrag in den Einstellungen (Abo & Nutzung › Nonprofit), nicht per E-Mail
  await expect(page.getByRole("link", { name: "Nonprofit-Status beantragen" }).first()).toHaveAttribute("href", /\/tenant-settings\/abo\?tab=nonprofit$/);
});

test("Landing Page: Screenshots Light/Dark, 1440 und 390 px", async ({ page }) => {
  test.setTimeout(240_000);
  for (const theme of ["light", "dark"]) {
    for (const width of [1440, 390]) {
      await page.setViewportSize({ width, height: 1000 });
      await page.goto("/website");
      await page.evaluate((value) => localStorage.setItem("hocx-theme", value), theme);
      await page.reload();
      // Die Seite selbst (nicht die Fehlerseite): Hero-Titel und Preisabschnitt
      await expect(page.getByRole("heading", { level: 1, name: /Von der Sitzung zum fertigen Protokoll/ })).toBeVisible({ timeout: 60_000 });
      await expect(page.locator("#preise")).toBeAttached();
      // keine waagrechte Scrollleiste
      const overflow = await page.evaluate(() =>
        document.documentElement.scrollWidth <= window.innerWidth
          ? []
          : [...document.querySelectorAll("body *")]
              .filter((element) => {
                if (element.getBoundingClientRect().right <= window.innerWidth + 1) return false;
                // In einem eigenen Scroll-/Clip-Bereich (z. B. Vergleichstabelle) zählt es nicht
                for (let parent = element.parentElement; parent && parent !== document.body; parent = parent.parentElement) {
                  if (getComputedStyle(parent).overflowX !== "visible") return false;
                }
                return true;
              })
              .slice(0, 8)
              .map((element) => `${element.tagName.toLowerCase()}.${element.className} → ${Math.round(element.getBoundingClientRect().right)}`)
      );
      expect(overflow, `${theme} ${width}`).toEqual([]);
      // Auch nichts, was nur die (versteckte) Seitenbreite vergrössert: der Inhalt bleibt in der Spalte
      const contentWidth = await page.evaluate(() =>
        Math.max(...[...document.querySelectorAll("main > *, header, footer")].map((element) => element.scrollWidth))
      );
      expect(contentWidth, `${theme} ${width}`).toBeLessThanOrEqual(width);
      // Auch das Dokument selbst scrollt nicht waagrecht (1.12: versteckte Screenreader-Texte der
      // Vergleichstabelle lagen ausserhalb ihres Scrollbereichs und machten die Seite 604 px breit)
      expect(await page.evaluate(() => document.documentElement.scrollWidth), `${theme} ${width}`).toBeLessThanOrEqual(width);
      if (width === 390) {
        // Fusslinks und Sprachwahl sind Fingerziele (mindestens 44 px hoch, --touch-target)
        const smallTargets = await page.evaluate(() =>
          [...document.querySelectorAll(".ws-footer-column a, .ws-language-trigger")]
            .filter((element) => {
              const height = element.getBoundingClientRect().height;
              return height > 0 && height < 44;
            })
            .map((element) => `${element.textContent?.trim()} ${Math.round(element.getBoundingClientRect().height)}`)
        );
        expect(smallTargets, theme).toEqual([]);
      }
      // Auf die Viewport-Breite zugeschnitten (body schneidet waagrecht ab, fullPage misst sonst mehr)
      const height = await page.evaluate(() => document.documentElement.scrollHeight);
      await page.screenshot({ path: `test-results/website-v3-${theme}-${width}.png`, fullPage: true, clip: { x: 0, y: 0, width, height } });
      await page.goto("/website/changes");
      await expect(page.getByRole("heading", { level: 1, name: "Neue Funktionen in hocX" })).toBeVisible();
      const changesHeight = await page.evaluate(() => document.documentElement.scrollHeight);
      await page.screenshot({ path: `test-results/website-v3-changes-${theme}-${width}.png`, fullPage: true, clip: { x: 0, y: 0, width, height: changesHeight } });
      await page.goto("/website/nonprofit");
      await expect(page.getByRole("heading", { level: 1, name: /Wer etwas für die Gesellschaft leistet/ })).toBeVisible();
      expect(await page.evaluate(() => document.documentElement.scrollWidth <= window.innerWidth), `nonprofit ${theme} ${width}`).toBe(true);
      const nonprofitHeight = await page.evaluate(() => document.documentElement.scrollHeight);
      await page.screenshot({ path: `test-results/website-v3-nonprofit-${theme}-${width}.png`, fullPage: true, clip: { x: 0, y: 0, width, height: nonprofitHeight } });
    }
  }
});
