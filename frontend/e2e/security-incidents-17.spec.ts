import { mkdirSync } from "node:fs";
import { randomBytes } from "node:crypto";
import AxeBuilder from "@axe-core/playwright";
import { test, expect, request, type APIRequestContext, type Page } from "@playwright/test";
import { authFiles } from "./auth";

// Sicherheitsbereich 1.6: Vorfälle (Bündelung, Übernehmen, Status, Notiz) und Lagebild. Ab 1.12 öffnet
// der Vorfall als Popup und seine Bearbeitung (Status, Zuständig, Notizen) braucht keinen Passkey mehr;
// Netz sperren weiterhin schon (hier nur die Ablehnung ohne Bestätigung geprüft).
const baseURL = process.env.PLAYWRIGHT_BASE_URL ?? "http://127.0.0.1:13000";
const origin = new URL(baseURL).origin;
// Screenshots hell/dunkel bei 1440 und 390 px (test-results ist nicht eingecheckt)
const SHOTS = "test-results/secadm-17";
const SHOTS_112 = "test-results/secadm-112";

type IncidentRow = { id: number; rule: string; status: string; key: string };

/** Password Spraying aus dem Netz des Testrunners: Fehlversuche auf verschiedene, unbekannte Adressen. */
async function spray(count: number) {
  const anonymous = await request.newContext({ baseURL, extraHTTPHeaders: { Origin: origin } });
  for (let index = 0; index < count; index += 1) {
    await anonymous.post("/api/auth/login", { data: { email: `spray-${randomBytes(5).toString("hex")}@example.invalid`, password: "falsch-falsch" } });
  }
  await anonymous.dispose();
}

async function waitForIncident(api: APIRequestContext, rule: string): Promise<IncidentRow> {
  let found: IncidentRow | undefined;
  // Der Systemmonitor läuft alle 30 s und bündelt die Regel zu einem Vorfall
  await expect
    .poll(async () => {
      const body = (await (await api.get("/api/admin/auth-security/incidents?status=open&limit=100")).json()) as { items: IncidentRow[] };
      found = body.items.find((item) => item.rule === rule);
      return Boolean(found);
    }, { timeout: 150_000, intervals: [5_000] })
    .toBe(true);
  return found!;
}

/** Seite nicht breiter als das Fenster; bei einem Fund die Elemente nennen, die über den Rand ragen. */
async function expectNoHorizontalOverflow(page: Page, width: number) {
  const culprits = await page.evaluate((limit) => {
    if (document.documentElement.scrollWidth <= limit + 1) return [];
    return Array.from(document.querySelectorAll<HTMLElement>("body *"))
      .filter((element) => element.getBoundingClientRect().right > limit + 1 && !element.closest(".table-shell"))
      .slice(0, 12)
      .map((element) => `${element.tagName.toLowerCase()}.${element.className.toString().split(" ").join(".")} right=${Math.round(element.getBoundingClientRect().right)}`);
  }, width);
  expect(culprits, `Seite breiter als ${width} px`).toEqual([]);
  expect(await page.evaluate(() => document.documentElement.scrollWidth)).toBeLessThanOrEqual(width + 1);
}

async function noOverflowOrOverlap(page: Page) {
  expect(await page.evaluate(() => document.documentElement.scrollWidth)).toBeLessThanOrEqual(391);
  const overlaps = await page.evaluate(() => {
    const found: string[] = [];
    for (const list of Array.from(document.querySelectorAll('[role="tablist"]'))) {
      const boxes = Array.from(list.querySelectorAll('[role="tab"]')).map((tab) => {
        const range = document.createRange();
        range.selectNodeContents(tab);
        return { label: (tab.textContent ?? "").trim(), rect: range.getBoundingClientRect() };
      }).filter((item) => item.rect.width > 0 && item.rect.height > 0);
      for (let i = 0; i < boxes.length; i += 1) {
        for (let j = i + 1; j < boxes.length; j += 1) {
          const a = boxes[i].rect;
          const b = boxes[j].rect;
          if (a.left < b.right - 1 && b.left < a.right - 1 && a.top < b.bottom - 1 && b.top < a.bottom - 1) found.push(`${boxes[i].label} / ${boxes[j].label}`);
        }
      }
    }
    return found;
  });
  expect(overlaps).toEqual([]);
}

async function axe(page: Page) {
  const result = await new AxeBuilder({ page }).withTags(["wcag2a", "wcag2aa", "wcag21a", "wcag21aa"]).disableRules(["scrollable-region-focusable"]).analyze();
  expect(result.violations.map((violation) => `${violation.id}: ${violation.nodes.slice(0, 3).map((node) => node.target.join(" ")).join(" | ")}`)).toEqual([]);
}

test.describe("Sicherheitsbereich 1.6: Vorfälle und Lagebild", () => {
  test.use({ storageState: authFiles.platformAdmin });
  test.describe.configure({ mode: "serial" });
  test.setTimeout(360_000);

  // 1.12 (Design «hocX Incident Popup»): der Vorfall öffnet als Popup über der Liste - per Zeilenklick
  // oder Enter auf der Nummer, Deep-Link ?incident= öffnet es direkt, Escape/✕ schliessen, der Fokus
  // kehrt auf die Zeile zurück. Feste Höhe: der Reiterwechsel verändert die Popup-Grösse nicht.
  test("1.12: Popup per Zeilenklick und Tastatur bei 1280/1440/390 px, feste Höhe, hell/dunkel", async ({ page }) => {
    const api = await request.newContext({ baseURL, storageState: authFiles.platformAdmin, extraHTTPHeaders: { Origin: origin } });
    mkdirSync(SHOTS_112, { recursive: true });
    try {
      await spray(12);
      const incident = await waitForIncident(api, "spraying");
      const label = `INC-${String(incident.id).padStart(4, "0")}`;
      for (const width of [1280, 1440, 390]) {
        await page.setViewportSize({ width, height: width > 600 ? 800 : 844 });
        await page.goto("/admin/security/incidents");
        const rowButton = page.getByRole("button", { name: `${label} öffnen` });
        await expect(rowButton).toBeVisible();
        await expectNoHorizontalOverflow(page, width);

        // Maus: Klick auf die Zeile (Spalte «Betroffen», nicht die Nummer)
        await rowButton.locator("xpath=ancestor::tr").locator("td").nth(2).click();
        await expect(page).toHaveURL(new RegExp(`incident=${incident.id}`));
        const popup = page.getByRole("dialog", { name: "Password Spraying aus einem Netz" });
        await expect(popup).toBeVisible();
        await expect(popup).toBeInViewport({ ratio: 0.99 });
        await expect(popup.getByRole("radiogroup", { name: "Status" })).toBeVisible();
        const resolve = popup.getByRole("button", { name: "Abschliessen" });
        await expect(resolve).toBeInViewport();
        await expectNoHorizontalOverflow(page, width);
        // feste Höhe (ab 901 px): Reiterwechsel ändert die Grösse nicht
        const before = await popup.boundingBox();
        await popup.getByRole("tab", { name: /Verlauf/ }).click();
        await expect(popup.getByText("Regel ausgelöst")).toBeVisible();
        if (width > 900) expect((await popup.boundingBox())?.height).toBeCloseTo(before?.height ?? 0, 0);
        await popup.getByRole("tab", { name: "Beteiligte" }).click();
        if (width > 900) expect((await popup.boundingBox())?.height).toBeCloseTo(before?.height ?? 0, 0);
        await popup.getByRole("tab", { name: "Überblick" }).click();
        await page.screenshot({ path: `${SHOTS_112}/vorfall-popup-light-${width}.png` });

        // Abschliessen öffnet die Unteransicht mit Begründung (ohne Passkey, kein zweites Modal); hier abgebrochen
        await resolve.click();
        await expect(popup.getByRole("heading", { name: "Status «Erledigt» setzen" })).toBeFocused();
        await expect(page.getByRole("dialog")).toHaveCount(1);
        await expect(popup.getByRole("button", { name: "Status setzen" })).toBeVisible();
        await popup.getByRole("button", { name: "Abbrechen" }).click();
        await expect(popup.getByRole("heading", { name: "Status «Erledigt» setzen" })).toHaveCount(0);

        // Tastatur: Escape schliesst, Fokus zurück auf die Zeile; Enter/Leertaste auf der Nummer öffnet wieder
        await page.keyboard.press("Escape");
        await expect(popup).toHaveCount(0);
        await expect(page).not.toHaveURL(/incident=/);
        await expect(rowButton).toBeFocused();
        await page.keyboard.press("Enter");
        await expect(popup).toBeVisible();
        // Fokus liegt im Popup, Tab bleibt drin
        await expect.poll(() => popup.evaluate((element) => element.contains(document.activeElement))).toBe(true);
        for (let index = 0; index < 25; index += 1) await page.keyboard.press("Tab");
        expect(await popup.evaluate((element) => element.contains(document.activeElement))).toBe(true);
        await popup.getByRole("button", { name: "Schliessen", exact: true }).click();
        await expect(popup).toHaveCount(0);
        await expect(rowButton).toBeFocused();
        await page.keyboard.press(" ");
        await expect(popup).toBeVisible();
        await page.keyboard.press("Escape");
        await expect(popup).toHaveCount(0);
      }
      // Dunkel bei 1440 und 390 px über den Deep-Link
      for (const width of [1440, 390]) {
        await page.emulateMedia({ colorScheme: "dark" });
        await page.setViewportSize({ width, height: width > 600 ? 800 : 844 });
        await page.goto(`/admin/security/incidents?incident=${incident.id}`);
        await expect(page.getByRole("dialog", { name: "Password Spraying aus einem Netz" })).toBeInViewport({ ratio: 0.99 });
        await page.screenshot({ path: `${SHOTS_112}/vorfall-popup-dark-${width}.png` });
      }
      await page.emulateMedia({ colorScheme: "light" });
    } finally {
      await api.dispose();
    }
  });

  test("Spraying wird zu einem Vorfall; Übernehmen, Fehlalarm mit Begründung und Notiz per Tastatur ohne Passkey (1.12)", async ({ page }) => {
    const api = await request.newContext({ baseURL, storageState: authFiles.platformAdmin, extraHTTPHeaders: { Origin: origin } });
    // 1.12: Vorfall-Bearbeitung fragt keinen Passkey ab - jeder Start einer Bestätigung wäre ein Fehler
    const stepUps: string[] = [];
    page.on("request", (req) => { if (req.url().includes("/api/admin/mfa/step-up/start")) stepUps.push(req.url()); });
    try {
      await spray(12);
      const incident = await waitForIncident(api, "spraying");
      const label = `INC-${String(incident.id).padStart(4, "0")}`;
      // derselbe Schlüssel bündelt: weitere Fehlversuche ergeben keinen zweiten offenen Vorfall
      await spray(2);
      await page.waitForTimeout(35_000);
      const open = (await (await api.get("/api/admin/auth-security/incidents?status=open&limit=100")).json()) as { items: IncidentRow[] };
      expect(open.items.filter((item) => item.key === incident.key)).toHaveLength(1);

      await page.goto("/admin/security/incidents");
      await expect(page.getByRole("heading", { name: "Vorfälle", level: 1 })).toBeVisible();
      const row = page.getByRole("button", { name: `${label} öffnen` });
      await row.focus();
      await page.keyboard.press("Enter");
      await expect(page).toHaveURL(new RegExp(`incident=${incident.id}`));
      const popup = page.getByRole("dialog", { name: "Password Spraying aus einem Netz" });
      await expect(popup).toBeVisible();

      await popup.getByRole("button", { name: "Übernehmen" }).click();
      await expect(page.getByText("Du bist jetzt zuständig.")).toBeVisible();
      await expect(popup.getByRole("radio", { name: "In Bearbeitung" })).toHaveAttribute("aria-checked", "true");

      // Fehlalarm per Tastatur aus dem Fuss: Unteransicht mit Begründung, Enter speichert
      await popup.getByRole("button", { name: "Fehlalarm" }).focus();
      await page.keyboard.press("Enter");
      await expect(popup.getByRole("heading", { name: "Status «Fehlalarm» setzen" })).toBeFocused();
      await popup.getByLabel(/^Begründung/).fill("E2E: Testnetz");
      await popup.getByRole("button", { name: "Status setzen" }).click();
      await expect(page.getByText("Status «Fehlalarm» gesetzt, im Audit-Log vermerkt.")).toBeVisible();
      await expect(popup.getByRole("button", { name: "Wieder öffnen" })).toBeVisible();

      await popup.getByRole("tab", { name: /Verlauf/ }).click();
      await popup.getByLabel(/^Notiz hinzufügen/).fill("Nur Test-Fehlversuche");
      await popup.getByRole("button", { name: "Notiz speichern" }).click();
      await expect(page.getByText("Notiz gespeichert.")).toBeVisible();
      await expect(popup.getByText("Nur Test-Fehlversuche")).toBeVisible();
      expect(stepUps).toEqual([]);

      const detail = await (await api.get(`/api/admin/auth-security/incidents/${incident.id}`)).json();
      expect(detail.status).toBe("false_positive");
      expect(detail.notes.map((item: { note: string }) => item.note)).toEqual(["E2E: Testnetz", "Nur Test-Fehlversuche"]);
      // Audit je Änderung mit Akteur, Notiztext nicht im Audit-Log
      const audit = JSON.stringify(await (await api.get("/api/admin/audit-log?action=admin.security_incident&limit=50")).json());
      expect(audit).toContain("admin.security_incident_status");
      expect(audit).toContain("admin.security_incident_assigned");
      expect(audit).not.toContain("Nur Test-Fehlversuche");

      // Ohne Passkey-Bestätigung: Notiz ja (1.12), Netz sperren weiterhin nein
      const raw = await api.post(`/api/admin/auth-security/incidents/${incident.id}/notes`, { data: { note: "ohne Passkey" } });
      expect(raw.status()).toBe(201);
      const block = await api.post(`/api/admin/auth-security/incidents/${incident.id}/block`, { data: { minutes: 5, reason: "E2E" } });
      expect(block.status()).toBe(403);
      expect((await block.json()).detail.code).toBe("admin_step_up_required");

      // Keine Personendaten in der URL
      expect(page.url()).not.toMatch(/@|example|spray/);
      await page.keyboard.press("Escape");
    } finally {
      await api.dispose();
    }
  });

  test("Lagebild: Zeitraum in der URL, Tabellenalternativen, Vorfall-Markierung öffnet das Popup", async ({ page }) => {
    await page.setViewportSize({ width: 1440, height: 1000 }); // 1.14 (Design 2.0): Zeilenabstand/Titelschrift machen die Seite ~30 px höher, daher 1000 statt 900
    await page.goto("/admin/security");
    await expect(page.getByRole("heading", { name: "Lagebild", level: 1 })).toBeVisible();
    await expect(page.getByRole("heading", { name: "Lage", exact: true })).toBeVisible();
    // 1.8: vier grosse Kacheln, Verlauf ohne Scrollen sichtbar, Detail erst nach Auswahl
    await expect(page.getByRole("region", { name: "Kennzahlen" }).locator(".stat-tile")).toHaveCount(4);
    const chart = page.getByRole("img", { name: "Anmeldungen im Zeitraum" });
    await expect(chart).toBeInViewport();
    await expect(page.getByRole("dialog")).toHaveCount(0);
    await expect(page.getByText("Kein Vorfall ausgewählt.")).toHaveCount(0);
    await expect(page.getByRole("heading", { name: "Auffällige Netze (24 h)" })).toBeVisible();
    await expect(page.getByRole("heading", { name: "Betroffene Konten (24 h)" })).toBeVisible();
    await page.getByRole("tab", { name: "7 T" }).click();
    await expect(page).toHaveURL(/range=7d/);
    await expect(chart).toHaveAttribute("aria-describedby", /.+/);
    const marker = page.getByRole("button", { name: /^#\d+ öffnen, erkannt/ }).first();
    await marker.focus();
    await page.keyboard.press("Enter");
    await expect(page).toHaveURL(/incident=\d+/);
    // 1.12: auch im Lagebild als Popup, mit Link in die Vorfall-Liste
    const popup = page.locator(".admin-incident-popup");
    await expect(popup).toBeVisible();
    await expect(popup.getByRole("link", { name: "In Vorfällen öffnen" })).toBeVisible();
    await page.screenshot({ path: `${SHOTS_112}/lagebild-popup-light-1440.png` });
    await page.keyboard.press("Escape");
    await expect(popup).toHaveCount(0);
    await expect(page).not.toHaveURL(/incident=/);
    await page.getByRole("button", { name: "Daten als Tabelle" }).first().click();
    await expect(page.getByRole("columnheader", { name: "Abschnitt ab" })).toBeVisible();
    await page.getByRole("button", { name: "Live" }).click();
    await expect(page.getByRole("button", { name: "Pausiert" })).toHaveAttribute("aria-pressed", "false");
  });

  test("390 px ohne Überlaufen, Reiter überlappen nicht, axe ohne Befund", async ({ page }) => {
    const incidents = (await (await page.request.get("/api/admin/auth-security/incidents?status=all&limit=1")).json()) as { items: IncidentRow[] };
    const id = incidents.items[0]?.id;
    const paths = ["/admin/security", "/admin/security/incidents", "/admin/security/incidents?view=board"];
    if (id) paths.push(`/admin/security/incidents?incident=${id}`);
    for (const width of [1440, 390]) {
      await page.setViewportSize({ width, height: width > 600 ? 900 : 844 });
      for (const path of paths) {
        await page.goto(path);
        await page.waitForLoadState("networkidle").catch(() => undefined);
        await expect(page.getByText(/Application error|MISSING_MESSAGE/)).toHaveCount(0);
        if (width === 390) await noOverflowOrOverlap(page);
        else await axe(page);
      }
    }
  });

  test("Screenshots hell/dunkel bei 1440 und 390 px", async ({ browser }) => {
    mkdirSync(SHOTS, { recursive: true });
    const context = await browser.newContext({ storageState: authFiles.platformAdmin });
    const incidents = (await (await context.request.get("/api/admin/auth-security/incidents?status=all&limit=1")).json()) as { items: IncidentRow[] };
    await context.close();
    const id = incidents.items[0]?.id;
    const pages: [string, string][] = [
      ["lagebild", id ? `/admin/security?incident=${id}` : "/admin/security"],
      ["vorfaelle", "/admin/security/incidents?status=all"],
      ["vorfaelle-board", "/admin/security/incidents?view=board"],
    ];
    if (id) pages.push(["vorfall-detail", `/admin/security/incidents?status=all&incident=${id}`]);
    for (const scheme of ["light", "dark"] as const) {
      for (const width of [1440, 390]) {
        const shot = await browser.newContext({ storageState: authFiles.platformAdmin, colorScheme: scheme, viewport: { width, height: width > 600 ? 900 : 844 } });
        const page = await shot.newPage();
        for (const [name, path] of pages) {
          await page.goto(path);
          await page.waitForLoadState("networkidle").catch(() => undefined);
          await page.screenshot({ path: `${SHOTS}/${name}-${scheme}-${width}.png`, fullPage: true });
        }
        await shot.close();
      }
    }
  });
});
