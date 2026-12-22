import { MobileFinances } from "@/components/mobile/areas/mobile-finances";
import { ResponsiveView } from "@/components/mobile/responsive-view";
import { redirect } from "next/navigation";

import { AppShell } from "@/components/ui/app-shell";
import { FinancesView } from "@/components/finances/finances-view";
import { backendFetchWithSession, requireSession } from "@/lib/api/server";
import { FinanceAccount, FinanceBook, OpenFinesSummary, TodoFineListItem } from "@/types/api";
import { can, featureAccess } from "@/lib/permissions";
import { finesEnabled, todoFinesEnabled } from "@/lib/fines-access";
import { resolveActiveBook, withBook } from "@/lib/finances/book";

export default async function FinancesPage({ searchParams }: { searchParams: Promise<{ book?: string }> }) {
  const session = await requireSession();
  const hasFinanceRole = can(session, "finances.read");
  const hasFinanceFeature = featureAccess(session, "finance") !== "none";
  if (!hasFinanceRole || !hasFinanceFeature) redirect("/");
  // Finanzbücher (FB, 1.18): aktives Buch aus ?book= (sonst Standard); scoped alle Finanz-Abrufe
  const books = (await backendFetchWithSession<FinanceBook[]>("/api/finance/books")) ?? [];
  const activeBook = resolveActiveBook(books, (await searchParams).book);
  const activeBookId = activeBook?.id ?? null;

  // Zähler am Reiter «Bussen»: offene Präsenz-Bussen (serverseitig gezählt) plus offene,
  // laufende und strittige Pendenzen-Bussen - dieselbe Zählweise wie der Filter «Offen».
  // Ohne Bussen-System (1.15) gibt es den Reiter nicht: nichts laden.
  const showsFines = finesEnabled(session);
  const [accounts, openSummary, todoFines] = await Promise.all([
    backendFetchWithSession<FinanceAccount[]>(withBook("/api/finance/accounts", activeBookId)).then((value) => value ?? []),
    showsFines ? backendFetchWithSession<OpenFinesSummary>("/api/fines/open-summary") : Promise.resolve(null),
    todoFinesEnabled(session) ? backendFetchWithSession<TodoFineListItem[]>("/api/todo-fines") : Promise.resolve(null),
  ]);
  const openTodoFines = (todoFines ?? []).filter((fine) => fine.status === "pending" || fine.status === "running" || fine.status === "conflict").length;
  const openFineCount = openSummary ? openSummary.count + openTodoFines : null;
  // Eine Währung je Verein, gesetzt in den Mandanten-Einstellungen
  const currency = session.current_tenant?.finance_currency ?? accounts[0]?.currency_label ?? "";

  return (
    <AppShell initialSession={session}>
      <ResponsiveView
        // can() berücksichtigt den Nur-Lesen-Zustand nach einem Downgrade schon (finances.manage ist
        // keine Lese-Berechtigung des Features «finance»): canWrite ist dann false.
        mobile={<MobileFinances initialAccounts={accounts} currency={currency} canWrite={can(session, "finances.manage")} readOnly={featureAccess(session, "finance") === "read_only"} />}
        desktop={
          <FinancesView
            initialAccounts={accounts}
            currency={currency}
            canWrite={can(session, "finances.manage")}
            readOnly={featureAccess(session, "finance") === "read_only"}
            openFineCount={openFineCount}
            books={books}
            showProjects={can(session, "projects.read") && featureAccess(session, "projects") === "full"}
          />
        }
      />
    </AppShell>
  );
}
