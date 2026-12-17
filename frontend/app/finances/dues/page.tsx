import { redirect } from "next/navigation";

import { DuesView } from "@/components/finances/dues-view";
import { AppShell } from "@/components/ui/app-shell";
import { backendFetchWithSession, requireSession } from "@/lib/api/server";
import { can, featureAccess } from "@/lib/permissions";
import { resolveActiveBook, withBook } from "@/lib/finances/book";
import type { DuesRunListResponse, DuesTypeListResponse, FinanceBook } from "@/types/api";

// Kasse › Beiträge (F5, 1.18): Beitragsarten und Rechnungslauf. Lesen mit finances.read und Feature
// «invoicing» (Beiträge laufen unter demselben Feature wie die Rechnungen); je Buch gefiltert (?book=).
export default async function FinanceDuesPage({ searchParams }: { searchParams: Promise<{ book?: string }> }) {
  const session = await requireSession();
  if (!can(session, "finances.read") || featureAccess(session, "invoicing") === "none") redirect("/");
  const books = (await backendFetchWithSession<FinanceBook[]>("/api/finance/books")) ?? [];
  const activeBookId = resolveActiveBook(books, (await searchParams).book)?.id ?? null;
  const [types, runs] = await Promise.all([
    backendFetchWithSession<DuesTypeListResponse>(withBook("/api/finance/dues/types", activeBookId)),
    backendFetchWithSession<DuesRunListResponse>(withBook("/api/finance/dues/runs", activeBookId)),
  ]);
  return (
    <AppShell initialSession={session}>
      <DuesView
        books={books}
        initialTypes={types?.dues_types ?? []}
        initialRuns={runs?.runs ?? []}
        currency={session.current_tenant?.finance_currency ?? "CHF"}
        canWrite={can(session, "finances.manage")}
      />
    </AppShell>
  );
}
