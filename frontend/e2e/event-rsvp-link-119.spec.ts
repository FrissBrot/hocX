import { expect, test, type Page, type Route } from "@playwright/test";

// An-/Abmelden per Link (hocX 1.19 D1): öffentliche Seite /termin#token=…&answer=yes|no ohne Login.
// Den Link selbst stellt erst der Mailversand aus (Erinnerung D2, Einladung D3); im E2E-Stack gibt es
// keinen Mailempfang. Die Seite wird deshalb mit beantworteten /api-Aufrufen geprüft (wie
// account-email-confirm.spec.ts); Token, Ablauf, Widerruf, Mandant, Orakel und Rate-Limit prüft
// backend/tests/test_event_rsvp_link.py gegen die echte Datenbank.

const json = (route: Route, status: number, body: unknown) => route.fulfill({ status, contentType: "application/json", body: JSON.stringify(body) });

const VIEW: Record<string, unknown> = {
  tenant_name: "Organisation Muster",
  first_name: "Anna",
  title: "Höck Leitungsteam",
  event_date: "2999-03-19",
  event_end_date: null,
  start_time: "19:30:00",
  end_time: "21:30:00",
  location: "Pfarreiheim",
  state: "open",
  deadline_at: null,
  rsvp: null,
  rsvp_late: false,
  reason_category: null,
};

type Body = { token: string; rsvp?: string; reason_category?: string };

async function mockRsvp(page: Page, initial: Record<string, unknown> = {}) {
  const calls: { path: string; body: Body }[] = [];
  let current = { ...VIEW, ...initial };
  await page.route("**/api/public/event-rsvp/view", (route) => {
    calls.push({ path: "view", body: route.request().postDataJSON() as Body });
    return json(route, 200, current);
  });
  await page.route("**/api/public/event-rsvp/answer", (route) => {
    const body = route.request().postDataJSON() as Body;
    calls.push({ path: "answer", body });
    current = { ...current, rsvp: body.rsvp ?? null, reason_category: body.reason_category ?? null };
    return json(route, 200, current);
  });
  return calls;
}

async function shot(page: Page, name: string) {
  // Lokal optional in einen eigenen Ordner (E2E_SHOTS_DIR, ausserhalb des Repos); sonst in den Testausgaben
  const dir = process.env.E2E_SHOTS_DIR;
  const target = dir ? `${dir}/rsvp-${name}.png` : test.info().outputPath(`${name}.png`);
  await page.screenshot({ path: target, fullPage: true });
}

test.describe("An-/Abmelden per Link ohne Anmeldung", () => {
  test.use({ storageState: { cookies: [], origins: [] } });

  // Zwei Tests statt vieler kleiner: das Gewicht der Datei bestimmt die Shard-Aufteilung (e2e/shard.ts)
  test("Zusage per Tastatur, Absage mit Grund, ungültiger Link, Header", async ({ page }) => {
    await test.step("vorgewählte Zusage aus der Mail: Öffnen ändert nichts, Bestätigen per Tastatur speichert", async () => {
      const calls = await mockRsvp(page);
      await page.goto("/termin#token=e2e-token-abcdefghijklmnop&answer=yes");
      await expect(page.getByRole("heading", { name: "An- oder abmelden" })).toBeVisible();
      await expect(page.getByText("Hallo Anna")).toBeVisible();
      await expect(page).toHaveURL(/\/termin$/); // Token sofort aus der Adresszeile
      await expect(page.getByText("Höck Leitungsteam")).toBeVisible();
      await expect(page.getByText("Pfarreiheim")).toBeVisible();
      expect(calls.map((call) => call.path)).toEqual(["view"]);
      expect(calls[0].body).toEqual({ token: "e2e-token-abcdefghijklmnop" });
      await expect(page.getByRole("button", { name: "Ich komme", exact: true })).toHaveAttribute("aria-pressed", "true");
      const confirm = page.getByRole("button", { name: "Zusage bestätigen" });
      for (let i = 0; i < 12 && !(await confirm.evaluate((element) => element === document.activeElement)); i += 1) {
        await page.keyboard.press("Tab");
      }
      await expect(confirm).toBeFocused();
      await page.keyboard.press("Enter");
      await expect(page.getByText("Du bist angemeldet.")).toBeVisible();
      expect(calls.filter((call) => call.path === "answer").map((call) => call.body)).toEqual([{ token: "e2e-token-abcdefghijklmnop", rsvp: "accepted" }]);
    });

    await test.step("Absage mit Grund aus der Auswahl", async () => {
      await page.unrouteAll();
      const calls = await mockRsvp(page);
      await page.goto("about:blank");
      await page.goto("/termin#token=e2e-token-abcdefghijklmnop&answer=no");
      await expect(page.getByRole("button", { name: "Ich komme nicht" })).toHaveAttribute("aria-pressed", "true");
      await expect(page.getByRole("textbox")).toHaveCount(0); // keine freie Notiz (R2)
      await page.getByLabel("Grund (freiwillig)").selectOption("holiday");
      await page.getByRole("button", { name: "Absage bestätigen" }).click();
      await expect(page.getByText("Du bist abgemeldet.")).toBeVisible();
      await expect(page.getByText("Ferien")).toBeVisible();
      expect(calls.at(-1)?.body).toEqual({ token: "e2e-token-abcdefghijklmnop", rsvp: "declined", reason_category: "holiday" });
    });

    await test.step("ungültiger Link: neutrale Meldung ohne Hinweis auf Termin oder Person", async () => {
      await page.unrouteAll();
      await page.route("**/api/public/event-rsvp/view", (route) => json(route, 404, { detail: { code: "link_invalid", message: "Dieser Link ist nicht mehr gültig" } }));
      await page.goto("about:blank");
      await page.goto("/termin#token=e2e-token-unbekannt-xyz");
      await expect(page.getByText("Dieser Link ist nicht mehr gültig.")).toBeVisible();
      await expect(page.getByRole("button", { name: "Ich komme", exact: true })).toHaveCount(0);
    });

    await test.step("Seite ist nicht für Suchmaschinen und gibt keinen Referrer weiter", async () => {
      await page.unrouteAll();
      await mockRsvp(page);
      await page.goto("about:blank");
      const response = await page.goto("/termin#token=e2e-token-abcdefghijklmnop");
      const headers = response?.headers() ?? {};
      expect(headers["x-robots-tag"]).toBe("noindex, nofollow");
      expect(headers["referrer-policy"]).toBe("no-referrer");
    });
  });

  test("Zustände hell/dunkel, 390 und 1440 px", async ({ page }) => {
    test.setTimeout(120_000);
    for (const colorScheme of ["light", "dark"] as const) {
      for (const width of [390, 1440]) {
        await page.emulateMedia({ colorScheme });
        await page.setViewportSize({ width, height: width === 390 ? 844 : 900 });
        const states: [string, Record<string, unknown>, string][] = [
          ["offen", {}, "#token=e2e-token-abcdefghijklmnop"],
          ["vorgewaehlt-absage", {}, "#token=e2e-token-abcdefghijklmnop&answer=no"],
          ["angemeldet", { rsvp: "accepted" }, "#token=e2e-token-abcdefghijklmnop"],
          ["anmeldeschluss", { state: "deadline", deadline_at: "2999-03-18T12:00:00+01:00", rsvp: "declined", reason_category: "work" }, "#token=e2e-token-abcdefghijklmnop"],
          ["abgesagt", { state: "cancelled" }, "#token=e2e-token-abcdefghijklmnop"],
        ];
        for (const [name, initial, hash] of states) {
          await page.unrouteAll();
          await mockRsvp(page, initial);
          // Nur das Fragment zu ändern lädt die Seite nicht neu
          await page.goto("about:blank");
          await page.goto(`/termin${hash}`);
          await expect(page.getByText("Höck Leitungsteam")).toBeVisible();
          // Mobil zuerst: beide Knöpfe ohne Scrollen sichtbar
          if (name === "offen" && width === 390) {
            const decline = await page.getByRole("button", { name: "Ich komme nicht" }).boundingBox();
            expect(decline && decline.y + decline.height).toBeLessThanOrEqual(844);
          }
          await shot(page, `${name}-${colorScheme}-${width}`);
        }
        await page.unrouteAll();
        await page.route("**/api/public/event-rsvp/view", (route) => json(route, 404, { detail: { code: "link_invalid", message: "x" } }));
        await page.goto("about:blank");
        await page.goto("/termin#token=e2e-token-unbekannt-xyz");
        await expect(page.getByText("Dieser Link ist nicht mehr gültig.")).toBeVisible();
        await shot(page, `ungueltig-${colorScheme}-${width}`);
      }
    }
  });
});
