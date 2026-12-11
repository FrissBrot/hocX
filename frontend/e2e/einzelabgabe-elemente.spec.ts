import { test, expect, request as playwrightRequest, APIRequestContext } from "@playwright/test";
import { authFiles } from "./auth";

// Einzelabgabe mit mehreren Abgabeelementen (Migration 0198): Elemente mit Name, Stichtag und
// Verantwortlichen; im Detail erscheint je Element eine eigene Kachel.

test.use({ storageState: authFiles.admin });

const suffix = `${Date.now()}`;
const title = `E2E Einzel ${suffix}`;
const personName = `E2E Verantwortlich ${suffix}`;

test.describe("Einzelabgabe mit mehreren Elementen", () => {
  let api: APIRequestContext;
  let participantId: string | undefined;

  test.beforeAll(async () => {
    api = await playwrightRequest.newContext({ baseURL: process.env.PLAYWRIGHT_BASE_URL, storageState: authFiles.admin });
    const created = await api.post("/api/participants", { data: { display_name: personName, first_name: "E2E", last_name: `Verantwortlich ${suffix}` } });
    expect(created.ok(), await created.text()).toBeTruthy();
    participantId = (await created.json()).id;
  });

  test.afterAll(async () => {
    const list = await api.get("/api/submission-assignments");
    if (list.ok()) {
      for (const assignment of (await list.json()) as { id: string; title: string }[]) {
        if (assignment.title === title) await api.delete(`/api/submission-assignments/${assignment.id}`).catch(() => {});
      }
    }
    if (participantId) await api.delete(`/api/participants/${participantId}`).catch(() => {});
    await api.dispose();
  });

  test("Einzelabgabe mit zwei Elementen: eine Kachel je Element", async ({ page }, testInfo) => {
    // Seit 1.14 legt der Assistent eine Einzelabgabe mit einem Abgabefeld an; weitere Elemente
    // kommen über «Bearbeiten» bzw. die API dazu (hier die API, geprüft wird die Anzeige)
    const created = await api.post("/api/submission-assignments", {
      data: {
        title, public_slug: `e2e-einzel-${suffix}`, source_type: "manual", access_mode: "link",
        manual_elements: [
          { name: "Anmeldung" },
          { name: "Fotos", window_end: "2030-12-31", responsible_participant_ids: [participantId] },
        ],
      },
    });
    expect(created.ok(), await created.text()).toBeTruthy();

    // Gespeichert: zwei Elemente, Verantwortliche und Stichtag am zweiten
    const assignments = (await (await api.get("/api/submission-assignments")).json()) as {
      title: string;
      manual_elements: { name: string; window_end: string | null; responsible_participant_ids: string[]; element_ref: string }[];
    }[];
    const saved = assignments.find((assignment) => assignment.title === title);
    expect(saved?.manual_elements.map((element) => element.name)).toEqual(["Anmeldung", "Fotos"]);
    expect(saved?.manual_elements[0].element_ref).toBe("manual");
    expect(saved?.manual_elements[1]).toMatchObject({ window_end: "2030-12-31", responsible_participant_ids: [participantId] });

    // Detailseite: eine Tabellenzeile je Abgabefeld mit verantwortlicher Person
    await page.goto("/submission-assignments", { timeout: 30_000 });
    await page.locator("article.subm-card", { hasText: title }).getByRole("button", { name: title, exact: true }).click();
    const detail = page.getByTestId("submission-detail");
    await expect(detail.locator(".subm-detail-row")).toHaveCount(2);
    await expect(detail.locator(".subm-detail-row", { hasText: "Fotos" })).toContainText(personName);
    await expect(detail.locator(".subm-detail-row", { hasText: "Anmeldung" })).toBeVisible();
    await page.screenshot({ path: testInfo.outputPath("einzelabgabe-detail.png"), fullPage: true });
  });
});
