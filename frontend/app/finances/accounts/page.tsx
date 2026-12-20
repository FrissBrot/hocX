import type { Route } from "next";
import { redirect } from "next/navigation";

import { AccountsView } from "@/components/finances/accounts-view";
import { AppShell } from "@/components/ui/app-shell";
import { backendFetchWithSession, requireSession } from "@/lib/api/server";
import { can, featureAccess } from "@/lib/permissions";
import { resolveActiveBook, withBook } from "@/lib/finances/book";
import type { FinanceBook, FiscalYear, LedgerAccountChart } from "@/types/api";

// Kasse › Kontenplan (F-Journal, 1.18, Mockup Nr. 26): alle Konten der doppelten Buchhaltung nach
// Nummernkreis, mit Gruppen, Saldo im offenen Jahr. Lesen mit finances.read und voll gebuchter
// Buchhaltung (Feature accounting); nur für ein doppisches Buch (method=double). Das Backend prüft
// jeden Weg selbst und ist je Buch gefiltert.
export default async function FinanceAccountsPage({ searchParams }: { searchParams: Promise<{ book?: string }> }) {
  const session = await requireSession();
  const access = featureAccess(session, "accounting");
  if (!can(session, "finances.read") || access === "none") redirect("/");
  const books = (await backendFetchWithSession<FinanceBook[]>("/api/finance/books")) ?? [];
  const activeBook = resolveActiveBook(books, (await searchParams).book);
  // Kein doppisches Buch aktiv: die Seite gehört zum Kassenbuch nicht; zurück zu den Konten
  if (!activeBook || activeBook.method !== "double") redirect(withBook("/finances", activeBook?.is_default ? null : activeBook?.id) as Route);
  const activeBookId = activeBook.id;
  const [chart, years] = await Promise.all([
    backendFetchWithSession<LedgerAccountChart>(withBook("/api/finance/ledger-accounts", activeBookId)),
    backendFetchWithSession<FiscalYear[]>(withBook("/api/finance/fiscal-years", activeBookId)).then((v) => v ?? []),
  ]);
  return (
    <AppShell initialSession={session}>
      <AccountsView
        books={books}
        initialChart={chart}
        initialYears={years}
        currency={session.current_tenant?.finance_currency ?? "CHF"}
        canWrite={can(session, "finances.manage") && access === "full"}
      />
    </AppShell>
  );
}
