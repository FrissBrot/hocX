import { redirect } from "next/navigation";

import { FiscalYearsView } from "@/components/finances/fiscal-years-view";
import { AppShell } from "@/components/ui/app-shell";
import { backendFetchWithSession, requireSession } from "@/lib/api/server";
import { can, featureAccess } from "@/lib/permissions";
import { finesEnabled } from "@/lib/fines-access";
import { resolveActiveBook, withBook } from "@/lib/finances/book";
import type { FinanceBook, FiscalYear, LedgerCategory, OpenFinesSummary } from "@/types/api";

// Kasse › Jahre (1.13): Geschäftsjahre, Auswertung je Kategorie, Kategorien. Lesen mit finances.read
// (auch im Nur-Lesen-Abo), Abschliessen/Kategorien mit finances.manage, Wiedereröffnen zusätzlich
// mit «Abgeschlossene Daten ändern» (history.edit). Das Backend prüft alles selbst.
export default async function FiscalYearsPage({ searchParams }: { searchParams: Promise<{ book?: string }> }) {
  const session = await requireSession();
  const access = featureAccess(session, "finance");
  if (!can(session, "finances.read") || access === "none") redirect("/");
  // Finanzbücher (FB, 1.18): aktives Buch aus ?book= (sonst Standard)
  const books = (await backendFetchWithSession<FinanceBook[]>("/api/finance/books")) ?? [];
  const activeBookId = resolveActiveBook(books, (await searchParams).book)?.id ?? null;
  const [years, categories, openSummary] = await Promise.all([
    backendFetchWithSession<FiscalYear[]>(withBook("/api/finance/fiscal-years", activeBookId)).then((value) => value ?? []),
    backendFetchWithSession<LedgerCategory[]>(withBook("/api/finance/categories", activeBookId)).then((value) => value ?? []),
    // Zähler am Reiter «Bussen»; ohne Bussen-System (1.15) kein Reiter, nichts laden
    finesEnabled(session) ? backendFetchWithSession<OpenFinesSummary>("/api/fines/open-summary") : Promise.resolve(null),
  ]);
  const canWrite = can(session, "finances.manage");
  return (
    <AppShell initialSession={session}>
      <FiscalYearsView
        initialYears={years}
        initialCategories={categories}
        currency={session.current_tenant?.finance_currency ?? "CHF"}
        canWrite={canWrite}
        canReopen={canWrite && can(session, "history.edit")}
        readOnly={access === "read_only"}
        openFineCount={openSummary ? openSummary.count : null}
        books={books}
      />
    </AppShell>
  );
}
