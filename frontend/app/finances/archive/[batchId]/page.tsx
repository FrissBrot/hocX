import { notFound, redirect } from "next/navigation";

import { ArchiveYearView } from "@/components/finances/archive-year-view";
import { AppShell } from "@/components/ui/app-shell";
import { backendFetchWithSession, requireSession } from "@/lib/api/server";
import { can, featureAccess } from "@/lib/permissions";
import type { FinanceBook } from "@/types/api";
import type { ArchiveBatchDetail } from "@/types/finance-archive";

// Kasse › Archiv › Archivjahr (1.19 B0): alle Zeilen eines Imports mit Auffälligkeiten;
// Ersetzen/Löschen nur mit finances.manage (das Backend prüft alles).
export default async function FinanceArchiveYearPage({ params }: { params: Promise<{ batchId: string }> }) {
  const session = await requireSession();
  const access = featureAccess(session, "finance");
  if (!can(session, "finances.read") || access === "none") redirect("/");
  const { batchId } = await params;
  if (!/^[0-9a-f-]{36}$/i.test(batchId)) notFound();
  const [books, detail] = await Promise.all([
    backendFetchWithSession<FinanceBook[]>("/api/finance/books"),
    backendFetchWithSession<ArchiveBatchDetail>(`/api/finance/archive/${batchId}`),
  ]);
  if (!detail) notFound();
  return (
    <AppShell initialSession={session}>
      <ArchiveYearView
        books={books ?? []}
        detail={detail}
        canManage={can(session, "finances.manage") && access === "full"}
      />
    </AppShell>
  );
}
