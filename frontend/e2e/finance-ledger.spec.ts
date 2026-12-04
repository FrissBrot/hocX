import { test, expect, request as playwrightRequest, APIRequestContext, Page, TestInfo } from "@playwright/test";
import { authFiles } from "./auth";

// Finanz-Fundament 1.13: Kategorie beim Erfassen, Geschäftsjahr abschliessen (Tastatur), Storno mit
// Begründung, Wiedereröffnen mit «Abgeschlossene Daten ändern». Admin hat alle Rechte.
// Abgeschlossene Jahre gelten für die ganze Organisation: die Spec öffnet am Ende alles wieder, was sie
// geschlossen hat (neuestes zuerst).

test.use({ storageState: authFiles.admin });

const suffix = `${Date.now()}`;
const accountName = `E2E Hauptbuch ${suffix}`;
const oldDescription = `E2E Vorjahr ${suffix}`;
const lastYear = new Date().getFullYear() - 1;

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
        await api.post(`/api/finance/fiscal-years/${year.id}/reopen`, { data: { reason: "E2E aufräumen" } }).catch(() => {});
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
    await page.getByRole("button", { name: "Hinzufügen" }).click();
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

    // 3) Buchung im abgeschlossenen Jahr: kein Bearbeiten, nur Storno mit Begründung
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
});
