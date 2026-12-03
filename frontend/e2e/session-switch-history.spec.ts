import { expect, test } from "@playwright/test";
import fs from "node:fs/promises";

// Nachtlauf 2026-12-03 (auth-session / mandantentrennung, Verdacht 1): Abmelden und Anmelden im
// selben Tab. Konto A (Mandant 1) sieht Personen, meldet sich ab, Konto B (zweiter Mandant) meldet
// sich an. «Zurück» darf keine Seite von A wieder zeigen - weder aus dem Router-Cache von Next noch
// aus Zwischenspeichern im Tab. Anmelden und Abmelden laden die Seite deshalb vollständig neu.

const tenantTwoEmail = "reader-regional@hocx.local";
const tenantTwoPasswordFile = "e2e/.auth/tenant-two-password";

test("Kontowechsel im selben Tab: Zurück zeigt keine Seite des vorherigen Kontos", async ({ browser }) => {
  test.setTimeout(180_000);
  const context = await browser.newContext({ storageState: { cookies: [], origins: [] } });
  const page = await context.newPage();
  // Eigene Sitzung von A (nicht die gespeicherte der übrigen Specs: Abmelden beendet sie)
  const login = await context.request.post("/api/auth/login", {
    data: { email: process.env.E2E_WRITER_EMAIL ?? "writer@hocx.local", password: process.env.E2E_USER_PASSWORD ?? "ChangeMe123!" },
  });
  expect(login.ok()).toBeTruthy();

  await page.goto("/participants");
  // Merkmal von Mandant A: Login-Adresse eines anderen Kontos von A in der Mitgliederliste
  const marker = "admin@hocx.local";
  await expect(page.getByRole("main").getByText(marker)).toBeVisible({ timeout: 60_000 });
  // Weiter per Klick (Soft-Navigation, neuer Verlaufseintrag): /participants bleibt im Verlauf,
  // Abmelden und Anmelden ersetzen danach nur den Eintrag von /my-tasks
  await page.locator('aside a[href="/my-tasks"], nav a[href="/my-tasks"]').first().click();
  await expect(page).toHaveURL(/\/my-tasks$/, { timeout: 30_000 });
  // Markierung im Dokument: bleibt sie stehen, lief alles ohne Neuladen (Soft-Navigation)
  await page.evaluate(() => ((window as unknown as { __accountA?: boolean }).__accountA = true));

  // Abmelden über das Konto-Menü
  const locale = (await context.cookies()).find((cookie) => cookie.name === "hocx_locale")?.value ?? "de";
  const nav = JSON.parse(await fs.readFile(`messages/${locale}/nav.json`, "utf8"));
  await page.locator(".identity-button").click();
  await page.getByRole("menuitem", { name: nav.logout }).click();
  await expect(page).toHaveURL(/\/login/, { timeout: 30_000 });

  // B meldet sich im selben Tab an (Leser des zweiten Mandanten, ohne MFA-Pflicht)
  const password = (await fs.readFile(tenantTwoPasswordFile, "utf-8")).trim();
  await page.locator('input[type="email"]').fill(tenantTwoEmail);
  await page.locator('input[autocomplete="current-password"]').fill(password);
  await page.locator('button[type="submit"].signin-primary').first().click();
  await expect(page).not.toHaveURL(/\/login/, { timeout: 60_000 });
  await page.waitForLoadState("networkidle");
  const softNavigation = await page.evaluate(() => (window as unknown as { __accountA?: boolean }).__accountA === true);
  test.info().annotations.push({ type: "navigation", description: softNavigation ? "soft (ohne Neuladen)" : "hart (neu geladen)" });
  console.log(`[kontowechsel] Anmeldung von B: ${softNavigation ? "soft (ohne Neuladen)" : "hart (neu geladen)"}`);
  const session = await (await context.request.get("/api/auth/session")).json();
  expect(session.user?.email ?? tenantTwoEmail).toBe(tenantTwoEmail);

  // Zurück durch den Verlauf: keine Seite und kein Link von A
  for (let step = 0; step < 3; step++) {
    await page.goBack({ waitUntil: "commit" }).catch(() => null);
    await page.waitForTimeout(1_500);
    await page.waitForLoadState("domcontentloaded");
    // Sichtbarer Text (page.content() enthielte auch die RSC-Nutzlast des ersten Dokuments)
    const html = await page.locator("body").innerText().catch(() => "");
    test.info().annotations.push({ type: `zurück ${step + 1}`, description: page.url() });
    console.log(`[kontowechsel] zurück ${step + 1}: ${page.url()} enthält A: ${html.includes(marker)}`);
    expect(html, `Schritt ${step + 1} (${page.url()}) zeigt Daten von Konto A`).not.toContain(marker);
  }
  await context.close();
});
