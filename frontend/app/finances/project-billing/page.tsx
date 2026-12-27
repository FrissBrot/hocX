import { redirect } from "next/navigation";

import { ProjectBillingView } from "@/components/finances/project-billing-view";
import { AppShell } from "@/components/ui/app-shell";
import { backendFetchWithSession, requireSession } from "@/lib/api/server";
import { can, featureAccess } from "@/lib/permissions";
import type { FinanceBook, FinanceProjectOption } from "@/types/api";

// Kasse › Projekte verrechnen (1.19 P8): Nachkalkulation, Positionen von Hand und «Verrechnen» je Projekt.
// Lesen mit «Verrechnung verwalten» oder «Finanzen ansehen» und Feature project_billing; das Backend prüft jede
// Abfrage selbst (Projekt sichtbar, Mandant). Später zusätzlich als Reiter «Finanzen» der Projektakte.
export default async function FinanceProjectBillingPage({ searchParams }: { searchParams: Promise<{ project?: string }> }) {
  const session = await requireSession();
  const access = featureAccess(session, "project_billing");
  if ((!can(session, "billing.manage") && !can(session, "finances.read")) || access === "none" || featureAccess(session, "projects") === "none") {
    redirect("/");
  }
  const projectId = (await searchParams).project;
  const [books, options] = await Promise.all([
    backendFetchWithSession<FinanceBook[]>("/api/finance/books").then((v) => v ?? []).catch(() => []),
    projectId
      ? backendFetchWithSession<FinanceProjectOption[]>(`/api/finance/project-options?project_id=${encodeURIComponent(projectId)}`).catch(() => null)
      : Promise.resolve(null),
  ]);
  return (
    <AppShell initialSession={session}>
      <ProjectBillingView
        books={books}
        currency={session.current_tenant?.finance_currency ?? "CHF"}
        canManage={can(session, "billing.manage") && access === "full" && featureAccess(session, "invoicing") === "full"}
        initialProject={options && options.length > 0 ? options[0] : null}
      />
    </AppShell>
  );
}
