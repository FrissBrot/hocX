import { render, screen } from "@testing-library/react";
import { beforeEach, describe, expect, it, vi } from "vitest";

const fetchMock = vi.fn();
vi.mock("@/lib/api/client", () => ({ browserApiFetch: (...a: unknown[]) => fetchMock(...a) }));
vi.mock("@/contexts/toast-context", () => ({ useToast: () => vi.fn() }));

import { VatReportPanel } from "./vat-report-panel";

const report = {
  book_id: "b", currency: "CHF", date_from: "2026-10-01", date_to: "2026-12-31",
  rows: [{ rate_bp: 810, invoiced_net_rappen: 2_360_000, invoiced_vat_rappen: 191_160, credited_net_rappen: 0, credited_vat_rappen: 0, net_rappen: 2_360_000, vat_rappen: 191_160 }],
  net_rappen: 2_360_000, vat_rappen: 191_160, total_rappen: 2_551_160, invoice_count: 12, credit_count: 0,
  settled_until: "2026-12-31",
};

beforeEach(() => {
  fetchMock.mockReset();
});

describe("MWST-Auswertung (1.19 Design Nr. 126)", () => {
  it("zeigt Geschuldete MWST, Vorsteuer und Differenz (vom Server, Differenz = MWST − Vorsteuer)", async () => {
    fetchMock.mockResolvedValue({ ...report, input_vat_rappen: 41_230 });
    render(<VatReportPanel bk={(p) => p} currency="CHF" />);
    expect(await screen.findByText("Geschuldete MWST")).toBeInTheDocument();
    expect(screen.getByText("Vorsteuer")).toBeInTheDocument();
    // 1’911.60 − 412.30 = 1’499.30 (von Hand)
    expect(screen.getByText("Differenz").parentElement?.textContent).toMatch(/1.499\.30/);
    expect(screen.getByText("MWST abgerechnet bis 31.12.2026")).toBeInTheDocument();
    expect(screen.getByRole("tab", { name: "Jahr" })).toBeInTheDocument();
  });

  it("ohne Lieferantenrechnungen (kein Wert) bleibt das Total statt Vorsteuer/Differenz", async () => {
    fetchMock.mockResolvedValue({ ...report, input_vat_rappen: null });
    render(<VatReportPanel bk={(p) => p} currency="CHF" />);
    expect(await screen.findByText("Geschuldete MWST")).toBeInTheDocument();
    expect(screen.queryByText("Differenz")).not.toBeInTheDocument();
    expect(screen.getByText("Total inkl. MWST")).toBeInTheDocument();
  });
});
