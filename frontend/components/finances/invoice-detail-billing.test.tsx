import { fireEvent, render, screen, waitFor } from "@testing-library/react";
import { loadMessages as loadCatalog } from "@/i18n/load-messages";
import { beforeEach, describe, expect, it, vi } from "vitest";

import type { InvoiceRead } from "@/types/api";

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
vi.mock("@/lib/api/client", () => ({ browserApiFetch: (...a: unknown[]) => fetchMock(...a), ApiError: class {} }));
vi.mock("@/contexts/toast-context", () => ({ useToast: () => vi.fn() }));
vi.mock("@/contexts/confirm-context", () => ({ useConfirm: () => vi.fn(async () => true) }));
vi.mock("@/components/ui/reason-dialog", () => ({ useReasonDialog: () => vi.fn() }));
vi.mock("@/lib/download", () => ({ getAndDownload: vi.fn() }));

import { InvoiceDetail } from "./invoice-detail";

function invoice(overrides: Partial<InvoiceRead> = {}): InvoiceRead {
  return {
    id: "i1", number: "RE-2027-0031", status: "issued", currency: "CHF", total_rappen: 304000, paid_rappen: 0, open_rappen: 304000,
    issue_date: "2027-03-31", due_date: "2027-04-30", service_date: null, message: null, reference: null, account: null,
    recipient: { name: "Muster Holzbau AG", street: "", building_number: "", postal_code: "", town: "", country: "CH" },
    recipient_address_visible: true, recipient_has_address: true, payments: [], deliveries: [], fees: [], fees_rappen: 0, fees_paid_rappen: 0,
    lines: [{ id: "l1", description: "Montage", quantity: 14.5, unit_rappen: 12000, amount_rappen: 174000, billing_key: "k1", billing_source: "time" }],
    project_id: "p1", project_title: "Umbau Musterstrasse 12", timesheet_mode: "no_persons", write_off_allowed: false,
    ...overrides,
  } as unknown as InvoiceRead;
}

function renderDetail(value: InvoiceRead) {
  return render(<InvoiceDetail bk={(p) => p} currency="CHF" invoice={value} canWrite onBack={vi.fn()} onEdit={vi.fn()} onChanged={vi.fn()} />);
}

beforeEach(() => fetchMock.mockReset());

describe("InvoiceDetail – Leistungspositionen und Versand (1.19)", () => {
  it("Versand mit Stundennachweis: Dialog mit Anhängen, Personen ändern setzt die Beilage vor dem Senden", async () => {
    fetchMock.mockResolvedValue(invoice());
    renderDetail(invoice());
    fireEvent.click(screen.getByRole("button", { name: "Senden" }));
    expect(await screen.findByText("Per E-Mail senden")).toBeTruthy();
    expect((screen.getByRole("checkbox", { name: "Rechnung als PDF" }) as HTMLInputElement).disabled).toBe(true);
    expect((screen.getByRole("checkbox", { name: "Stundennachweis beilegen" }) as HTMLInputElement).checked).toBe(true);
    fireEvent.click(screen.getByRole("checkbox", { name: "Personen in der Beilage zeigen" }));
    fireEvent.click(screen.getAllByRole("button", { name: "Senden" }).at(-1)!);
    await waitFor(() => expect(fetchMock).toHaveBeenCalledTimes(2));
    expect(fetchMock.mock.calls[0][0]).toBe("/api/finance/invoices/i1/timesheet-mode");
    expect(JSON.parse(fetchMock.mock.calls[0][1].body)).toEqual({ timesheet_mode: "full" });
    expect(fetchMock.mock.calls[1][0]).toBe("/api/finance/invoices/i1/send");
  });

  it("Storno: Leistungen wieder frei mit «Neu verrechnen»", () => {
    renderDetail(invoice({ status: "cancelled" } as Partial<InvoiceRead>));
    expect(screen.getByText("Leistungen wieder frei")).toBeTruthy();
    expect(screen.getByRole("link", { name: "Neu verrechnen" }).getAttribute("href")).toBe("/projects/p1");
  });
});
