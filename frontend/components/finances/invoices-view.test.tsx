import { fireEvent, render, screen, within } from "@testing-library/react";
import { loadMessages as loadCatalog } from "@/i18n/load-messages";
import { beforeEach, describe, expect, it, vi } from "vitest";

import type { InvoiceListResponse } from "@/types/api";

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

vi.mock("next/navigation", () => ({ useSearchParams: () => ({ get: () => null }) }));

const fetchMock = vi.fn();
vi.mock("@/lib/api/client", () => ({ browserApiFetch: (...a: unknown[]) => fetchMock(...a), ApiError: class {} }));
vi.mock("@/contexts/toast-context", () => ({ useToast: () => vi.fn() }));
vi.mock("@/lib/download", () => ({ getAndDownload: vi.fn() }));
// Schwergewichtige Kinder auf Stubs reduzieren: der Test prüft nur die Listenlogik.
vi.mock("@/components/finances/kasse-header", () => ({ KasseHeader: () => null }));
vi.mock("@/components/finances/invoice-settings-modal", () => ({ InvoiceSettingsModal: () => null }));
vi.mock("@/components/finances/reminders-panel", () => ({ RemindersPanel: () => null }));
vi.mock("@/components/finances/invoice-editor", () => ({ InvoiceEditor: () => null }));
vi.mock("@/components/finances/invoice-detail", () => ({ InvoiceDetail: () => null }));

import { InvoicesView } from "./invoices-view";

function listResponse(): InvoiceListResponse {
  const base = { currency: "CHF", total_rappen: 12000, open_rappen: 0, issue_date: "2026-12-01", due_date: "2027-01-01" } as const;
  return {
    invoices: [
      { id: "i1", number: null, status: "draft", recipient_name: "Sara Meier", ...base, open_rappen: 9500, issue_date: null, due_date: null, overdue: false, delivery_channel: null },
      { id: "i2", number: "JW-2026-0042", status: "issued", recipient_name: "Lea Huber", ...base, overdue: false, delivery_channel: "email" },
      { id: "i3", number: "JW-2026-0040", status: "paid", recipient_name: "Noah Keller", ...base, overdue: false, delivery_channel: "app" },
      { id: "i4", number: "JW-2026-0036", status: "cancelled", recipient_name: "Elias Brunner", ...base, overdue: false, delivery_channel: "print" },
    ],
    summary: {
      open_count: 1, open_rappen: 12000, overdue_count: 0, overdue_rappen: 0, paid_count: 1, paid_rappen: 12000,
      all_count: 4, status_counts: { draft: 1, issued: 1, paid: 1, cancelled: 1 },
    },
  };
}

beforeEach(() => fetchMock.mockReset());

describe("InvoicesView (Liste v2)", () => {
  function renderList() {
    return render(
      <InvoicesView books={[]} initialList={listResponse()} currency="CHF" canWrite openFineCount={null} />
    );
  }

  it("zeigt Tab-Zähler aus der Zusammenfassung", () => {
    renderList();
    const allTab = screen.getByRole("tab", { name: /Alle/ });
    expect(allTab).toHaveTextContent("4");
    expect(screen.getByRole("tab", { name: /Storniert/ })).toHaveTextContent("1");
  });

  it("zeigt die Versand-Spalte je Rechnung", () => {
    renderList();
    const email = screen.getByText("JW-2026-0042").closest("tr")!;
    expect(within(email).getByText("E-Mail")).toBeInTheDocument();
    const app = screen.getByText("JW-2026-0040").closest("tr")!;
    expect(within(app).getByText("App")).toBeInTheDocument();
  });

  it("filtert die Liste über die Suche (Nummer oder Person)", () => {
    renderList();
    const search = screen.getByPlaceholderText("Nummer oder Person suchen");
    fireEvent.change(search, { target: { value: "Lea" } });
    expect(screen.getByText("Lea Huber")).toBeInTheDocument();
    expect(screen.queryByText("Noah Keller")).not.toBeInTheDocument();
    expect(screen.queryByText("Sara Meier")).not.toBeInTheDocument();
  });

  it("bietet je Rechnung ein Aktionen-Menü", () => {
    renderList();
    expect(screen.getByRole("button", { name: /Aktionen für Rechnung JW-2026-0042/ })).toBeInTheDocument();
  });
});
