import { test, expect, request as playwrightRequest, APIRequestContext, Page, TestInfo } from "@playwright/test";
import { authFiles } from "./auth";
import { confirmTenantStepUp, withTenantStepUp } from "./step-up";

// Finanz-Fundament 1.13: Kategorie beim Erfassen, Geschäftsjahr abschliessen (Tastatur), Storno mit
// Begründung, Wiedereröffnen mit «Abgeschlossene Daten ändern». Admin hat alle Rechte.
// Abgeschlossene Jahre gelten für die ganze Organisation: die Spec öffnet am Ende alles wieder, was sie
// geschlossen hat (neuestes zuerst).

test.use({ storageState: authFiles.admin });

const suffix = `${Date.now()}`;
const accountName = `E2E Hauptbuch ${suffix}`;
const oldDescription = `E2E Vorjahr ${suffix}`;
const lastYear = new Date().getFullYear() - 1;
const adminEmail = process.env.E2E_USER_EMAIL ?? "admin@hocx.local";

async function json(api: APIRequestContext, method: "get" | "post" | "patch", path: string, data?: unknown) {
  const response = method === "get" ? await api.get(path) : await api[method](path, { data });
  expect(response.ok(), `${method.toUpperCase()} ${path}: ${await response.text()}`).toBeTruthy();
  return response.json();
}

async function screenshots(page: Page, testInfo: TestInfo, name: string) {
  await page.screenshot({ path: testInfo.outputPath(`${name}-1440.png`), fullPage: true });
  await page.evaluate(() => { document.documentElement.dataset.theme = "dark"; });
  await page.screenshot({ path: testInfo.outputPath(`${name}-1440-dark.png`), fullPage: true });
  await page.setViewportSize({ width: 390, height: 844 });
  await page.screenshot({ path: testInfo.outputPath(`${name}-390-dark.png`), fullPage: true });
  await page.evaluate(() => { document.documentElement.dataset.theme = "light"; });
  await page.screenshot({ path: testInfo.outputPath(`${name}-390.png`), fullPage: true });
  await page.setViewportSize({ width: 1440, height: 1000 });
}

type Year = { id: string; label: string; start_date: string; end_date: string; status: string; can_close: boolean };
const oldDate = `${lastYear}-06-15`;

test.describe("Finanzen: Hauptbuch, Jahresabschluss, Storno", () => {
  let api: APIRequestContext;
  let accountId = "";
  let target: Year;
  const closedByUs: string[] = [];

  test.beforeAll(async () => {
    api = await playwrightRequest.newContext({ baseURL: process.env.PLAYWRIGHT_BASE_URL, storageState: authFiles.admin });
    accountId = (await json(api, "post", "/api/finance/accounts", { name: accountName, description: null })).id;
    await json(api, "post", `/api/finance/accounts/${accountId}/transactions`, {
      amount: -45.5, description: oldDescription, transaction_date: oldDate,
    });
    // Geschäftsjahr der Vorjahres-Buchung (folgt dem Hauptzyklus, nicht zwingend dem Kalenderjahr)
    const years: Year[] = await json(api, "get", "/api/finance/fiscal-years");
    target = years.find((year) => year.start_date <= oldDate && oldDate <= year.end_date)!;
    expect(target, "Geschäftsjahr der Vorjahres-Buchung").toBeTruthy();
    // Ältere offene Jahre (aus anderen Testdaten) zuerst abschliessen, damit es abschliessbar ist
    for (const year of [...years].sort((a, b) => a.start_date.localeCompare(b.start_date))) {
      if (year.start_date >= target.start_date || year.status === "closed") continue;
      await json(api, "post", `/api/finance/fiscal-years/${year.id}/close`);
      closedByUs.push(year.id);
    }
  });

  test.afterAll(async () => {
    const years: Year[] = await (await api.get("/api/finance/fiscal-years")).json().catch(() => []);
    const ours = new Set(closedByUs);
    for (const year of [...years].sort((a, b) => b.start_date.localeCompare(a.start_date))) {
      if (year.status === "closed" && (ours.has(year.id) || year.id === target?.id)) {
        // Wiedereröffnen verlangt eine frische Bestätigung (1.17, P4-O1)
        await withTenantStepUp(api, adminEmail, () => api.post(`/api/finance/fiscal-years/${year.id}/reopen`, { data: { reason: "E2E aufräumen" } }))
          .catch(() => {});
      }
    }
    await api.dispose();
  });

  test("Kategorie wählen, Vorjahr abschliessen, stornieren und wiedereröffnen", async ({ page }, testInfo) => {
    await page.setViewportSize({ width: 1440, height: 1000 });

    // 1) Buchung mit Kategorie erfassen
    await page.goto("/finances", { timeout: 30_000 });
    await page.getByRole("button", { name: new RegExp(accountName) }).click();
    await page.getByRole("button", { name: "+ Buchung" }).click();
    await page.getByRole("tab", { name: "Ausgabe" }).click();
    await page.getByRole("textbox", { name: /Betrag/ }).fill("12.30");
    await page.getByRole("textbox", { name: "Beschreibung" }).fill(`E2E Material ${suffix}`);
    await page.getByRole("button", { name: /Kategorie|Ohne Kategorie/ }).first().click();
    await page.getByRole("option", { name: "Material" }).click();
    await page.getByRole("button", { name: "Hinzufügen", exact: true }).click();
    await expect(page.getByText(`E2E Material ${suffix}`)).toBeVisible();
    await expect(page.locator(".finance-tx-category", { hasText: "Material" }).first()).toBeVisible();

    // 2) Vorjahr per Tastatur abschliessen (Tab bis zum Knopf, Enter, Rückfrage mit Enter bestätigen)
    await page.goto("/finances/years");
    await expect(page.getByRole("tab", { name: "Jahre" })).toHaveAttribute("aria-selected", "true");
    const row = page.getByRole("row").filter({ has: page.getByRole("button", { name: target.label, exact: true }) });
    const closeButton = row.getByRole("button", { name: "Abschliessen" });
    await closeButton.focus();
    await expect(closeButton).toBeFocused();
    await page.keyboard.press("Enter");
    await page.getByRole("alertdialog").getByRole("button", { name: "Abschliessen" }).press("Enter");
    await expect(row.getByText("Abgeschlossen")).toBeVisible();
    await screenshots(page, testInfo, "finance-years");

    // 3) Buchung im abgeschlossenen Jahr: kein Bearbeiten, nur Storno mit Begründung. Storno und
    // Wiedereröffnen verlangen eine frische Bestätigung (1.17): vorab bestätigen, damit der Ablauf
    // nicht von der Laufzeit der Suite abhängt (der Dialog selbst ist in security-113 geprüft)
    await confirmTenantStepUp(page.request, adminEmail);
    await page.goto("/finances");
    await page.getByRole("button", { name: new RegExp(accountName) }).click();
    const oldRow = page.getByRole("row", { name: new RegExp(oldDescription) });
    await expect(oldRow.getByRole("button", { name: "Bearbeiten" })).toHaveCount(0);
    await oldRow.getByRole("button", { name: `Buchung «${oldDescription}» stornieren` }).click();
    const dialog = page.getByRole("dialog");
    await dialog.getByRole("textbox", { name: /^Begründung/ }).fill("Doppelt erfasst (E2E)");
    await dialog.getByRole("button", { name: "Stornieren" }).click();
    await expect(page.getByText("Storno: Doppelt erfasst (E2E)")).toBeVisible();
    await expect(page.getByText("storniert").first()).toBeVisible();
    await screenshots(page, testInfo, "finance-storno");

    // 4) Wiedereröffnen mit Begründung (Admin hat «Abgeschlossene Daten ändern»)
    await page.goto("/finances/years");
    await page.getByRole("button", { name: `Aktionen für ${target.label}` }).click();
    await page.getByRole("menuitem", { name: "Wiedereröffnen" }).click();
    const reopen = page.getByRole("dialog");
    await expect(reopen.getByRole("button", { name: "Wiedereröffnen" })).toBeDisabled();
    await reopen.getByRole("textbox", { name: /^Begründung/ }).fill("Beleg nachgereicht (E2E)");
    await reopen.getByRole("button", { name: "Wiedereröffnen" }).click();
    await expect(page.getByText(/Wiedereröffnet: Beleg nachgereicht/)).toBeVisible();
  });

  test("Fremdwährung separat, eingefrorene Kategorienamen, Geschäftsjahr-Auswahl, Brotkrumen", async ({ page }, testInfo) => {
    await page.setViewportSize({ width: 1440, height: 1000 });
    // Fremdwährungskonto mit einer Einnahme im laufenden Jahr
    const eur = await json(api, "post", "/api/finance/accounts", { name: `E2E Lager EUR ${suffix}`, currency_label: "EUR", description: null });
    expect(eur.currency_label).toBe("EUR");
    expect(eur.is_foreign_currency).toBe(true);
    // Bussen nur in der Organisationswährung: Fremdwährungskonto als Bussen-Konto abgelehnt
    const tariffBefore = await json(api, "get", "/api/fines/tariff");
    const rejected = await api.put("/api/fines/tariff", { data: { account_id: eur.id, amount_late: 5, amount_absent: 5 } });
    expect(rejected.status()).toBe(422);
    expect((await rejected.json()).detail.code).toBe("foreign_currency_account");
    expect((await json(api, "get", "/api/fines/tariff")).account_id).toBe(tariffBefore.account_id);
    const today = new Date().toISOString().slice(0, 10);
    await json(api, "post", `/api/finance/accounts/${eur.id}/transactions`, { amount: 20, description: `E2E EUR ${suffix}`, transaction_date: today });
    // Eigene Kategorie im Vorjahr verwenden, Jahr abschliessen, danach umbenennen
    const categoryName = `E2E Kat ${suffix}`;
    const category = await json(api, "post", "/api/finance/categories", { name: categoryName, kind: "expense", number: null });
    await json(api, "post", `/api/finance/accounts/${accountId}/transactions`, {
      amount: -7, description: `E2E Kat-Buchung ${suffix}`, transaction_date: oldDate, category_id: category.id,
    });
    const years: Year[] = await json(api, "get", "/api/finance/fiscal-years");
    if (years.find((year) => year.id === target.id)?.status !== "closed") {
      await json(api, "post", `/api/finance/fiscal-years/${target.id}/close`);
    }
    await json(api, "patch", `/api/finance/categories/${category.id}`, { name: `${categoryName} neu` });

    await page.goto("/finances/years");
    await expect(page.locator(".topbar-breadcrumb-page")).toHaveText("Jahre");
    // Laufendes Jahr: Abschnitt für EUR mit eigener Summe
    await expect(page.getByRole("heading", { name: "Konten in EUR" })).toBeVisible();
    // Abgeschlossenes Vorjahr: Name wie beim Abschluss (Tastatur: Jahr-Knopf fokussieren, Enter)
    const yearButton = page.getByRole("button", { name: target.label, exact: true });
    await yearButton.focus();
    await page.keyboard.press("Enter");
    await expect(page.getByText(/wie beim Abschluss/)).toBeVisible();
    // Auswertung zeigt den Namen beim Abschluss; die Kategorienliste darunter den aktuellen
    const report = page.locator(".finance-year-report");
    await expect(report.getByRole("cell", { name: new RegExp(`^${categoryName}$`) })).toBeVisible();
    await expect(report.getByRole("cell", { name: `${categoryName} neu` })).toHaveCount(0);
    await expect(page.locator(".finance-categories").getByRole("cell", { name: `${categoryName} neu`, exact: true })).toBeVisible();
    await screenshots(page, testInfo, "finance-years-foreign");

    // Auswahl über der Buchungsliste nach Geschäftsjahr
    await page.goto("/finances");
    await page.getByRole("button", { name: new RegExp(accountName) }).click();
    const chips = page.getByRole("group", { name: "Zeitraum" });
    await chips.getByRole("tab", { name: target.label, exact: true }).click();
    await expect(page.getByText(`E2E Kat-Buchung ${suffix}`)).toBeVisible();
    await expect(page.getByText(`E2E Material ${suffix}`)).toHaveCount(0);
  });
});
