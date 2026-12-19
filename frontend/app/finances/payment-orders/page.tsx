import { redirect } from "next/navigation";

import { PaymentOrdersView } from "@/components/finances/payment-orders-view";
import { AppShell } from "@/components/ui/app-shell";
import { backendFetchWithSession, requireSession } from "@/lib/api/server";
import { can, featureAccess } from "@/lib/permissions";
import { resolveActiveBook, withBook } from "@/lib/finances/book";
import type { FinanceAccount, FinanceBook, PaymentOrderListResponse } from "@/types/api";

// Kasse › Zahlungsaufträge (Paket 9, 1.18): ausgehende Zahlungen zusammenstellen und als
// pain.001-Datei (ISO 20022) herunterladen, die der Nutzer selbst ins E-Banking hochlädt. hocX
// sendet nichts an die Bank. Lesen mit finances.read und Feature finance (beide Methoden); das
// Backend prüft alles selbst und ist je Buch gefiltert (?book=).
export default async function FinancePaymentOrdersPage({ searchParams }: { searchParams: Promise<{ book?: string }> }) {
  const session = await requireSession();
  const access = featureAccess(session, "finance");
  if (!can(session, "finances.read") || access === "none") redirect("/");
  const books = (await backendFetchWithSession<FinanceBook[]>("/api/finance/books")) ?? [];
  const activeBookId = resolveActiveBook(books, (await searchParams).book)?.id ?? null;
  const [list, accounts] = await Promise.all([
    backendFetchWithSession<PaymentOrderListResponse>(withBook("/api/finance/payment-orders", activeBookId)),
    backendFetchWithSession<FinanceAccount[]>(withBook("/api/finance/accounts", activeBookId)),
  ]);
  return (
    <AppShell initialSession={session}>
      <PaymentOrdersView
        books={books}
        initialList={list ?? { orders: [] }}
        accounts={accounts ?? []}
        currency={session.current_tenant?.finance_currency ?? "CHF"}
        canWrite={can(session, "finances.manage") && access === "full"}
      />
    </AppShell>
  );
}
