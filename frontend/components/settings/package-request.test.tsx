import { fireEvent, render, screen, waitFor } from "@testing-library/react";
import { beforeEach, describe, expect, it, vi } from "vitest";

const fetchMock = vi.fn();
vi.mock("@/lib/api/client", () => ({
  ApiError: class ApiError extends Error {},
  browserApiFetch: (path: string, init?: RequestInit) => fetchMock(path, init),
}));
const confirmMock = vi.fn(async () => true);
vi.mock("@/contexts/confirm-context", () => ({ useConfirm: () => confirmMock }));
const toastMock = vi.fn();
vi.mock("@/contexts/toast-context", () => ({ useToast: () => toastMock }));

import { PackageRequestPanel, type PackageRequestState } from "./package-request";

const base: PackageRequestState = {
  items: [],
  options: {
    assistant: [{ code: "q200", name: "200 Fragen", credits: 200, price_monthly_rp: 1500, price_yearly_rp: null }],
    storage: [{ code: "s10", name: "10 GB", bytes: 10 * 1024 ** 3, price_monthly_rp: 500, price_yearly_rp: null }],
  },
  max_quantity: 20,
};

describe("PackageRequestPanel", () => {
  beforeEach(() => {
    fetchMock.mockReset();
    toastMock.mockReset();
  });

  it("fragt ein Paket mit Menge an und zeigt danach die offene Anfrage", async () => {
    const pending: PackageRequestState = {
      ...base,
      items: [{ id: "r1", kind: "assistant", package_code: "q200", package_name: "200 Fragen", quantity: 2, status: "open", requested_at: "2026-12-15T10:00:00Z", decided_at: null }],
    };
    fetchMock.mockImplementation(async (_path: string, init?: RequestInit) => (init?.method === "POST" ? pending : base));
    render(<PackageRequestPanel kind="assistant" />);
    fireEvent.click(await screen.findByRole("button", { name: "Paket anfragen" }));
    fireEvent.change(screen.getByLabelText("Menge"), { target: { value: "2" } });
    fireEvent.click(screen.getByRole("button", { name: "Anfrage senden" }));
    await waitFor(() => expect(fetchMock).toHaveBeenCalledWith("/api/package-requests", expect.objectContaining({ method: "POST" })));
    const body = JSON.parse(fetchMock.mock.calls.find(([, init]) => init?.method === "POST")![1].body);
    expect(body).toEqual({ kind: "assistant", package_code: "q200", quantity: 2 });
    expect(await screen.findByRole("button", { name: "Zurückziehen" })).toBeTruthy();
    expect(screen.queryByRole("button", { name: "Paket anfragen" })).toBeNull();
  });

  it("zeigt für Speicher nur Speicherpakete und ohne Angebot keinen aktiven Knopf", async () => {
    fetchMock.mockResolvedValue({ ...base, options: { assistant: base.options.assistant, storage: [] } });
    render(<PackageRequestPanel kind="storage" />);
    const button = await screen.findByRole("button", { name: "Paket anfragen" });
    expect((button as HTMLButtonElement).disabled).toBe(true);
    expect(screen.getByText("Zurzeit sind keine Pakete buchbar.")).toBeTruthy();
  });
});
