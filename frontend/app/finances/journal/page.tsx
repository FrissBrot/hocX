import type { Route } from "next";
import { redirect } from "next/navigation";

import { JournalView } from "@/components/finances/journal-view";
import { AppShell } from "@/components/ui/app-shell";
import { backendFetchWithSession, requireSession } from "@/lib/api/server";
import { can, featureAccess } from "@/lib/permissions";
import { resolveActiveBook, withBook } from "@/lib/finances/book";
import type { FinanceBook, FiscalYear, JournalList, LedgerAccountChart } from "@/types/api";

// Kasse › Journal (F-Journal, 1.18, Mockup Nr. 28/29): alle Soll/Haben-Buchungen ansehen, filtern,
// stornieren und neue erfassen. Lesen mit finances.read und voll gebuchter Buchhaltung (Feature
// accounting), nur für ein doppisches Buch (method=double). Das Backend ist je Buch gefiltert.
export default async function FinanceJournalPage({ searchParams }: { searchParams: Promise<{ book?: string; account?: string }> }) {
  const session = await requireSession();
  const access = featureAccess(session, "accounting");
  if (!can(session, "finances.read") || access === "none") redirect("/");
  const params = await searchParams;
  const books = (await backendFetchWithSession<FinanceBook[]>("/api/finance/books")) ?? [];
  const activeBook = resolveActiveBook(books, params.book);
  if (!activeBook || activeBook.method !== "double") redirect(withBook("/finances", activeBook?.is_default ? null : activeBook?.id) as Route);
  const activeBookId = activeBook.id;
  const query = new URLSearchParams({ limit: "100" });
  if (activeBookId && !activeBook.is_default) query.set("book", activeBookId);
  if (params.account) query.set("account_id", params.account);
  const [years, chart, journal] = await Promise.all([
    backendFetchWithSession<FiscalYear[]>(withBook("/api/finance/fiscal-years", activeBookId)).then((v) => v ?? []),
    backendFetchWithSession<LedgerAccountChart>(withBook("/api/finance/ledger-accounts", activeBookId)),
    backendFetchWithSession<JournalList>(`/api/finance/journal?${query.toString()}`),
  ]);
  return (
    <AppShell initialSession={session}>
      <JournalView
        books={books}
        initialYears={years}
        initialAccounts={chart?.accounts ?? []}
        initialJournal={journal}
        initialAccountFilter={params.account ?? null}
        currency={session.current_tenant?.finance_currency ?? "CHF"}
        canWrite={can(session, "finances.manage") && access === "full"}
        showProjects={can(session, "projects.read") && featureAccess(session, "projects") === "full"}
      />
    </AppShell>
  );
}
