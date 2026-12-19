import { redirect } from "next/navigation";

import { HandoverView } from "@/components/finances/handover-view";
import { AppShell } from "@/components/ui/app-shell";
import { backendFetchWithSession, requireSession } from "@/lib/api/server";
import { can, featureAccess } from "@/lib/permissions";
import { resolveActiveBook, withBook } from "@/lib/finances/book";
import type { CashHandoverSummary, FinanceBook } from "@/types/api";

// Kasse › Kassenübergabe (Paket 6, 1.18): geführte Übergabe/Prüfung beim Wechsel des Kassiers. Der
// Stand je Geldkonto zum Stichtag wird eingefroren und von beiden Seiten bestätigt. Lesen mit
// finances.read und Feature finance (funktioniert auch für ein reines Kassenbuch); das Backend prüft
// alles selbst und ist je Buch gefiltert.
export default async function FinanceHandoverPage({ searchParams }: { searchParams: Promise<{ book?: string }> }) {
  const session = await requireSession();
  const access = featureAccess(session, "finance");
  if (!can(session, "finances.read") || access === "none") redirect("/");
  const books = (await backendFetchWithSession<FinanceBook[]>("/api/finance/books")) ?? [];
  const activeBookId = resolveActiveBook(books, (await searchParams).book)?.id ?? null;
  const handovers = (await backendFetchWithSession<CashHandoverSummary[]>(withBook("/api/finance/handovers", activeBookId))) ?? [];
  return (
    <AppShell initialSession={session}>
      <HandoverView
        books={books}
        initialHandovers={handovers}
        canManage={can(session, "finances.manage") && access === "full"}
        currency={session.current_tenant?.finance_currency ?? "CHF"}
      />
    </AppShell>
  );
}
