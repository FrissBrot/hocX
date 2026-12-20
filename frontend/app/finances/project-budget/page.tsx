import { redirect } from "next/navigation";

import { ProjectBudgetView } from "@/components/finances/project-budget-view";
import { AppShell } from "@/components/ui/app-shell";
import { backendFetchWithSession, requireSession } from "@/lib/api/server";
import { can, featureAccess } from "@/lib/permissions";
import { resolveActiveBook, withBook } from "@/lib/finances/book";
import type { FinanceBook, FiscalYear, LedgerAccountChart, ProjectBudgetOverview } from "@/types/api";

// Kasse › Projekt-/Lagerbudget (Paket 3, 1.18): Budget je Termin (Anlass) mit Ist-Abgleich und
// Warnung bei Überschreitung (nie blockierend). Lesen mit finances.read und voll gebuchter
// Buchhaltung (Feature accounting); das Backend prüft alles selbst und ist je Buch gefiltert.
export default async function FinanceProjectBudgetPage({ searchParams }: { searchParams: Promise<{ book?: string }> }) {
  const session = await requireSession();
  const access = featureAccess(session, "accounting");
  if (!can(session, "finances.read") || access === "none") redirect("/");
  const books = (await backendFetchWithSession<FinanceBook[]>("/api/finance/books")) ?? [];
  const activeBookId = resolveActiveBook(books, (await searchParams).book)?.id ?? null;
  const [years, overview, chart] = await Promise.all([
    backendFetchWithSession<FiscalYear[]>(withBook("/api/finance/fiscal-years", activeBookId)).then((v) => v ?? []),
    backendFetchWithSession<ProjectBudgetOverview>(withBook("/api/finance/project-budget", activeBookId)),
    backendFetchWithSession<LedgerAccountChart>(withBook("/api/finance/ledger-accounts", activeBookId)),
  ]);
  return (
    <AppShell initialSession={session}>
      <ProjectBudgetView
        books={books}
        initialYears={years}
        initialOverview={overview}
        chart={chart}
        canManage={can(session, "finances.manage") && access === "full"}
        currency={session.current_tenant?.finance_currency ?? "CHF"}
      />
    </AppShell>
  );
}
