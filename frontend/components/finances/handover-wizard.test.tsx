import { act, fireEvent, render, screen } from "@testing-library/react";
import { loadMessages as loadCatalog } from "@/i18n/load-messages";
import { beforeEach, describe, expect, it, vi } from "vitest";

import type { CashHandover } from "@/types/api";

vi.mock("next-intl", async (importOriginal) => {
  const actual = await importOriginal<typeof import("next-intl")>();
  const path = await import("node:path");
  const messages = loadCatalog(path.join(process.cwd(), "messages"), "de");
  const cache = new Map<string, ReturnType<typeof actual.createTranslator>>();
  return {
    ...actual,
    useLocale: () => "de",
    useTranslations: (namespace?: string) => {
      const key = namespace ?? "";
      if (!cache.has(key)) cache.set(key, actual.createTranslator({ locale: "de", messages, namespace }));
      return cache.get(key);
    },
  };
});

const fetchMock = vi.fn();
vi.mock("@/lib/api/client", () => ({ browserApiFetch: (...args: unknown[]) => fetchMock(...args), ApiError: class {} }));
const toastMock = vi.fn();
vi.mock("@/contexts/toast-context", () => ({ useToast: () => toastMock }));

import { HandoverWizard } from "./handover-wizard";

function openHandover(overrides: Partial<CashHandover> = {}): CashHandover {
  return {
    id: "h-1",
    book_id: "b-1",
    as_of_date: "2026-12-19",
    status: "open",
    outgoing_name: "Alt Kassier",
    incoming_name: "Neu Kassier",
    note: null,
    outgoing: { confirmed: false, confirmed_at: null, confirmed_by_name: null },
    incoming: { confirmed: false, confirmed_at: null, confirmed_by_name: null },
    both_confirmed: false,
    confirmed_at: null,
    lines: [
      { line_id: "l-1", account_id: "a-1", account_name: "Kasse", currency: "CHF", balance_rappen: 50000, live_balance_rappen: 50000, drift_rappen: 0 },
    ],
    totals: [{ currency: "CHF", total_rappen: 50000 }],
    has_drift: false,
    created_at: "2026-12-19T10:00:00Z",
    ...overrides,
  };
}

beforeEach(() => {
  fetchMock.mockReset();
  toastMock.mockReset();
});

describe("HandoverWizard", () => {
  it("creates a handover and shows the frozen snapshot", async () => {
    fetchMock.mockImplementation((path: string, init?: RequestInit) => {
      if (path.startsWith("/api/finance/handovers") && init?.method === "POST") {
        return Promise.resolve(openHandover());
      }
      return Promise.resolve(null);
    });
    render(<HandoverWizard bookId={null} currency="CHF" existingId={null} canManage onClose={() => {}} onChanged={() => {}} />);
    await act(async () => {
      fireEvent.click(screen.getByText("Stand prüfen", { selector: "button" }));
    });
    // Snapshot-Tabelle zeigt das Geldkonto mit dem eingefrorenen Saldo.
    expect(screen.getByText("Kasse")).toBeInTheDocument();
    const [{ 1: init }] = fetchMock.mock.calls;
    expect((init as RequestInit).method).toBe("POST");
  });

  it("confirms one side via the confirm endpoint", async () => {
    const existing = openHandover();
    fetchMock.mockImplementation((path: string, init?: RequestInit) => {
      if (path === "/api/finance/handovers/h-1" && !init?.method) return Promise.resolve(existing);
      if (path === "/api/finance/handovers/h-1/confirm" && init?.method === "POST") {
        return Promise.resolve(openHandover({ outgoing: { confirmed: true, confirmed_at: "2026-12-19T11:00:00Z", confirmed_by_name: "Alt Kassier" } }));
      }
      return Promise.resolve(null);
    });
    render(<HandoverWizard bookId={null} currency="CHF" existingId="h-1" canManage onClose={() => {}} onChanged={() => {}} />);
    // Warten, bis die bestehende Übergabe geladen ist (Snapshot-Zeile «Kasse» sichtbar).
    await screen.findByText("Kasse");
    await act(async () => {
      fireEvent.click(screen.getByText("Weiter zum Bestätigen", { selector: "button" }));
    });
    await act(async () => {
      fireEvent.click(screen.getAllByText("Bestätigen", { selector: ".handover-confirm-card button" })[0]);
    });
    expect(fetchMock).toHaveBeenCalledWith(
      "/api/finance/handovers/h-1/confirm",
      expect.objectContaining({ method: "POST", body: JSON.stringify({ side: "outgoing" }) }),
    );
  });
});
