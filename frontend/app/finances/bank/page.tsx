import { redirect } from "next/navigation";

import { BankView } from "@/components/finances/bank-view";
import { AppShell } from "@/components/ui/app-shell";
import { backendFetchWithSession, requireSession } from "@/lib/api/server";
import { can, featureAccess } from "@/lib/permissions";
import { resolveActiveBook, withBook } from "@/lib/finances/book";
import type {
  BankImportList,
  BankMoneyAccountList,
  BankSettings,
  FinanceBook,
  LedgerCategory,
} from "@/types/api";

// Kasse › Bankabgleich (F6, 1.18): Kontoauszüge (camt.053/054) importieren, Zahlungen abgleichen,
// Vollautomatik und Erinnerungen. Lesen mit finances.read und Feature «accounting»; das Backend
// prüft alles selbst und ist je Buch gefiltert (?book=).
export default async function FinanceBankPage({ searchParams }: { searchParams: Promise<{ book?: string }> }) {
  const session = await requireSession();
  if (!can(session, "finances.read") || featureAccess(session, "accounting") === "none") redirect("/");
  const books = (await backendFetchWithSession<FinanceBook[]>("/api/finance/books")) ?? [];
  const activeBookId = resolveActiveBook(books, (await searchParams).book)?.id ?? null;
  const [accounts, imports, settings, categories] = await Promise.all([
    backendFetchWithSession<BankMoneyAccountList>(withBook("/api/finance/bank/accounts", activeBookId)),
    backendFetchWithSession<BankImportList>(withBook("/api/finance/bank/imports", activeBookId)),
    backendFetchWithSession<BankSettings>(withBook("/api/finance/bank/settings", activeBookId)),
    backendFetchWithSession<LedgerCategory[]>(withBook("/api/finance/categories", activeBookId)),
  ]);
  return (
    <AppShell initialSession={session}>
      <BankView
        books={books}
        initialAccounts={accounts?.accounts ?? []}
        initialImports={imports?.imports ?? []}
        initialSettings={settings ?? { bank_match_mode: "suggest", reminder_mode: "suggest", reminder_after_days: [10, 30] }}
        categories={categories ?? []}
        currency={session.current_tenant?.finance_currency ?? "CHF"}
        canWrite={can(session, "finances.manage")}
        hasInvoicing={featureAccess(session, "invoicing") !== "none"}
      />
    </AppShell>
  );
}
