import { redirect } from "next/navigation";

import { ArchiveView } from "@/components/finances/archive-view";
import { AppShell } from "@/components/ui/app-shell";
import { backendFetchWithSession, requireSession } from "@/lib/api/server";
import { resolveActiveBook, withBook } from "@/lib/finances/book";
import { can, featureAccess } from "@/lib/permissions";
import type { FinanceBook } from "@/types/api";
import type { ArchiveBatch } from "@/types/finance-archive";

// Kasse › Archiv (1.19 B0): importierte alte Buchhaltungen (Excel/CSV) als read-only Archiv. Lesen mit finances.read
// und Feature finance (auch reines Kassenbuch, auch Revisor); Import/Löschen mit finances.manage. Das Backend prüft alles.
export default async function FinanceArchivePage({ searchParams }: { searchParams: Promise<{ book?: string }> }) {
  const session = await requireSession();
  const access = featureAccess(session, "finance");
  if (!can(session, "finances.read") || access === "none") redirect("/");
  const books = (await backendFetchWithSession<FinanceBook[]>("/api/finance/books")) ?? [];
  const activeBookId = resolveActiveBook(books, (await searchParams).book)?.id ?? null;
  const batches = (await backendFetchWithSession<ArchiveBatch[]>(withBook("/api/finance/archive", activeBookId))) ?? [];
  return (
    <AppShell initialSession={session}>
      <ArchiveView
        books={books}
        initialBatches={batches}
        canManage={can(session, "finances.manage") && access === "full"}
        currency={session.current_tenant?.finance_currency ?? "CHF"}
      />
    </AppShell>
  );
}
