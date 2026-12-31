import { redirect } from "next/navigation";

import { InvoicesView } from "@/components/finances/invoices-view";
import { AppShell } from "@/components/ui/app-shell";
import { backendFetchWithSession, requireSession } from "@/lib/api/server";
import { can, featureAccess } from "@/lib/permissions";
import { finesEnabled } from "@/lib/fines-access";
import { resolveActiveBook, withBook } from "@/lib/finances/book";
import type { FinanceBook, InvoiceListResponse, OpenFinesSummary } from "@/types/api";

// Kasse › Rechnungen (F4, 1.18): Rechnungen mit QR. Lesen mit finances.read und Feature
// «invoicing»; das Backend prüft alles selbst und ist je Buch gefiltert (?book=).
export default async function FinanceInvoicesPage({ searchParams }: { searchParams: Promise<{ book?: string }> }) {
  const session = await requireSession();
  if (!can(session, "finances.read") || featureAccess(session, "invoicing") === "none") redirect("/");
  const books = (await backendFetchWithSession<FinanceBook[]>("/api/finance/books")) ?? [];
  const activeBookId = resolveActiveBook(books, (await searchParams).book)?.id ?? null;
  const [list, openSummary] = await Promise.all([
    backendFetchWithSession<InvoiceListResponse>(withBook("/api/finance/invoices", activeBookId)),
    finesEnabled(session) ? backendFetchWithSession<OpenFinesSummary>("/api/fines/open-summary") : Promise.resolve(null),
  ]);
  const emptyList: InvoiceListResponse = {
    invoices: [],
    summary: { open_count: 0, open_rappen: 0, overdue_count: 0, overdue_rappen: 0, paid_count: 0, paid_rappen: 0, all_count: 0, status_counts: {} },
  };
  return (
    <AppShell initialSession={session}>
      <InvoicesView
        books={books}
        initialList={list ?? emptyList}
        currency={session.current_tenant?.finance_currency ?? "CHF"}
        canWrite={can(session, "finances.manage")}
        openFineCount={openSummary ? openSummary.count : null}
        showProjects={can(session, "projects.read") && featureAccess(session, "projects") === "full"}
        showPartners={can(session, "partners.read") && featureAccess(session, "business_partners") === "full"}
      />
    </AppShell>
  );
}
