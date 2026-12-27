import { notFound, redirect } from "next/navigation";

import { ArchiveYearView } from "@/components/finances/archive-year-view";
import { AppShell } from "@/components/ui/app-shell";
import { backendFetchWithSession, requireSession } from "@/lib/api/server";
import { can, featureAccess } from "@/lib/permissions";
import type { FinanceBook } from "@/types/api";
import type { ArchiveBatchDetail } from "@/types/finance-archive";

// Kasse › Archiv › Archivjahr (1.19 B0): alle Zeilen eines Imports mit Auffälligkeiten, nur lesen.
export default async function FinanceArchiveYearPage({ params }: { params: Promise<{ batchId: string }> }) {
  const session = await requireSession();
  if (!can(session, "finances.read") || featureAccess(session, "finance") === "none") redirect("/");
  const { batchId } = await params;
  if (!/^[0-9a-f-]{36}$/i.test(batchId)) notFound();
  const [books, detail] = await Promise.all([
    backendFetchWithSession<FinanceBook[]>("/api/finance/books"),
    backendFetchWithSession<ArchiveBatchDetail>(`/api/finance/archive/${batchId}`),
  ]);
  if (!detail) notFound();
  return (
    <AppShell initialSession={session}>
      <ArchiveYearView books={books ?? []} detail={detail} />
    </AppShell>
  );
}
