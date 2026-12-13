// Zugriff › Wer hat Zugriff: Ein Austrittsdatum in der Vergangenheit sperrt den Login
// (AppUser.has_left), die Übersicht zeigte solche Konten aber als «Aktiv» und zählte sie bei
// «MFA fehlt» mit.
import { fireEvent, render, screen, within } from "@testing-library/react";
import { expect, it, vi } from "vitest";

import type { UserSummary } from "@/types/api";

vi.mock("next/navigation", () => ({ useRouter: () => ({ push: vi.fn() }) }));

import { AccessOverview } from "./access-overview";

function user(id: string, name: string, extra: Partial<UserSummary> = {}): UserSummary {
  return {
    id, first_name: null, last_name: null, display_name: name, email: `${id}@example.org`, preferred_language: "de",
    is_active: true, external_identity_json: {}, tenant_id: "t", tenant_name: "Verein", roles: [], login_enabled: true,
    mfa_enabled: false, created_at: "2026-01-01T00:00:00Z", updated_at: "2026-01-01T00:00:00Z", ...extra,
  };
}

it("shows a login of a former member as inactive and leaves it out of «MFA missing»", () => {
  render(
    <AccessOverview
      users={[user("a", "Aktiv Person"), user("b", "Ausgetreten Person", { left_at: "2020-06-30" }), user("c", "Tritt aus", { left_at: "2999-12-31" })]}
      invites={[]} roles={[]} tenantRequiresMfa
    />,
  );
  const rowOf = (name: string) => screen.getByText(name).closest("tr") as HTMLElement;
  expect(within(rowOf("Ausgetreten Person")).getByText("Inaktiv")).toBeInTheDocument();
  expect(within(rowOf("Tritt aus")).getByText("Aktiv")).toBeInTheDocument();
  expect(within(rowOf("Aktiv Person")).getByText("Aktiv")).toBeInTheDocument();
  // MFA-Pflicht: nur die beiden, die sich anmelden können
  expect(screen.getByRole("tab", { name: /Ohne zweiten Faktor/ })).toHaveTextContent("2");
});

it("filters «Who is missing?» by the server lists and preselects the filter from the security page", () => {
  render(
    <AccessOverview
      users={[
        user("a", "Anna Faktorlos"),
        user("b", "Bea Passkeylos", { mfa_enabled: true }),
        user("c", "Alles da", { mfa_enabled: true }),
        user("d", "Freiwillig ohne"),
      ]}
      invites={[]} roles={[]} tenantRequiresMfa={false}
      missing={{ mfa: ["a"], passkey: ["a", "b"] }}
      initialFilter="passkeyMissing"
    />,
  );
  // Vorgewählt über ?missing=passkey: nur Logins unter der Passkey-Pflicht ohne Passkey
  expect(screen.getByRole("tab", { name: /Ohne Passkey/ })).toHaveAttribute("aria-selected", "true");
  expect(screen.getByRole("tab", { name: /Ohne Passkey/ })).toHaveTextContent("2");
  expect(screen.queryByText("Alles da")).not.toBeInTheDocument();
  expect(screen.queryByText("Freiwillig ohne")).not.toBeInTheDocument();
  // Zweiter Faktor: nur wer unter der Pflicht steht - wer freiwillig ohne ist, fehlt nicht
  fireEvent.click(screen.getByRole("tab", { name: /Ohne zweiten Faktor/ }));
  expect(screen.getByText("Anna Faktorlos")).toBeInTheDocument();
  expect(screen.queryByText("Bea Passkeylos")).not.toBeInTheDocument();
  expect(screen.queryByText("Freiwillig ohne")).not.toBeInTheDocument();
});

it("hides the passkey filter without server data", () => {
  render(<AccessOverview users={[user("a", "Paula Probe")]} invites={[]} roles={[]} tenantRequiresMfa initialFilter="passkeyMissing" />);
  expect(screen.queryByRole("tab", { name: /Passkey/ })).not.toBeInTheDocument();
  expect(screen.getByText("Paula Probe")).toBeInTheDocument();
});
