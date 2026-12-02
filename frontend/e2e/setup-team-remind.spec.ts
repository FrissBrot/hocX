import { expect, test } from "@playwright/test";

import { authFiles } from "./auth";
import { messages, setMode, shoot } from "./setup-page";
import { confirmTenantStepUp } from "./step-up";

// Team erinnern (1.11): Auswahl im Modal, Ergebnis je Person, danach die Wochensperre
// («Wieder ab …», Auswahl gesperrt). Screenshots der Team-Ansicht hell/dunkel bei 1440 und 390 px.
test.use({ storageState: authFiles.admin });

type Person = { person_id: string; display_name: string; invite: string; steps_done: number; steps_total: number; can_remind_from: string | null; is_self: boolean };

test("Team erinnern mit Wochensperre", async ({ page }) => {
  test.setTimeout(120_000);
  await page.setViewportSize({ width: 1440, height: 900 });
  await page.goto("/");
  await setMode(page.request, "card");
  await confirmTenantStepUp(page.request, process.env.E2E_USER_EMAIL ?? "admin@hocx.local").catch(() => undefined);
  const team = (await (await page.request.get("/api/setup/team")).json()) as { people: Person[] };
  const candidate = team.people.find(
    (person) => !person.is_self && person.invite === "accepted" && person.steps_done < person.steps_total && !person.can_remind_from,
  );
  test.skip(!candidate, "niemand mit offenen Schritten im E2E-Mandanten");

  const so = await messages(page, "setupOverview");
  await page.goto("/tenant-settings/setup");
  const section = page.getByRole("region", { name: so.team.title });
  await expect(section).toBeVisible({ timeout: 30_000 });
  await shoot(page, "team", 1440);
  await page.setViewportSize({ width: 390, height: 844 });
  await shoot(page, "team", 390);
  await page.setViewportSize({ width: 1440, height: 900 });

  await section.getByRole("button", { name: so.team.remind }).click();
  const dialog = page.getByRole("dialog", { name: so.team.remindTitle });
  await expect(dialog).toBeVisible();
  // Nur die eine Person senden: alle anderen abwählen (Tastatur: Leertaste auf der Checkbox)
  for (const box of await dialog.getByRole("checkbox").all()) {
    const label = (await box.getAttribute("aria-label")) ?? "";
    const isCandidate = label === so.team.remindSelectLabel.replace("{name}", candidate!.display_name);
    if ((await box.isChecked()) !== isCandidate && (await box.isEnabled())) {
      await box.focus();
      await page.keyboard.press("Space");
    }
  }
  await shoot(page, "team-erinnern", 1440);
  await dialog.getByRole("button", { name: /^(Erinnerung senden|1 )/ }).first().click();
  await expect(dialog.getByText(so.team.result.sent)).toBeVisible();

  // Wochensperre: zweiter Versuch über die API ergibt too_soon, im Modal ist die Person gesperrt
  const again = await page.request.post("/api/setup/team/remind", {
    headers: { Origin: new URL(page.url()).origin },
    data: { person_ids: [candidate!.person_id] },
  });
  expect((await again.json()).results[0].result).toBe("too_soon");
  await page.keyboard.press("Escape");
  await page.reload();
  await page.getByRole("region", { name: so.team.title }).getByRole("button", { name: so.team.remind }).click();
  const reopened = page.getByRole("dialog", { name: so.team.remindTitle });
  await expect(reopened.getByRole("checkbox", { name: so.team.remindSelectLabel.replace("{name}", candidate!.display_name) })).toBeDisabled();
});
