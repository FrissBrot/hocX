import { expect, type APIRequestContext, type Page } from "@playwright/test";
import fs from "node:fs/promises";

// Gemeinsame Hilfen der Einrichtungs-Specs (1.11): Texte aus den Katalogen, Modus/Schritt über die
// API setzen, Screenshots hell/dunkel nach SETUP_SHOTS_DIR (sonst test-results/setup-card).

const baseURL = process.env.PLAYWRIGHT_BASE_URL ?? "http://127.0.0.1:13000";
export const origin = new URL(baseURL).origin;

export type SetupSteps = { key: string; scope: string; status: string; feature_state: string; permitted: boolean; can_mark_not_needed: boolean }[];

export async function messages(page: Page, namespace: string) {
  const locale = (await page.context().cookies()).find((cookie) => cookie.name === "hocx_locale")?.value ?? "de";
  return JSON.parse(await fs.readFile(`messages/${locale}/${namespace}.json`, "utf8"));
}

export async function setupState(request: APIRequestContext) {
  const response = await request.get("/api/setup");
  expect(response.status(), await response.text()).toBe(200);
  return (await response.json()) as { mode: string; steps: SetupSteps; card: { visible: boolean } };
}

/** Modus setzen; aus «wizard» heraus braucht es den AVV (409 dpa_required) - dann bleibt er. */
export async function setMode(request: APIRequestContext, mode: "wizard" | "card" | "off") {
  const response = await request.put("/api/setup/mode", { headers: { Origin: origin }, data: { mode } });
  return response.status();
}

export async function setStep(request: APIRequestContext, key: string, status: string) {
  const response = await request.put(`/api/setup/steps/${key}`, { headers: { Origin: origin }, data: { status } });
  expect(response.status(), await response.text()).toBe(200);
}

export async function setCard(request: APIRequestContext, hidden: boolean) {
  const response = await request.post("/api/setup/card", { headers: { Origin: origin }, data: { hidden } });
  expect(response.status(), await response.text()).toBe(204);
}

export async function shoot(page: Page, name: string, width: number) {
  const dir = process.env.SETUP_SHOTS_DIR ?? "test-results/setup-card";
  for (const theme of ["light", "dark"] as const) {
    await page.evaluate((value) => document.documentElement.setAttribute("data-theme", value), theme);
    await page.waitForTimeout(150);
    await page.screenshot({ path: `${dir}/card-${name}-${theme}-${width}.png`, fullPage: true });
  }
  await page.evaluate(() => document.documentElement.setAttribute("data-theme", "light"));
  expect.soft(await page.evaluate(() => document.documentElement.scrollWidth), `${name}: Seitenbreite bei ${width} px`).toBeLessThanOrEqual(width);
}
