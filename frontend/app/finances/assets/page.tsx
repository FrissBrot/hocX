import type { Route } from "next";
import { redirect } from "next/navigation";

import { AssetsView } from "@/components/finances/assets-view";
import { AppShell } from "@/components/ui/app-shell";
import { backendFetchWithSession, requireSession } from "@/lib/api/server";
import { can, featureAccess } from "@/lib/permissions";
import { resolveActiveBook, withBook } from "@/lib/finances/book";
import type { FinanceAsset, FinanceBook, LedgerAccountChart } from "@/types/api";

// Kasse › Abschreibungen (Anlagegüter, Paket 4, 1.18): Anlagen erfassen, Abschreibungsplan ansehen
// und die planmässige Jahres-Abschreibung buchen. Nur mit finances.read und voll gebuchter
// Buchhaltung (Feature accounting) und nur für ein doppisches Buch (method=double) – das Kassenbuch
// kennt keine Abschreibung. Das Backend ist je Buch gefiltert.
export default async function FinanceAssetsPage({ searchParams }: { searchParams: Promise<{ book?: string }> }) {
  const session = await requireSession();
  const access = featureAccess(session, "accounting");
  if (!can(session, "finances.read") || access === "none") redirect("/");
  const params = await searchParams;
  const books = (await backendFetchWithSession<FinanceBook[]>("/api/finance/books")) ?? [];
  const activeBook = resolveActiveBook(books, params.book);
  if (!activeBook || activeBook.method !== "double") redirect(withBook("/finances", activeBook?.is_default ? null : activeBook?.id) as Route);
  const activeBookId = activeBook.id;
  const [chart, assets] = await Promise.all([
    backendFetchWithSession<LedgerAccountChart>(withBook("/api/finance/ledger-accounts", activeBookId)),
    backendFetchWithSession<FinanceAsset[]>(withBook("/api/finance/assets", activeBookId)).then((v) => v ?? []),
  ]);
  return (
    <AppShell initialSession={session}>
      <AssetsView
        books={books}
        initialAccounts={chart?.accounts ?? []}
        initialAssets={assets}
        currency={session.current_tenant?.finance_currency ?? "CHF"}
        canWrite={can(session, "finances.manage") && access === "full"}
      />
    </AppShell>
  );
}
