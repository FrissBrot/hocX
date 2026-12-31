import { fireEvent, render, screen, waitFor } from "@testing-library/react";
import { describe, expect, it, vi } from "vitest";

import { ReportsView } from "./reports-view";
import type { BalanceSheet, FinanceBook, FiscalYear, IncomeStatement, LiquidityTotal, ReportKpis } from "@/types/api";

// Kopf mit Werkzeugleiste: nur die Aktionen interessieren hier, nicht die Reiter-Navigation.
vi.mock("@/components/finances/kasse-header", () => ({
  KasseHeader: ({ lead, actions }: { lead: React.ReactNode; actions?: React.ReactNode }) => (
    <div>
      <div>{lead}</div>
      <div>{actions}</div>
    </div>
  ),
}));
vi.mock("@/components/finances/finance-export-dialog", () => ({
  FinanceExportDialog: ({ open }: { open: boolean }) => (open ? <div data-testid="export-dialog" /> : null),
}));
vi.mock("@/components/finances/annual-accounts-dialog", () => ({
  AnnualAccountsDialog: ({ open }: { open: boolean }) => (open ? <div data-testid="annual-dialog" /> : null),
}));

const fetchMock = vi.fn((path: string) => {
  if (path.includes("/reports/kpis")) return Promise.resolve(kpis);
  if (path.includes("/reports/balance-sheet")) return Promise.resolve(balance);
  if (path.includes("/ledger-accounts")) return Promise.resolve({ accounts: [] });
  if (path.includes("/consolidated/income-statement")) return Promise.resolve(consolidatedIncome);
  return Promise.resolve(null);
});
vi.mock("@/lib/api/client", () => ({
  browserApiBaseUrl: "",
  browserApiFetch: (...args: unknown[]) => fetchMock(args[0] as string),
}));
vi.mock("next/navigation", () => ({ useSearchParams: () => new URLSearchParams() }));

const years: FiscalYear[] = [
  { id: "fy-2026", label: "2026", start_date: "2026-01-01", end_date: "2026-12-31", status: "open", closed_at: null, reopened_at: null, reopen_reason: null, is_current: true, can_close: true },
];
const books: FinanceBook[] = [];
const balance = { assets: { rows: [{ account_id: "a1", number: "111", name: "Kasse", kind: "asset", is_group: false, is_virtual: false, is_archived: false, amount_rappen: 124050 }], total_rappen: 124050 }, liabilities: { rows: [], total_rappen: 0 }, balanced: true, difference_rappen: 0 } as unknown as BalanceSheet;
const income = null as IncomeStatement | null;
const liquidity = null as LiquidityTotal | null;
const kpis: ReportKpis = {
  currency: "CHF", as_of: "2026-12-15", fiscal_year_label: "2026", fiscal_year_is_closed: false,
  assets_total_rappen: 2104680, result_rappen: 444000, prior_result_rappen: 487500, prior_label: "2025", liquidity_total_rappen: 1970080,
};

function renderView(overrideKpis: ReportKpis = kpis) {
  return render(
    <ReportsView books={books} initialYears={years} initialBalanceSheet={balance} initialIncomeStatement={income} initialLiquidity={liquidity} initialKpis={overrideKpis} currency="CHF" openFineCount={null} />
  );
}

describe("Berichte – Kopf, Kennzahlen, Dialoge", () => {
  it("zeigt die drei Kennzahlen und die Werkzeugleiste", () => {
    renderView();
    expect(screen.getByText("Vermögen")).toBeInTheDocument();
    expect(screen.getByText("Ergebnis 2026")).toBeInTheDocument();
    expect(screen.getByText("Liquidität")).toBeInTheDocument();
    expect(screen.getByRole("button", { name: "Drucken / PDF" })).toBeInTheDocument();
    expect(screen.getByRole("button", { name: "Exportieren" })).toBeInTheDocument();
    expect(screen.getByRole("button", { name: "Jahresrechnung erstellen" })).toBeInTheDocument();
  });

  it("zeigt den Vorjahresvergleich des Ergebnisses als farbigen Delta (Gewinn = gut)", () => {
    const { container } = renderView();
    const good = container.querySelector(".stat-tile-delta-good");
    expect(good).not.toBeNull();
    expect(good?.textContent).toContain("VJ");
  });

  it("öffnet den Export-Dialog über «Exportieren»", () => {
    renderView();
    fireEvent.click(screen.getByRole("button", { name: "Exportieren" }));
    expect(screen.getByTestId("export-dialog")).toBeInTheDocument();
  });

  it("öffnet den Jahresrechnung-Dialog über «Jahresrechnung erstellen»", () => {
    renderView();
    fireEvent.click(screen.getByRole("button", { name: "Jahresrechnung erstellen" }));
    expect(screen.getByTestId("annual-dialog")).toBeInTheDocument();
  });

  it("zeigt das «Jahr abgeschlossen»-Banner bei geschlossenem Geschäftsjahr", () => {
    renderView({ ...kpis, fiscal_year_is_closed: true });
    expect(screen.getByText(/abgeschlossen/)).toBeInTheDocument();
  });
});

const consolidatedIncome = {
  currency: "CHF", start: "2026-01-01", end: "2026-12-15",
  books: [
    { book_id: "b1", book_name: "Hauptbuch", income_rappen: 150000, expense_rappen: 12050, net_rappen: 137950 },
    { book_id: "b2", book_name: "Lagerkasse", income_rappen: 30000, expense_rappen: 80000, net_rappen: -50000 },
  ],
  cashbooks: [], income_total_rappen: 180000, expense_total_rappen: 92050, result_total_rappen: 87950, internal_transfer_rappen: 20000,
};

describe("Berichte – Gesamtsicht (konsolidierte Erfolgsrechnung)", () => {
  it("zeigt die Zeile «Total konsolidiert» und die Erklärung zu den Innentransfers", async () => {
    const twoBooks: FinanceBook[] = [
      { id: "b1", name: "Hauptbuch", method: "double", chart: "jugendverein", currency: "CHF", is_default: true, is_archived: false, created_at: "2026-01-01" },
      { id: "b2", name: "Lagerkasse", method: "double", chart: "jugendverein", currency: "CHF", is_default: false, is_archived: false, created_at: "2026-01-01" },
    ];
    render(
      <ReportsView books={twoBooks} initialYears={years} initialBalanceSheet={balance} initialIncomeStatement={income} initialLiquidity={liquidity} initialKpis={kpis} currency="CHF" openFineCount={null} />
    );
    fireEvent.click(screen.getByRole("tab", { name: "Gesamtsicht" }));
    const total = await screen.findByText("Total konsolidiert");
    const row = total.closest("tr");
    expect(row?.textContent).toContain("1'800.00");
    expect(row?.textContent).toContain("920.50");
    expect(row?.textContent).toContain("879.50");
    await waitFor(() => expect(screen.getByText("Innentransfers (herausgerechnet)")).toBeInTheDocument());
    expect(screen.getByText("Innentransfers (herausgerechnet)").closest(".finance-consolidated-transfers")?.textContent).toContain("200.00");
    expect(screen.getByRole("button", { name: /Innentransfers/ })).toBeInTheDocument();
    // Methode je Buch und Kennzahl-Hinweis «alle Bücher» (keine Kassenbücher daneben)
    expect(screen.getAllByText("doppelte Buchhaltung")).toHaveLength(2);
    expect(screen.getAllByText("alle Bücher").length).toBeGreaterThan(0);
  });

  it("zeigt mit «Vorjahr zeigen» die Vorjahresspalte aus dem gleichen Zeitraum ein Jahr früher", async () => {
    const twoBooks: FinanceBook[] = [
      { id: "b1", name: "Hauptbuch", method: "double", chart: "jugendverein", currency: "CHF", is_default: true, is_archived: false, created_at: "2026-01-01" },
      { id: "b2", name: "Lagerkasse", method: "double", chart: "jugendverein", currency: "CHF", is_default: false, is_archived: false, created_at: "2026-01-01" },
    ];
    render(
      <ReportsView books={twoBooks} initialYears={years} initialBalanceSheet={balance} initialIncomeStatement={income} initialLiquidity={liquidity} initialKpis={kpis} currency="CHF" openFineCount={null} />
    );
    fireEvent.click(screen.getByRole("tab", { name: "Gesamtsicht" }));
    await screen.findByText("Total konsolidiert");
    fetchMock.mockClear();
    fireEvent.click(screen.getByRole("switch", { name: "Vorjahr zeigen" }));
    await waitFor(() => expect(screen.getByRole("columnheader", { name: "Vorjahr" })).toBeInTheDocument());
    const paths = fetchMock.mock.calls.map((call) => String(call[0])).filter((path) => path.includes("consolidated/income-statement"));
    // Vorjahr = gleiche Daten ein Jahr früher (Server rechnet, hocX zählt nichts selbst zusammen)
    const current = paths.find((path) => !path.includes(`from=${Number(new Date().getFullYear()) - 1}`));
    const previous = paths.find((path) => path.includes(`from=${Number(new Date().getFullYear()) - 1}-01-01`));
    expect(current).toBeTruthy();
    expect(previous).toBeTruthy();
    const total = screen.getByText("Total konsolidiert").closest("tr");
    expect(total?.querySelectorAll("td")).toHaveLength(5);
  });
});

describe("shiftYear", () => {
  it("verschiebt ein ISO-Datum um ganze Jahre, 29.02. wird im Nicht-Schaltjahr zum 28.02.", async () => {
    const { shiftYear } = await import("./reports-view");
    expect(shiftYear("2027-03-24", -1)).toBe("2026-03-24");
    expect(shiftYear("2028-02-29", -1)).toBe("2027-02-28");
    expect(shiftYear("2027-12-31", -1)).toBe("2026-12-31");
    expect(shiftYear("2024-02-29", 4)).toBe("2028-02-29");
  });
});
