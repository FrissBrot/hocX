import { redirect } from "next/navigation";

import { SupplierInvoicesView } from "@/components/finances/supplier-invoices-view";
import { AppShell } from "@/components/ui/app-shell";
import { backendFetchWithSession, requireSession } from "@/lib/api/server";
import { can, featureAccess } from "@/lib/permissions";
import { resolveActiveBook, withBook } from "@/lib/finances/book";
import type { FinanceAccount, FinanceBook, SupplierInvoiceListResponse } from "@/types/api";

// Kasse › Lieferantenrechnungen (Kreditoren, 1.19 GP6): offene Posten, Erfassen mit Beleg, Übernahme in den
// Zahlungsauftrag. Lesen mit finances.read und den Features finance + business_partners; das Backend prüft alles selbst
// und ist je Buch gefiltert (?book=).
export default async function FinanceSupplierInvoicesPage({ searchParams }: { searchParams: Promise<{ book?: string }> }) {
  const session = await requireSession();
  const finance = featureAccess(session, "finance");
  const partners = featureAccess(session, "business_partners");
  if (!can(session, "finances.read") || finance === "none" || partners === "none") redirect("/");
  const books = (await backendFetchWithSession<FinanceBook[]>("/api/finance/books")) ?? [];
  const activeBookId = resolveActiveBook(books, (await searchParams).book)?.id ?? null;
  const [list, accounts] = await Promise.all([
    backendFetchWithSession<SupplierInvoiceListResponse>(withBook("/api/finance/supplier-invoices", activeBookId)),
    backendFetchWithSession<FinanceAccount[]>(withBook("/api/finance/accounts", activeBookId)),
  ]);
  const empty: SupplierInvoiceListResponse = {
    items: [], total: 0, four_eyes: false, filter_counts: {},
    summary: { open_count: 0, open_rappen: 0, due_week_count: 0, due_week_rappen: 0, overdue_count: 0, overdue_rappen: 0,
      paid_year_count: 0, paid_year_rappen: 0, to_approve_count: 0 },
  };
  return (
    <AppShell initialSession={session}>
      <SupplierInvoicesView
        books={books}
        initialList={list ?? empty}
        accounts={accounts ?? []}
        currency={session.current_tenant?.finance_currency ?? "CHF"}
        canWrite={can(session, "finances.manage") && can(session, "partners.read") && finance === "full" && partners === "full"}
        canSettings={can(session, "settings.manage") && finance === "full"}
        loadFailed={list === null}
      />
    </AppShell>
  );
}
