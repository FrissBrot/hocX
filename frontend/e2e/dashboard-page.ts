import { expect, type Locator, type Page } from "@playwright/test";
import { messages, origin } from "./setup-page";

// Gemeinsame Helfer der Übersicht-Specs (dashboard-widgets-1-12.spec.ts, setup-settings.spec.ts).
export const SHOTS = "test-results/dashboard-shots";

type Messages = Record<string, any>; // eslint-disable-line @typescript-eslint/no-explicit-any

export function fill(template: string, values: Record<string, string>): string {
  return Object.entries(values).reduce((text, [key, value]) => text.replace(`{${key}}`, value), template);
}

export async function texts(page: Page) {
  const [d, common, mobile] = await Promise.all([messages(page, "dashboard"), messages(page, "common"), messages(page, "mobile")]);
  const w = (id: string) => (d as Messages).widgets[id].title as string;
  return { d: d as Messages, common: common as Messages, mobile: mobile as Messages, w };
}

export async function shot(page: Page, name: string, ready?: Locator) {
  // Keine seitliche Scrollleiste (390 px): Inhalt darf nicht breiter als das Fenster sein
  expect(await page.evaluate(() => document.documentElement.scrollWidth)).toBeLessThanOrEqual(page.viewportSize()?.width ?? 0);
  for (const theme of ["light", "dark"] as const) {
    await page.evaluate((value) => document.documentElement.setAttribute("data-theme", value), theme);
    if (ready) await expect(ready).toBeVisible();
    await page.waitForTimeout(150);
    await page.screenshot({ path: `${SHOTS}/${name}-${page.viewportSize()?.width}-${theme}.png`, fullPage: true });
  }
}

export async function noPermissionKeys(page: Page) {
  // Keine Technik in der Oberfläche: nie ein Berechtigungsschlüssel im sichtbaren Text
  const text = await page.locator("#main-content").innerText();
  expect(text).not.toMatch(/\b(meetings|finances|fines|files|submissions|settings|access|security|todos|reports)\.[a-z_]+\b/);
}

export async function openHome(page: Page, width: number) {
  await page.setViewportSize({ width, height: width < 900 ? 844 : 900 });
  await page.goto("/");
  await expect(page.locator(".dash-page")).toBeVisible({ timeout: 60_000 });
  await page.waitForLoadState("networkidle");
}

export async function resetLayout(page: Page, focus?: string) {
  // Testdaten aufräumen: Standard des Schwerpunkts (Layout-Version aus GET /api/dashboard)
  // Status prüfen: ein Fehlerbody (z. B. 401 nach Abmeldung, 500 beim Server-Start) hat keine «foci»
  const current = await page.request.get("/api/dashboard");
  expect(current.status(), `GET /api/dashboard: ${await current.text()}`).toBe(200);
  const data = (await current.json()) as { focus: string; foci: string[]; layout_version: number };
  const response = await page.request.put("/api/users/me/dashboard", {
    headers: { Origin: origin },
    data: { focus: focus ?? data.foci[0], widgets: null, reset: true, version: data.layout_version },
  });
  expect(response.status(), await response.text()).toBe(200);
}

export const titles = (page: Page) => page.locator(".dash-grid .dash-widget-title");

/** Aktuellen Schwerpunkt ohne das Widget «Organisation» speichern (Einrichtungskarte erscheint wieder). */
export async function hideOrgWidget(page: Page) {
  const current = await page.request.get("/api/dashboard");
  expect(current.status(), `GET /api/dashboard: ${await current.text()}`).toBe(200);
  const data = (await current.json()) as {
    focus: string; layout_version: number; layout: { id: string; size: string }[];
  };
  const response = await page.request.put("/api/users/me/dashboard", {
    headers: { Origin: origin },
    data: { focus: data.focus, widgets: data.layout.filter((item) => item.id !== "org"), reset: false, version: data.layout_version },
  });
  expect(response.status(), await response.text()).toBe(200);
}
