import { redirect } from "next/navigation";

import { ReportsView } from "@/components/finances/reports-view";
import { AppShell } from "@/components/ui/app-shell";
import { backendFetchWithSession, requireSession } from "@/lib/api/server";
import { can, featureAccess } from "@/lib/permissions";
import { finesEnabled } from "@/lib/fines-access";
import { resolveActiveBook, withBook } from "@/lib/finances/book";
import type { BalanceSheet, FinanceBook, FiscalYear, IncomeStatement, LiquidityTotal, OpenFinesSummary, ReportKpis } from "@/types/api";

// Kasse › Berichte (F3, 1.18): Bilanz, Erfolgsrechnung, Auswertung je Gruppe/Lager und – ab dem
// zweiten Buch – die Gesamtsicht (Liquidität, konsolidiert). Lesen mit finances.read und voll
// gebuchter Buchhaltung (Feature accounting); das Backend prüft alles selbst und ist je Buch gefiltert.
export default async function FinanceReportsPage({ searchParams }: { searchParams: Promise<{ book?: string }> }) {
  const session = await requireSession();
  const access = featureAccess(session, "accounting");
  if (!can(session, "finances.read") || access === "none") redirect("/");
  const books = (await backendFetchWithSession<FinanceBook[]>("/api/finance/books")) ?? [];
  const activeBookId = resolveActiveBook(books, (await searchParams).book)?.id ?? null;
  const [years, balanceSheet, incomeStatement, liquidity, kpis, openSummary] = await Promise.all([
    backendFetchWithSession<FiscalYear[]>(withBook("/api/finance/fiscal-years", activeBookId)).then((v) => v ?? []),
    backendFetchWithSession<BalanceSheet>(withBook("/api/finance/reports/balance-sheet", activeBookId)),
    backendFetchWithSession<IncomeStatement>(withBook("/api/finance/reports/income-statement", activeBookId)),
    backendFetchWithSession<LiquidityTotal>(withBook("/api/finance/reports/liquidity", activeBookId)),
    backendFetchWithSession<ReportKpis>(withBook("/api/finance/reports/kpis", activeBookId)),
    finesEnabled(session) ? backendFetchWithSession<OpenFinesSummary>("/api/fines/open-summary") : Promise.resolve(null),
  ]);
  return (
    <AppShell initialSession={session}>
      <ReportsView
        books={books}
        initialYears={years}
        initialBalanceSheet={balanceSheet}
        initialIncomeStatement={incomeStatement}
        initialLiquidity={liquidity}
        initialKpis={kpis}
        currency={session.current_tenant?.finance_currency ?? "CHF"}
        openFineCount={openSummary ? openSummary.count : null}
      />
    </AppShell>
  );
}
