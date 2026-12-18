import { redirect } from "next/navigation";

import { BudgetView } from "@/components/finances/budget-view";
import { AppShell } from "@/components/ui/app-shell";
import { backendFetchWithSession, requireSession } from "@/lib/api/server";
import { can, featureAccess } from "@/lib/permissions";
import { resolveActiveBook, withBook } from "@/lib/finances/book";
import type { Budget, FinanceBook, FiscalYear, LedgerAccountChart } from "@/types/api";

// Kasse › Budget (Budget-Kern, 1.18): Jahresbudget je Buch und Geschäftsjahr, mit Ist-Abgleich und
// Warnung bei Überschreitung (nie blockierend). Lesen mit finances.read und voll gebuchter
// Buchhaltung (Feature accounting); das Backend prüft alles selbst und ist je Buch gefiltert.
export default async function FinanceBudgetPage({ searchParams }: { searchParams: Promise<{ book?: string }> }) {
  const session = await requireSession();
  const access = featureAccess(session, "accounting");
  if (!can(session, "finances.read") || access === "none") redirect("/");
  const books = (await backendFetchWithSession<FinanceBook[]>("/api/finance/books")) ?? [];
  const activeBookId = resolveActiveBook(books, (await searchParams).book)?.id ?? null;
  const [years, budget, chart] = await Promise.all([
    backendFetchWithSession<FiscalYear[]>(withBook("/api/finance/fiscal-years", activeBookId)).then((v) => v ?? []),
    backendFetchWithSession<Budget>(withBook("/api/finance/budget", activeBookId)),
    backendFetchWithSession<LedgerAccountChart>(withBook("/api/finance/ledger-accounts", activeBookId)),
  ]);
  return (
    <AppShell initialSession={session}>
      <BudgetView
        books={books}
        initialYears={years}
        initialBudget={budget}
        chart={chart}
        canManage={can(session, "finances.manage") && access === "full"}
        currency={session.current_tenant?.finance_currency ?? "CHF"}
      />
    </AppShell>
  );
}
