import { expect, test, type Page } from "@playwright/test";

import { buildXlsx } from "./xlsx-fixture";

// Einrichtungs-Assistent (hocX 1.11, app/setup): Organisation mit Vereinssprache und Kanton, AVV,
// Mitglieder aus einer zur Laufzeit erzeugten .xlsx mit Spaltenzuordnung, Überspringen, «Später
// fortsetzen», Willkommen und Abschluss - per Tastatur. Mobil (390 px): «Link an meine E-Mail».
//
// Läuft im Demo-Verein (Modus «card»): der Assistent ist dort über /setup erreichbar, ohne dass
// die Startseite umleitet oder die AVV-Sperre andere Specs trifft. Den AVV nimmt die Spec nicht an
// (bliebe für alle Specs bestehen); Annahme mit Step-up prüft backend/tests/test_setup_api.py.
// Screenshots Light/Dark bei 1440 und 390 px unter test-results/setup-wizard-*.png.

const THEMES = ["light", "dark"] as const;

async function openStep(page: Page, key: string, title: string) {
  await page.goto(`/setup?step=${key}`);
  const heading = page.getByRole("heading", { level: 1, name: title, exact: true });
  await expect(heading).toBeVisible();
  // Der Titel bekommt nach dem Schrittwechsel den Fokus (Screenreader)
  await expect(heading).toBeFocused();
}

test.describe.configure({ mode: "serial" });

for (const theme of THEMES) {
  test(`Assistent am Computer per Tastatur (${theme})`, async ({ browser }) => {
    test.setTimeout(120_000);
    const context = await browser.newContext({ colorScheme: theme, viewport: { width: 1440, height: 1000 }, storageState: "e2e/.auth/admin.json" });
    const page = await context.newPage();
    const shot = (name: string) => page.screenshot({ path: `test-results/setup-wizard-${name}-${theme}-1440.png`, fullPage: true });
    const createdIds: string[] = [];
    const suffix = `${Date.now()}${theme}`;
    let notifyBefore: string | null = null;
    try {
      // ── Organisation: Vereinssprache und Kanton im Profilformular ──
      await openStep(page, "profil", "Organisation");
      await expect(page.getByText("Vereinssprache", { exact: true }).first()).toBeVisible();
      await expect(page.getByText("Kanton", { exact: true }).first()).toBeVisible();
      const rail = page.getByRole("navigation", { name: "Schritte der Einrichtung" });
      await expect(rail.getByRole("button", { name: /Organisation/ })).toHaveAttribute("aria-current", "step");
      await shot("step");

      // Willkommen: «Zurück» auf dem ersten Schritt
      await page.getByRole("button", { name: "Zurück", exact: true }).focus();
      await page.keyboard.press("Enter");
      await expect(page.getByRole("heading", { level: 1, name: /Richten wir .* ein/ })).toBeVisible();
      await expect(page.getByRole("button", { name: "Los geht's" })).toBeVisible();
      await shot("welcome");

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
      if (notifyBefore === "open") await page.request.put("/api/setup/steps/notify", { data: { status: "open" } });
      await context.close();
    }
  });

  test(`Assistent auf dem Handy (${theme}, 390)`, async ({ browser }) => {
    const context = await browser.newContext({ colorScheme: theme, viewport: { width: 390, height: 844 }, isMobile: true, hasTouch: true, storageState: "e2e/.auth/admin.json" });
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

      await page.goto("/setup?step=profil");
      await expect(page.getByRole("heading", { level: 1, name: "Organisation", exact: true })).toBeVisible();
      await page.screenshot({ path: `test-results/setup-wizard-step-${theme}-390.png`, fullPage: true });
    } finally {
      await context.close();
    }
  });
}
