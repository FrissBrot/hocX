import { fireEvent, render, screen, waitFor, within } from "@testing-library/react";
import { beforeEach, describe, expect, it, vi } from "vitest";

const browserApiFetchMock = vi.fn();
vi.mock("@/lib/api/client", () => ({
  browserApiFetch: (...args: unknown[]) => browserApiFetchMock(...args),
}));

import { ToastProvider } from "@/contexts/toast-context";
import { SetupTeamPanel, canRemindNow, needsReminder } from "./setup-team";
import type { SetupTeam } from "@/types/api";

const TEAM: SetupTeam = {
  pending_invites: 1,
  people: [
    { person_id: "me", display_name: "Lena Brunner", invite: "accepted", mfa: true, calendar: true, steps_done: 4, steps_total: 4, can_remind_from: null, is_self: true },
    { person_id: "anna", display_name: "Anna Keller", invite: "accepted", mfa: false, calendar: false, steps_done: 2, steps_total: 4, can_remind_from: null, is_self: false },
    { person_id: "sara", display_name: "Sara Keller", invite: "pending", mfa: false, calendar: false, steps_done: 0, steps_total: 0, can_remind_from: null, is_self: false },
    { person_id: "noah", display_name: "Noah Meier", invite: "accepted", mfa: true, calendar: false, steps_done: 3, steps_total: 4, can_remind_from: "2999-01-01T00:00:00Z", is_self: false },
  ],
};

describe("SetupTeamPanel", () => {
  beforeEach(() => {
    browserApiFetchMock.mockReset();
  });

  it("Hilfsfunktionen: Wochensperre und wer erinnert werden kann", () => {
    expect(canRemindNow(TEAM.people[3], new Date("2026-12-02"))).toBe(false);
    expect(canRemindNow(TEAM.people[1])).toBe(true);
    expect(TEAM.people.filter(needsReminder).map((person) => person.person_id)).toEqual(["anna", "sara", "noah"]);
  });

  it("zeigt Kennzahlen und neutral «Ausstehend» für offene Einladungen", () => {
    render(<ToastProvider><SetupTeamPanel initialTeam={TEAM} /></ToastProvider>);
    const kpis = screen.getByRole("region", { name: "Team-Kennzahlen" });
    expect(within(kpis).getByText("Einladung angenommen").parentElement).toHaveTextContent("3/4");
    expect(screen.getByText("Ausstehend")).toBeInTheDocument();
  });

  it("erinnert nur auswählbare Personen und zeigt das Ergebnis je Person", async () => {
    browserApiFetchMock.mockImplementation((path: string) =>
      path === "/api/setup/team/remind"
        ? Promise.resolve({ results: [{ person_id: "anna", result: "sent" }, { person_id: "sara", result: "too_soon" }] })
        : Promise.resolve(TEAM),
    );
    render(<ToastProvider><SetupTeamPanel initialTeam={TEAM} /></ToastProvider>);
    fireEvent.click(screen.getByRole("button", { name: "Erinnern" }));
    const dialog = await screen.findByRole("dialog");
    expect(within(dialog).getByRole("checkbox", { name: "Noah Meier erinnern" })).toBeDisabled();
    expect(within(dialog).getByRole("checkbox", { name: "Anna Keller erinnern" })).toBeChecked();
    expect(within(dialog).queryByRole("checkbox", { name: "Lena Brunner erinnern" })).toBeNull();
    fireEvent.click(within(dialog).getByRole("button", { name: "2 Erinnerungen senden" }));
    await waitFor(() =>
      expect(browserApiFetchMock).toHaveBeenCalledWith("/api/setup/team/remind", { method: "POST", body: JSON.stringify({ person_ids: ["anna", "sara"] }) }),
    );
    expect(await within(dialog).findByText("Gesendet")).toBeInTheDocument();
    expect(within(dialog).getByText("Erst nächste Woche wieder")).toBeInTheDocument();
  });
});
