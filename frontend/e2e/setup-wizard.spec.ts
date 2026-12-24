import { expect, type Page } from "@playwright/test";

import { isolatedTest } from "./isolated-tenant";
import { buildXlsx } from "./xlsx-fixture";

// Einrichtungs-Assistent (hocX 1.11, app/setup): Organisation mit Sprache der Organisation (Kanton seit 1.12 entfernt), AVV,
// Mitglieder aus einer zur Laufzeit erzeugten .xlsx mit Spaltenzuordnung, Überspringen, «Später
// fortsetzen», Willkommen und Abschluss - per Tastatur. Mobil (390 px): «Link an meine E-Mail».
//
// Läuft im Demo-Verein (Modus «card»): der Assistent ist dort über /setup erreichbar, ohne dass
// die Startseite umleitet oder die AVV-Sperre andere Specs trifft. Den AVV nimmt die Spec nicht an
// (bliebe für alle Specs bestehen); Annahme mit Step-up prüft backend/tests/test_setup_api.py.
// Screenshots Light/Dark bei 1440 und 390 px unter test-results/setup-wizard-*.png.

const THEMES = ["light", "dark"] as const;

// Eigener Mandant (isolated-tenant.ts): der Einrichtungsstand (/api/setup: Schritte, Modus, Karte) gilt
// für den ganzen Mandanten und wurde parallel von setup-settings, setup-legacy, setup-team-remind und
// dashboard-widgets verändert (Schritt «Mitglieder» war dann schon erledigt).
const test = isolatedTest("isolated-setup-wizard");

async function openStep(page: Page, key: string, title: string) {
  const response = await page.goto(`/setup?step=${key}`);
  expect(response?.status(), `Seite /setup?step=${key} (Server-Render)`).toBe(200);
  const heading = page.getByRole("heading", { level: 1, name: title, exact: true });
  await expect(heading).toBeVisible();
  // Der Titel bekommt nach dem Schrittwechsel den Fokus (Screenreader)
  await expect(heading).toBeFocused();
}

test.describe.configure({ mode: "serial" });

for (const theme of THEMES) {
  test(`Assistent am Computer per Tastatur (${theme})`, async ({ browser, tenant }) => {
    test.setTimeout(120_000);
    const context = await browser.newContext({ colorScheme: theme, viewport: { width: 1440, height: 1000 }, storageState: tenant.accounts.admin!.authFile });
    const page = await context.newPage();
    const shot = (name: string) => page.screenshot({ path: `test-results/setup-wizard-${name}-${theme}-1440.png`, fullPage: true });
    const createdIds: string[] = [];
    const createdEventIds: string[] = [];
    const suffix = `${Date.now()}${theme}`;
    let notifyBefore: string | null = null;
    let profilBefore: string | null = null;
    let tenantRestore: { url: string; form: Record<string, string> } | null = null;
    try {
      // ── Organisation: Sprache der Organisation im Profilformular, kein Kanton mehr (1.12) ──
      await openStep(page, "profil", "Organisation");
      await expect(page.getByText("Sprache der Organisation", { exact: true }).first()).toBeVisible();
      await expect(page.getByText("Kanton", { exact: true })).toHaveCount(0);
      const rail = page.getByRole("navigation", { name: "Schritte der Einrichtung" });
      await expect(rail.getByRole("button", { name: /Organisation/ })).toHaveAttribute("aria-current", "step");
      await expect(page.getByRole("complementary", { name: "So sieht es aus" })).toContainText("Seitenleiste");
      await shot("step");

      // Willkommen: «Zurück» auf dem ersten Schritt
      await page.getByRole("button", { name: "Zurück", exact: true }).focus();
      await page.keyboard.press("Enter");
      await expect(page.getByRole("heading", { level: 1, name: /Richten wir .* ein/ })).toBeVisible();
      await expect(page.getByRole("button", { name: "Los geht's" })).toBeVisible();
      await shot("welcome");

      // ── Organisation: nur «Speichern und weiter» (kein eigener «Speichern»-Knopf), speichert die
      //    Stammdaten und schliesst den Schritt ab (Design-Sichtprüfung 1.12). Sprache der
      //    Organisation ändern, per Tastatur absenden, danach im finally zurücksetzen. ──
      const setupBefore: { steps: { key: string; status: string }[] } = await (await page.request.get("/api/setup")).json();
      profilBefore = setupBefore.steps.find((step) => step.key === "profil")?.status ?? null;
      await openStep(page, "profil", "Organisation");
      await expect(page.getByRole("button", { name: "Speichern", exact: true })).toHaveCount(0);
      await expect(page.getByText("Alles lässt sich später ändern.")).toBeVisible();
      const languageSelect = page.locator("label", { hasText: "Sprache der Organisation" }).locator("select");
      const languageBefore = await languageSelect.inputValue();
      const languageValues = await languageSelect.locator("option").evaluateAll((options) => options.map((option) => (option as HTMLOptionElement).value));
      const languageNew = languageValues.find((value) => value !== languageBefore)!;
      await languageSelect.selectOption(languageNew);
      const patchResponse = page.waitForResponse((response) => /\/api\/tenants\/[^/]+$/.test(new URL(response.url()).pathname) && response.request().method() === "PATCH");
      await page.getByRole("button", { name: /Speichern und weiter|Weiter/ }).focus();
      await page.keyboard.press("Enter");
      const patched = await patchResponse;
      expect(patched.ok()).toBe(true);
      const savedTenant: { name: string; default_language: string | null } = await patched.json();
      tenantRestore = {
        url: new URL(patched.url()).pathname,
        form: { name: savedTenant.name, default_language: languageBefore },
      };
      expect(savedTenant.default_language ?? "").toBe(languageNew);
      // Schritt danach erledigt - von Hand oder schon aus den Daten (z. B. Logo vorhanden, das
      // color-picker-logo.spec im selben Stack hochlädt; dann schickt «weiter» keinen Status)
      await expect
        .poll(async () => {
          const state: { steps: { key: string; status: string }[] } = await (await page.request.get("/api/setup")).json();
          return state.steps.find((step) => step.key === "profil")?.status;
        })
        .toBe("done");

      // ── Erscheinungsbild: Farbe per Tastatur, Vorschau Protokoll-PDF (nicht speichern: Demo-Brand
      //    bleibt für andere Specs unverändert) ──
      await openStep(page, "brand", "Erscheinungsbild");
      // Erst nach dem Laden des Erscheinungsbilds ist «weiter» aktiv
      await expect(page.locator("#setup-step-form button[type=submit]")).toBeEnabled();
      const bordeaux = page.getByRole("radio", { name: "Bordeaux" });
      await bordeaux.focus();
      await page.keyboard.press("Space");
      await expect(bordeaux).toBeChecked();
      await expect(page.getByRole("complementary", { name: "So sehen eure Dokumente aus" })).toContainText("Dokument aus dem Katalog");
      await page.getByRole("radio", { name: "Modern" }).focus();
      await page.keyboard.press("Space");
      await expect(page.getByRole("radio", { name: "Modern" })).toBeChecked();
      await shot("brand");

      // ── Termine: Import aus .xlsx im Assistenten (Termin danach wieder löschen) ──
      await openStep(page, "events", "Termine");
      await expect(page.getByRole("checkbox", { name: "Jahresprogramm aus Excel oder CSV" })).toBeChecked();
      // Spezialfelder der Termine (1.12): Verweis auf Einstellungen › Termine
      await expect(page.getByRole("link", { name: /Termine öffnen/ })).toHaveAttribute("href", "/tenant-settings/events");
      // Feiertage (1.13): nur, solange der Demo-Verein noch keine Feiertagsquelle hat (andere Specs)
      const holidayChoice = page.getByRole("checkbox", { name: "Feiertage und Schulferien" });
      await page.waitForLoadState("networkidle"); // Abfrage, ob schon eine Quelle besteht
      if ((await holidayChoice.isChecked()) && (await holidayChoice.isEnabled())) {
        const embedded = page.locator(".setup-holidays");
        await expect(embedded.getByRole("switch", { name: "Feiertage", exact: true })).toBeChecked({ timeout: 20_000 });
        const school = embedded.getByRole("switch", { name: "Schulferien", exact: true });
        await expect(school).not.toBeChecked();
        await expect(embedded.getByText("Regionen für Feiertage")).toBeVisible();
        await expect(embedded.getByText("Für Schulferien braucht es mindestens einen Kanton.")).toHaveCount(0);
      }
      await shot("events");
      await page.getByRole("button", { name: "Datei wählen", exact: true }).focus();
      await page.keyboard.press("Enter");
      const eventDialog = page.getByRole("dialog", { name: "Termine importieren (CSV/Excel)" });
      await expect(eventDialog).toBeVisible();
      const eventTitle = `Setup-Termin ${suffix}`;
      const eventsFile = buildXlsx([
        ["Startdatum", "Titel"],
        ["12.07.2031", eventTitle],
      ]);
      const eventChooser = page.waitForEvent("filechooser");
      await eventDialog.getByRole("button", { name: "Datei wählen", exact: true }).click();
      await (await eventChooser).setFiles({ name: "termine.xlsx", mimeType: "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet", buffer: eventsFile });
      const eventImport = eventDialog.getByRole("button", { name: "1 Termine importieren", exact: true });
      await expect(eventImport).toBeEnabled({ timeout: 20_000 });
      await eventImport.focus();
      const importResponse = page.waitForResponse((response) => response.url().endsWith("/api/events/import-csv") && response.request().method() === "POST");
      await page.keyboard.press("Enter");
      // Seit 1.19 (I1) mit Stapel: { batch_id, created_count, events }
      const importedEvents: { id: string; title: string }[] = (await (await importResponse).json()).events;
      createdEventIds.push(...importedEvents.map((event) => event.id));
      await expect(eventDialog).not.toBeVisible({ timeout: 20_000 });
      await expect(page.getByText(/1 Termin übernommen/)).toBeVisible();
      expect(importedEvents.map((event) => event.title)).toEqual([eventTitle]);

      // ── AVV: Vertrag ansehen (Annahme nur im Backend-Test, siehe oben) ──
      await openStep(page, "avv", "Vertrag & Datenschutz");
      await expect(page.getByText(/Auftragsbearbeitungsvertrag/).first()).toBeVisible();

      // ── Mitglieder aus .xlsx, Zuordnung vorgeschlagen, Import per Tastatur ──
      await openStep(page, "members", "Mitglieder");
      await expect(page.getByRole("radio", { name: /Aus einer Tabelle/ })).toBeChecked();
      const file = buildXlsx([
        ["Vorname", "Nachname", "E-Mail"],
        [`Sa${suffix}`, "Setup", `setup-a-${suffix}@example.invalid`],
        [`Sb${suffix}`, "Setup", ""],
      ]);
      await page.getByRole("button", { name: "Datei wählen und Spalten zuordnen" }).focus();
      await page.keyboard.press("Enter");
      const dialog = page.getByRole("dialog", { name: "Mitglieder importieren" });
      await expect(dialog).toBeVisible();
      await dialog.getByRole("button", { name: "Datei wählen", exact: true }).focus();
      const chooserPromise = page.waitForEvent("filechooser");
      await page.keyboard.press("Enter");
      const chooser = await chooserPromise;
      await chooser.setFiles({ name: "mitglieder.xlsx", mimeType: "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet", buffer: file });
      await expect(dialog.getByText("2 neu", { exact: true })).toBeVisible({ timeout: 20_000 });
      const importButton = dialog.getByRole("button", { name: "2 Einträge importieren", exact: true });
      await importButton.focus();
      await page.keyboard.press("Enter");
      await expect(dialog).not.toBeVisible({ timeout: 20_000 });
      await expect(page.getByText("2 Personen übernommen").first()).toBeVisible();
      const people: { id: string; display_name: string }[] = await (await page.request.get("/api/participants?limit=2000")).json();
      createdIds.push(...people.filter((person) => person.display_name.endsWith(" Setup") && person.display_name.includes(suffix)).map((person) => person.id));
      expect(createdIds).toHaveLength(2);

      // ── «Später fortsetzen»: Dialog, Escape schliesst ──
      await page.getByRole("button", { name: "Später fortsetzen" }).focus();
      await page.keyboard.press("Enter");
      const later = page.getByRole("dialog", { name: "Später fortsetzen" });
      await expect(later).toBeVisible();
      await expect(later.getByRole("link", { name: "Zur Startseite" })).toBeVisible();
      await page.keyboard.press("Escape");
      await expect(later).not.toBeVisible();

      // ── Überspringen (letzter Schritt «Benachrichtigungen») führt zum Abschluss ──
      const state: { steps: { key: string; status: string }[] } = await (await page.request.get("/api/setup")).json();
      notifyBefore = state.steps.find((step) => step.key === "notify")?.status ?? null;
      await openStep(page, "notify", "Benachrichtigungen");
      if (notifyBefore === "open") {
        await page.getByRole("button", { name: "Überspringen", exact: true }).focus();
        await page.keyboard.press("Enter");
      } else {
        await page.getByRole("button", { name: "Weiter", exact: true }).focus();
        await page.keyboard.press("Enter");
      }
      await expect(page.getByRole("heading", { level: 1, name: /Geschafft!|Gut gemacht/ })).toBeVisible({ timeout: 20_000 });
      await expect(page.getByRole("link", { name: "Zur Startseite" })).toBeFocused();
      await shot("done");
    } finally {
      for (const id of createdIds) await page.request.delete(`/api/participants/${id}`);
      for (const id of createdEventIds) await page.request.delete(`/api/events/${id}`);
      if (notifyBefore === "open") await page.request.put("/api/setup/steps/notify", { data: { status: "open" } });
      if (tenantRestore) {
        const restored = await page.request.patch(tenantRestore.url, { multipart: tenantRestore.form });
        expect(restored.ok(), await restored.text()).toBe(true);
      }
      if (profilBefore && profilBefore !== "done") await page.request.put("/api/setup/steps/profil", { data: { status: profilBefore } });
      await context.close();
    }
  });

  test(`Assistent auf dem Handy (${theme}, 390)`, async ({ browser, tenant }) => {
    const context = await browser.newContext({ colorScheme: theme, viewport: { width: 390, height: 844 }, isMobile: true, hasTouch: true, storageState: tenant.accounts.admin!.authFile });
    const page = await context.newPage();
    try {
      await page.goto("/setup?step=members");
      await expect(page.getByRole("heading", { level: 1, name: "Mitglieder", exact: true })).toBeVisible();
      await expect(page.getByText("Am Computer einfacher")).toBeVisible();
      await expect(page.getByRole("link", { name: "Einrichtung schliessen" })).toHaveAttribute("href", "/");
      await page.screenshot({ path: `test-results/setup-wizard-mobile-${theme}-390.png`, fullPage: true });
      await page.getByRole("button", { name: "Link an meine E-Mail" }).click();
      await expect(page.getByText("Link verschickt. Öffne ihn am Computer.")).toBeVisible();
      await page.getByRole("button", { name: "Ein paar von Hand" }).click();
      await expect(page.getByRole("radio", { name: /Von Hand/ })).toBeVisible();

      // «Kalender verbinden» als Bottom-Sheet
      await page.goto("/setup?step=mobile");
      await expect(page.getByRole("heading", { level: 1, name: "Kalender aufs Handy", exact: true })).toBeVisible();
      await page.getByRole("button", { name: "Kalender verbinden" }).click();
      const sheet = page.getByRole("dialog", { name: "Kalender verbinden" });
      await expect(sheet).toBeVisible();
      await expect(sheet.getByRole("link", { name: /Abo-Link kopieren/ })).toBeVisible();
      await page.screenshot({ path: `test-results/setup-wizard-sheet-${theme}-390.png`, fullPage: false });
      await page.keyboard.press("Escape");
      await expect(sheet).not.toBeVisible();

      await page.goto("/setup?step=profil");
      await expect(page.getByRole("heading", { level: 1, name: "Organisation", exact: true })).toBeVisible();
      await page.screenshot({ path: `test-results/setup-wizard-step-${theme}-390.png`, fullPage: true });
    } finally {
      await context.close();
    }
  });
}

// Überlauf-Messung (1.13.1, PR 247 auf 1.13 abgeglichen): Organisation und Erscheinungsbild mit allen
// aufgeklappten Unterabschnitten (Logos, Schriften, Fusszeile, Briefpapier) dürfen bei keiner Breite
// über die Schritt-Karte bzw. das Fenster hinausragen. Nur lesen, nichts speichern.
const OVERFLOW_WIDTHS = [1440, 1100, 901, 900, 640, 390, 320] as const;

async function overflowOffenders(page: Page) {
  return page.evaluate(() => {
    const step = document.querySelector(".setup-step");
    if (!step) return ["keine .setup-step"];
    const limit = step.getBoundingClientRect().right + 1;
    const offenders: string[] = [];
    if (document.documentElement.scrollWidth > window.innerWidth) offenders.push(`Seite ${document.documentElement.scrollWidth} > ${window.innerWidth}`);
    for (const element of step.querySelectorAll<HTMLElement>("*")) {
      const box = element.getBoundingClientRect();
      if (box.width === 0 || box.height === 0) continue;
      // Inhalte in eigenen Scroll-Rahmen (Tabellen) zählen nicht
      if (element.closest(".table-shell, .table-scroll")) continue;
      if (box.right > limit) offenders.push(`${element.tagName.toLowerCase()}.${[...element.classList].join(".")} rechts ${Math.round(box.right)} > ${Math.round(limit)}`);
    }
    return offenders.slice(0, 10);
  });
}

test("Organisation und Erscheinungsbild ohne Überlauf (1440 bis 320 px)", async ({ browser, tenant }) => {
  test.setTimeout(240_000);
  for (const width of OVERFLOW_WIDTHS) {
    const mobile = width <= 640;
    const context = await browser.newContext({ viewport: { width, height: 900 }, isMobile: mobile, hasTouch: mobile, storageState: tenant.accounts.admin!.authFile });
    const page = await context.newPage();
    try {
      await page.goto("/setup?step=profil");
      await expect(page.getByRole("heading", { level: 1, name: "Organisation", exact: true })).toBeVisible();
      await page.waitForLoadState("networkidle");
      expect.soft(await overflowOffenders(page), `Organisation bei ${width} px`).toEqual([]);

      await page.goto("/setup?step=brand");
      await expect(page.getByRole("heading", { level: 1, name: "Erscheinungsbild", exact: true })).toBeVisible();
      await expect(page.locator("#setup-step-form button[type=submit]")).toBeEnabled({ timeout: 20_000 });
      const sections = page.locator("details.setup-brand-details");
      await expect(sections.first()).toBeVisible({ timeout: 20_000 });
      for (const summary of await sections.locator("summary").all()) {
        await summary.focus();
        await page.keyboard.press("Enter");
      }
      await expect(page.locator("details.setup-brand-details:not([open])")).toHaveCount(0);
      await page.waitForLoadState("networkidle");
      expect.soft(await overflowOffenders(page), `Erscheinungsbild bei ${width} px`).toEqual([]);
      if (width === 1440 || width === 390 || width === 1100 || width === 320) {
        for (const theme of ["light", "dark"] as const) {
          await page.evaluate((value) => document.documentElement.setAttribute("data-theme", value), theme);
          await page.waitForTimeout(150);
          await page.screenshot({ path: `test-results/setup-wizard-brand-open-${theme}-${width}.png`, fullPage: true });
        }
      }
    } finally {
      await context.close();
    }
  }
});

// Befund 1.15: Die im Schritt «Erscheinungsbild» gewählte Farbe aus dem Logo muss im
// Standard-Erscheinungsbild ankommen (API und Document Studio › Erscheinungsbild).
const LOGO_PURPLE = "#6B2D8F"; // design-ok: Testlogo, kein Vorgabe-Chip (Daten)

test("Logofarbe aus dem Assistenten kommt im Standard-Erscheinungsbild an", async ({ browser, tenant }) => {
  test.setTimeout(120_000);
  const context = await browser.newContext({ viewport: { width: 1440, height: 1000 }, storageState: tenant.accounts.admin!.authFile });
  const page = await context.newPage();
  try {
    await page.goto("/setup?step=brand");
    const logo = await page.evaluate((purple) => {
      const canvas = document.createElement("canvas");
      canvas.width = 160;
      canvas.height = 80;
      const context2d = canvas.getContext("2d")!;
      context2d.fillStyle = "#FFFFFF"; // design-ok: Testlogo (Daten)
      context2d.fillRect(0, 0, 160, 80);
      context2d.fillStyle = purple;
      context2d.fillRect(8, 8, 144, 64);
      return canvas.toDataURL("image/png");
    }, LOGO_PURPLE);
    const uploaded = await page.request.patch(`/api/tenants/${tenant.id}`, {
      multipart: { profile_image: { name: "logo.png", mimeType: "image/png", buffer: Buffer.from(logo.split(",")[1], "base64") } },
    });
    expect(uploaded.ok(), await uploaded.text()).toBe(true);

    await openStep(page, "brand", "Erscheinungsbild");
    await expect(page.locator("#setup-step-form button[type=submit]")).toBeEnabled();
    const chip = page.getByRole("group", { name: "Aus eurem Logo" }).getByRole("radio", { name: `Logofarbe ${LOGO_PURPLE}`, exact: true });
    await chip.focus();
    await page.keyboard.press("Space");
    await expect(chip).toBeChecked();
    // «Erscheinungsbild öffnen» (neuer Tab) speichert die ungespeicherte Wahl zuerst; der Tab zeigt sie
    const saved = page.waitForResponse((response) => /\/api\/document-brands\/[^/]+$/.test(new URL(response.url()).pathname) && response.request().method() === "PATCH");
    const [studio] = await Promise.all([context.waitForEvent("page"), page.getByRole("link", { name: /Erscheinungsbild öffnen/ }).click()]);
    expect((await saved).ok()).toBe(true);
    await expect(studio.getByRole("button", { name: "Hauptfarbe" })).toHaveAttribute("title", LOGO_PURPLE, { timeout: 30_000 });
    await studio.close();

    const brands: { is_default: boolean; archived: boolean; tokens: { colors: { primary: string; heading: string } } }[] = await (await page.request.get("/api/document-brands")).json();
    const standard = brands.find((brand) => brand.is_default && !brand.archived)!;
    expect(standard.tokens.colors.primary.toUpperCase()).toBe(LOGO_PURPLE);
    expect(standard.tokens.colors.heading.toUpperCase()).toBe(LOGO_PURPLE);

    // «Weiter» speichert eine danach geänderte Wahl ebenfalls ins Standard-Erscheinungsbild
    const forest = page.getByRole("radio", { name: "Waldgrün" });
    await forest.focus();
    await page.keyboard.press("Space");
    const savedAgain = page.waitForResponse((response) => /\/api\/document-brands\/[^/]+$/.test(new URL(response.url()).pathname) && response.request().method() === "PATCH");
    await page.locator("#setup-step-form button[type=submit]").focus();
    await page.keyboard.press("Enter");
    expect((await savedAgain).ok()).toBe(true);
    const after: typeof brands = await (await page.request.get("/api/document-brands")).json();
    expect(after.find((brand) => brand.is_default && !brand.archived)!.tokens.colors.primary.toUpperCase()).toBe("#2E6B45"); // design-ok: Vorgabe «Waldgrün» (Daten)
  } finally {
    await context.close();
  }
});
