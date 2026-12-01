import { render, screen, within } from "@testing-library/react";
import { beforeEach, expect, it, vi } from "vitest";

const api = vi.hoisted(() => vi.fn());
vi.mock("@/lib/api/client", () => ({ browserApiFetch: (url: string) => api(url) }));

import { SecurityActivityPanel, securityActivityKey } from "./security-activity-panel";

const items = [
  { at: "2026-11-30T09:05:00Z", kind: "login.mfa.incomplete", reason: "wrong_code", device: "Safari · iOS", country: "DE" },
  { at: "2026-11-30T08:00:00Z", kind: "login.mfa.incomplete", reason: "abandoned", device: null, country: null },
  { at: "2026-11-29T08:00:00Z", kind: "login.success", reason: null, device: "Firefox · Linux", country: null },
];

beforeEach(() => {
  api.mockReset();
});

it("zeigt nicht abgeschlossene Anmeldungen neutral mit Grund, Gerät, Land und Hilfetext", async () => {
  api.mockResolvedValue(items);
  render(<SecurityActivityPanel open />);
  expect(api).toHaveBeenCalledWith("/api/users/me/security-activity");
  const rows = await screen.findAllByText("Anmeldung nicht abgeschlossen – zweiter Faktor");
  expect(rows).toHaveLength(2);
  const first = rows[0].closest("tr") as HTMLElement;
  expect(within(first).getByText("Passwort richtig, Code falsch")).toBeInTheDocument();
  expect(within(first).getByText("Safari · iOS")).toBeInTheDocument();
  expect(within(first).getByText(/Land: /)).toBeInTheDocument();
  // Kein Warn-/Fehler-Badge: neutraler Eintrag
  expect(first.querySelector(".badge")).toBeNull();
  const second = rows[1].closest("tr") as HTMLElement;
  expect(within(second).getByText("Passwort richtig, Anmeldung abgebrochen")).toBeInTheDocument();
  expect(within(second).getByText("Unbekanntes Gerät")).toBeInTheDocument();
  expect(screen.getByText("Anmeldung")).toBeInTheDocument();
  expect(screen.getByText(/Warst du das nicht\? Dann ändere dein Passwort\./)).toBeInTheDocument();
});

it("ohne nicht abgeschlossene Anmeldung kein Hilfetext, leere Liste mit Hinweis", async () => {
  api.mockResolvedValue([]);
  render(<SecurityActivityPanel open />);
  expect(await screen.findByText("Keine Einträge in den letzten 30 Tagen.")).toBeInTheDocument();
  expect(screen.queryByText(/Warst du das nicht/)).toBeNull();
});

it("lädt erst beim Öffnen und meldet Ladefehler im leeren Zustand", async () => {
  api.mockRejectedValue(new Error("x"));
  const { rerender } = render(<SecurityActivityPanel open={false} />);
  expect(api).not.toHaveBeenCalled();
  rerender(<SecurityActivityPanel open />);
  expect(await screen.findByText("Sicherheitsaktivität konnte nicht geladen werden.")).toBeInTheDocument();
});

it("Schlüssel ohne Punkte", () => {
  expect(securityActivityKey("login.mfa.incomplete")).toBe("login_mfa_incomplete");
});
