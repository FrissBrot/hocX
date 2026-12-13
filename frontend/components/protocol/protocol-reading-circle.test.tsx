import { fireEvent, render, screen, waitFor, within } from "@testing-library/react";
import { beforeEach, expect, it, vi } from "vitest";

const browserApiFetchMock = vi.hoisted(() => vi.fn());
const showToastMock = vi.hoisted(() => vi.fn());
vi.mock("@/lib/api/client", async (importOriginal) => {
  const actual = await importOriginal<typeof import("@/lib/api/client")>();
  return { ...actual, browserApiFetch: (...args: unknown[]) => browserApiFetchMock(...args) };
});
vi.mock("@/contexts/toast-context", () => ({ useToast: () => showToastMock }));

import { ProtocolReadingCircle } from "./protocol-reading-circle";
import type { CircleRead } from "@/types/api";

const BOARD: CircleRead = {
  id: "c-1",
  name: "Vorstand",
  description: "Vorstand und Revisoren",
  archived: false,
  members: [
    { kind: "role", id: "r-1", label: "Präsidium", system_key: null, lacks_read: false },
    { kind: "user", id: "p-1", label: "Anna Muster", system_key: null, lacks_read: false },
    { kind: "user", id: "p-2", label: "Beat Beispiel", system_key: null, lacks_read: true },
  ],
  protocol_count: 1,
  template_count: 0,
};
const TEAM: CircleRead = { ...BOARD, id: "c-2", name: "Leitungsteam", description: null, members: [{ kind: "role", id: "r-2", label: "Leitung", system_key: null, lacks_read: false }] };
const OLD: CircleRead = { ...BOARD, id: "c-3", name: "Arbeitsgruppe", archived: true };

beforeEach(() => {
  browserApiFetchMock.mockReset();
  showToastMock.mockReset();
  browserApiFetchMock.mockImplementation(async (path: string) => (path.startsWith("/api/reading-circles") ? [BOARD, TEAM, OLD] : undefined));
});

it("zeigt den Kreis als Chip und im Popover Zusammenfassung, Mitglieder und fehlendes Leserecht", async () => {
  render(<ProtocolReadingCircle protocolId="pr-1" initialCircleId="c-1" canManageCircles />);
  const chip = await screen.findByRole("button", { name: "Lesekreis: Vorstand" });
  expect(chip).toHaveAttribute("aria-expanded", "false");
  fireEvent.click(chip);
  const dialog = screen.getByRole("dialog", { name: "Lesekreis wählen" });
  expect(within(dialog).getByRole("menuitemradio", { name: /Kein Lesekreis/ })).toHaveTextContent("Bisherige Regel: alle mit «Sitzungen ansehen»");
  expect(within(dialog).getByRole("menuitemradio", { name: /^Vorstand/ })).toHaveAttribute("aria-checked", "true");
  expect(within(dialog).getByText("Vorstand und Revisoren · 1 Rolle · 2 Personen")).toBeInTheDocument();
  expect(within(dialog).getByText("1 Rolle")).toBeInTheDocument();
  expect(within(dialog).getByText("Beat Beispiel liest erst mit dem Recht «Sitzungen ansehen».")).toBeInTheDocument();
  expect(within(dialog).getByRole("link", { name: "Lesekreise verwalten" })).toHaveAttribute("href", "/users/reading-circles");
});

it("speichert eine Wahl sofort; archivierte Kreise sind sichtbar, aber nicht wählbar", async () => {
  render(<ProtocolReadingCircle protocolId="pr-1" initialCircleId="c-1" canManageCircles={false} />);
  fireEvent.click(await screen.findByRole("button", { name: "Lesekreis: Vorstand" }));
  const archived = screen.getByRole("menuitemradio", { name: /Arbeitsgruppe/ });
  expect(archived).toHaveAttribute("aria-disabled", "true");
  expect(archived).toHaveTextContent("archiviert – nicht neu wählbar");
  fireEvent.click(archived);
  expect(browserApiFetchMock).toHaveBeenCalledTimes(1);
  expect(screen.queryByRole("link", { name: "Lesekreise verwalten" })).toBeNull();

  fireEvent.click(screen.getByRole("menuitemradio", { name: /Leitungsteam/ }));
  await waitFor(() => expect(browserApiFetchMock).toHaveBeenCalledWith("/api/protocols/pr-1/reading-circle", expect.objectContaining({ method: "PUT", body: JSON.stringify({ circle_id: "c-2" }) })));
  await waitFor(() => expect(showToastMock).toHaveBeenCalledWith("Lesekreis gespeichert", "success"));
  expect(screen.getByRole("button", { name: "Lesekreis: Leitungsteam" })).toBeInTheDocument();
});

it("Tastatur: Pfeiltasten wandern, Escape schliesst; ohne Kreis Hinweis auf die bisherige Regel", async () => {
  render(<ProtocolReadingCircle protocolId="pr-1" initialCircleId={null} canManageCircles={false} />);
  const chip = await screen.findByRole("button", { name: "Kein Lesekreis" });
  fireEvent.click(chip);
  await screen.findByRole("menuitemradio", { name: /Vorstand/ });
  expect(screen.getByText("Ohne Lesekreis lesen alle mit «Sitzungen ansehen» das abgeschlossene Protokoll.")).toBeInTheDocument();
  const none = screen.getByRole("menuitemradio", { name: /Kein Lesekreis/ });
  none.focus();
  fireEvent.keyDown(none, { key: "ArrowDown" });
  expect(screen.getByRole("menuitemradio", { name: /^Vorstand/ })).toHaveFocus();
  fireEvent.keyDown(document.activeElement!, { key: "Escape" });
  await waitFor(() => expect(screen.queryByRole("dialog")).toBeNull());
});
