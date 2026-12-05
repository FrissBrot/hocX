import { render, screen } from "@testing-library/react";
import { expect, it, vi } from "vitest";

vi.mock("next/navigation", () => ({ useRouter: () => ({ push: vi.fn() }) }));
vi.mock("@/lib/api/client", () => ({ browserApiFetch: vi.fn() }));
vi.mock("@/contexts/toast-context", () => ({ useToast: () => vi.fn() }));
vi.mock("@/lib/inbox/inbox-store", () => ({ markInboxSubjectSeen: vi.fn(), notifyInboxChanged: vi.fn() }));

import { SessionWidgetBody } from "./widgets-meetings";

// 1.12.2 (B-4): ohne «Entwürfe ansehen» kommen kommende Sitzungen nur als Termin (slot) - Datum,
// Zeit, Ort und die eigene An-/Abmeldung, ohne Titel, Nummer, Status oder Link auf den Entwurf.
it("shows upcoming sessions only as a slot with the own status", () => {
  render(
    <SessionWidgetBody
      widget={{
        state: "normal",
        actions: [],
        data: {
          sessions: [
            {
              protocol: null,
              attendance_block_id: null,
              entries: [{ participant_id: "me", participant_name: "Lea Leserin", status: "excused" }],
              slot: { date: "2099-01-01", start_time: "19:30:00", end_time: "21:00:00", location: "Pfarreiheim" },
            },
            {
              protocol: null,
              attendance_block_id: null,
              entries: [],
              slot: { date: "2099-02-01", start_time: null, end_time: null, location: null },
            },
          ],
        },
      }}
    />,
  );
  expect(screen.getByText(/01\.01\.2099 · 19:30–21:00 · Pfarreiheim/)).toBeTruthy();
  expect(screen.getByTestId("session-own-status").textContent).toBe("Du bist abgemeldet.");
  expect(screen.getByText("01.02.2099")).toBeTruthy();
  expect(screen.queryByRole("button")).toBeNull();
  expect(screen.queryByRole("link")).toBeNull();
});
