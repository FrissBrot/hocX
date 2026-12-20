import { fireEvent, render, screen, waitFor } from "@testing-library/react";
import { beforeEach, expect, it, vi } from "vitest";

const browserApiFetchMock = vi.hoisted(() => vi.fn());
const showToastMock = vi.hoisted(() => vi.fn());
const confirmMock = vi.hoisted(() => vi.fn(async () => true));
vi.mock("@/lib/api/client", async (importOriginal) => {
  const actual = await importOriginal<typeof import("@/lib/api/client")>();
  return { ...actual, browserApiFetch: (...args: unknown[]) => browserApiFetchMock(...args) };
});
vi.mock("@/contexts/toast-context", () => ({ useToast: () => showToastMock }));
vi.mock("@/contexts/confirm-context", () => ({ useConfirm: () => confirmMock }));

import type { FunctionListSettings as Settings } from "@/types/api";

import { FunctionListSettings } from "./function-list-settings";

const SETTINGS: Settings = {
  current: { id: "l-1", name: "Funktionen", entries: 12 },
  candidates: [{ id: "l-1", name: "Funktionen", entries: 12 }, { id: "l-2", name: "Ämter Elternrat", entries: 6 }],
};

beforeEach(() => {
  browserApiFetchMock.mockReset();
  showToastMock.mockReset();
  confirmMock.mockReset();
  confirmMock.mockResolvedValue(true);
});

it("erklärt den Wechsel nach dem Code: Bindungen bleiben bei ihrer Liste", () => {
  render(<FunctionListSettings initial={SETTINGS} />);
  expect(screen.getByText("Was sich beim Wechsel ändert")).toBeInTheDocument();
  expect(screen.getByText(/Lesekreise und Abgaben bleiben an ihrer Liste gebunden/)).toBeInTheDocument();
  expect(screen.queryByText(/ziehen mit/)).not.toBeInTheDocument();
});

it("fragt vor dem Wechsel mit Zahlen aus der Vorschau nach und speichert dann", async () => {
  browserApiFetchMock.mockImplementation(async (path: string, init?: RequestInit) => {
    if (path.startsWith("/api/settings/function-list/preview")) return { list_id: "l-2", name: "Ämter Elternrat", entries: 6, people: 312, circles: 2 };
    if (init?.method === "PUT") return { ...SETTINGS, current: SETTINGS.candidates[1] };
    return null;
  });
  render(<FunctionListSettings initial={SETTINGS} />);
  fireEvent.change(screen.getByRole("combobox"), { target: { value: "l-2" } });
  fireEvent.click(screen.getByRole("button", { name: "Übernehmen" }));
  await waitFor(() => expect(confirmMock).toHaveBeenCalledWith(expect.objectContaining({
    title: "Funktions-Liste wechseln?",
    message: expect.stringContaining("2 Lesekreise bleiben an der Liste gebunden. 312 Personen sehen in ihrem Profil die neuen Einträge."),
  })));
  expect(browserApiFetchMock).toHaveBeenCalledWith("/api/settings/function-list/preview?list_id=l-2");
  await waitFor(() => expect(showToastMock).toHaveBeenCalledWith("«Ämter Elternrat» ist jetzt die Funktions-Liste.", "success"));
});

it("zeigt einen Ladefehler, wenn die Einstellung fehlt", () => {
  render(<FunctionListSettings initial={null} />);
  expect(screen.getByText("Funktions-Liste konnte nicht geladen werden.")).toBeInTheDocument();
});
