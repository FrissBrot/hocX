// Mitgliederliste (Server-Tabelle): Jede Filteränderung startet eine neue Abfrage. Antwortet eine
// ältere Abfrage später als die neuere, überschrieb sie die Liste mit dem veralteten Stand
// (Filter «ab» angezeigt, Zeilen gehören aber zu «a»).
import { act, fireEvent, render, screen, waitFor } from "@testing-library/react";
import { beforeEach, expect, it, vi } from "vitest";

const api = vi.hoisted(() => vi.fn());
vi.mock("@/lib/api/client", async (importOriginal) => ({
  ...(await importOriginal<typeof import("@/lib/api/client")>()),
  browserApiFetch: (url: string, init?: unknown) => api(url, init),
}));
vi.mock("@/contexts/toast-context", () => ({ useToast: () => vi.fn() }));
vi.mock("next/navigation", () => ({ useRouter: () => ({ push: vi.fn(), refresh: vi.fn() }) }));

import { ParticipantTableView } from "./participant-table-view";

type Resolver = (value: unknown) => void;
const pending: { url: string; resolve: Resolver }[] = [];

function table(name: string) {
  return { rows: [{ participant_id: name, display_name: name, is_active: true, left_at: null, cells: { email: `${name}@example.org` } }], total: 1, truncated: false, groups: null };
}

beforeEach(() => {
  vi.clearAllMocks();
  pending.length = 0;
  api.mockImplementation((url: string) => {
    if (url === "/api/participants/table/columns") return Promise.resolve([{ key: "email", type: "text", label: null }]);
    if (url === "/api/users/me/ui-preferences") return Promise.resolve({ values: { "participants.table": { columns: ["email"] } } });
    if (url.startsWith("/api/participants/table?")) return new Promise((resolve) => pending.push({ url, resolve }));
    return Promise.resolve(null);
  });
});

it("ignores a late response of an outdated filter", async () => {
  render(<ParticipantTableView statusFilter="all" />);
  const input = await screen.findByPlaceholderText("Enthält …").catch(() => screen.findByRole("textbox"));
  await waitFor(() => expect(pending.length).toBeGreaterThan(0));
  const base = pending.length;
  fireEvent.change(input, { target: { value: "a" } });
  await waitFor(() => expect(pending.length).toBe(base + 1));
  fireEvent.change(input, { target: { value: "ab" } });
  await waitFor(() => expect(pending.length).toBe(base + 2));
  await act(async () => { pending[base + 1].resolve(table("Neu")); });
  await screen.findByText("Neu");
  await act(async () => { pending[base].resolve(table("Alt")); });
  expect(screen.queryByText("Alt")).toBeNull();
  expect(screen.getByText("Neu")).toBeTruthy();
});

// Design 1.19 Nr. 94.5: Anzahl und Stichtag im Kopf, Obergrenze immer sichtbar (bisher still begrenzt)
it("shows the export limit and the count in the export dialog", async () => {
  render(<ParticipantTableView statusFilter="all" />);
  await waitFor(() => expect(pending.length).toBeGreaterThan(0));
  await act(async () => { pending[pending.length - 1].resolve({ ...table("Anna"), total: 42 }); });
  fireEvent.click(await screen.findByRole("button", { name: "Exportieren" }));
  expect(await screen.findByText(/Der Export enthält höchstens 2.000 Zeilen\./ /* de-CH: 2’000 */)).toBeInTheDocument();
  expect(screen.getByText(/^42 Personen, Stand /)).toBeInTheDocument();
});
