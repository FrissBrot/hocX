import { render, screen } from "@testing-library/react";
import { beforeEach, expect, it, vi } from "vitest";

const browserApiFetchMock = vi.hoisted(() => vi.fn());
vi.mock("@/lib/api/client", async (importOriginal) => {
  const actual = await importOriginal<typeof import("@/lib/api/client")>();
  return { ...actual, browserApiFetch: (...args: unknown[]) => browserApiFetchMock(...args) };
});

import { ReadingCircleHistory } from "./reading-circle-history";
import type { CircleHistoryEntry, CircleRead } from "@/types/api";

const CIRCLE: CircleRead = { id: "k-1", name: "Technik", description: null, archived: false, members: [], protocol_count: 0, template_count: 0 };
const ENTRIES: CircleHistoryEntry[] = [
  { at: "2026-12-12T09:00:00Z", action: "circle.members_synced", actor_name: "Cora Listen", added: ["p-1"], removed: ["p-9"], reason: "entry_updated", details: { added_count: 1, removed_count: 1 } },
  { at: "2026-12-11T22:00:00Z", action: "circle.members_synced", actor_name: null, added: [], removed: [], reason: "nightly", details: { added_count: 0, removed_count: 0, renamed: true } },
  { at: "2026-12-10T08:00:00Z", action: "circle.source_bound", actor_name: "Vera Verwalterin", added: [], removed: [], reason: null, details: { kind: "list_column", changed: false } },
];

beforeEach(() => {
  browserApiFetchMock.mockReset();
});

it("zeigt Abgleiche mit Personen, Anlass und Handelnden, neueste zuerst", async () => {
  browserApiFetchMock.mockResolvedValue(ENTRIES);
  render(<ReadingCircleHistory circle={CIRCLE} people={[{ id: "p-1", display_name: "Anna Muster" }]} onClose={() => undefined} />);
  expect(screen.getByRole("dialog", { name: "Verlauf von «Technik»" })).toBeInTheDocument();
  const rows = await screen.findAllByTestId("circle-history-row");
  expect(rows).toHaveLength(3);
  expect(browserApiFetchMock).toHaveBeenCalledWith("/api/reading-circles/k-1/history");
  expect(rows[0]).toHaveTextContent("Aus Liste abgeglichen");
  expect(rows[0]).toHaveTextContent("Eintrag geändert");
  expect(rows[0]).toHaveTextContent("Cora Listen");
  expect(rows[0]).toHaveTextContent("+ Anna Muster · − unbekannte Person");
  expect(rows[1]).toHaveTextContent("Aus Liste abgeglichen (umbenannt)");
  expect(rows[1]).toHaveTextContent("Täglicher Abgleich");
  expect(rows[1]).toHaveTextContent("hocX");
  expect(rows[2]).toHaveTextContent("An Liste gebunden");
});

it("Ladefehler: Hinweis mit Neu-laden-Knopf statt endlosem Laden", async () => {
  browserApiFetchMock.mockImplementation(async (path: string) => { if (path.endsWith("/history")) throw new Error("kaputt"); return []; });
  render(<ReadingCircleHistory circle={CIRCLE} people={[]} onClose={() => undefined} />);
  expect(await screen.findByText("Konnte nicht geladen werden.")).toBeInTheDocument();
  expect(screen.getAllByRole("button").length).toBeGreaterThan(1);
});
