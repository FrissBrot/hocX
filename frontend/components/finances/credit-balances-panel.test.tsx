import { fireEvent, render, screen, within } from "@testing-library/react";
import { beforeEach, describe, expect, it, vi } from "vitest";

const fetchMock = vi.fn();
vi.mock("@/lib/api/client", async (importOriginal) => ({
  ...(await importOriginal<typeof import("@/lib/api/client")>()),
  browserApiFetch: (...args: unknown[]) => fetchMock(...args),
}));
vi.mock("@/contexts/toast-context", () => ({ useToast: () => vi.fn() }));

import { CreditBalancesPanel } from "./credit-balances-panel";

const money = (rp: number | null | undefined) => `CHF ${((rp ?? 0) / 100).toFixed(2)}`;

describe("Guthaben (Mockup Nr. 116)", () => {
  beforeEach(() => fetchMock.mockReset());

  it("eine Hauptaktion je Zeile, Rest im Menü; Summe oben", async () => {
    fetchMock.mockResolvedValue({
      open_rappen: 4500,
      credits: [
        { id: "c1", payer_name: "Familie Beispiel", source_invoice_number: "R-2027-0042", amount_rappen: 1500, created_at: "2027-03-23T10:00:00Z",
          status: "open", suggested_invoices: [{ id: "i1", number: "R-2027-0051", open_rappen: 8000 }], refund_possible: true },
        { id: "c2", payer_name: "Anna Muster", source_invoice_number: "R-2027-0012", amount_rappen: 3000, created_at: "2027-03-12T10:00:00Z",
          status: "refund_pending", suggested_invoices: [], refund_possible: true },
      ],
    });
    render(<CreditBalancesPanel bk={(p) => p} money={money} canWrite />);
    const first = (await screen.findByText("Familie Beispiel")).closest("tr")!;
    expect(screen.getByTestId("credits-open-sum")).toHaveTextContent("Offen: CHF 45.00");
    expect(first).toHaveTextContent("1 offene Rechnung");
    expect(within(first).getByRole("button", { name: "Verrechnen" })).toBeTruthy();
    fireEvent.click(within(first).getByRole("button", { name: "Aktionen für Familie Beispiel" }));
    expect(await screen.findByRole("menuitem", { name: "Zurückzahlen" })).toBeTruthy();
    expect(screen.getByRole("menuitem", { name: "Als Einnahme behalten" })).toBeTruthy();
    const second = screen.getByText("Anna Muster").closest("tr")!;
    expect(within(second).getByRole("button", { name: "Zurücknehmen" })).toBeTruthy();
  });

  it("leer mit Erklärung, Ladefehler mit «Nochmals»", async () => {
    fetchMock.mockResolvedValueOnce({ open_rappen: 0, credits: [] });
    const { unmount } = render(<CreditBalancesPanel bk={(p) => p} money={money} canWrite={false} />);
    expect(await screen.findByText("Keine offenen Guthaben")).toBeTruthy();
    unmount();
    fetchMock.mockRejectedValueOnce(new Error("offline"));
    render(<CreditBalancesPanel bk={(p) => p} money={money} canWrite={false} />);
    const banner = await screen.findByTestId("credits-load-error");
    expect(banner).toHaveTextContent("Die Guthaben liessen sich nicht laden");
    fetchMock.mockResolvedValueOnce({ open_rappen: 0, credits: [] });
    fireEvent.click(within(banner).getByRole("button", { name: "Nochmals" }));
    expect(await screen.findByText("Keine offenen Guthaben")).toBeTruthy();
  });
});
