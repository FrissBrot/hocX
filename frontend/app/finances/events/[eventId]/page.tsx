import { notFound, redirect } from "next/navigation";

import { EventSettlementView } from "@/components/finances/event-settlement-view";
import { AppShell } from "@/components/ui/app-shell";
import { backendFetchWithSession, requireSession } from "@/lib/api/server";
import { can, featureAccess } from "@/lib/permissions";
import type { EventSettlement, LedgerCategory } from "@/types/api";

const UUID_PATTERN = /^[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}$/i;

/** Abrechnung je Termin (1.16): Rechte wie die Kasse (finances.read, auch im Nur-Lesen-Abo); den
 * Termin muss die Person sehen dürfen - das prüft das Backend (sonst 404). Eine Ansicht für
 * Desktop und Smartphone (nur lesend). */
export default async function EventSettlementPage({ params }: { params: Promise<{ eventId: string }> }) {
  const { eventId } = await params;
  const session = await requireSession();
  if (!can(session, "finances.read") || featureAccess(session, "finance") === "none") redirect("/");
  if (!UUID_PATTERN.test(eventId)) notFound();
  const [settlement, categories] = await Promise.all([
    backendFetchWithSession<EventSettlement>(`/api/finance/events/${encodeURIComponent(eventId)}/settlement`),
    backendFetchWithSession<LedgerCategory[]>("/api/finance/categories").then((value) => value ?? []),
  ]);
  if (!settlement) notFound();
  return (
    <AppShell initialSession={session}>
      <EventSettlementView
        settlement={settlement}
        categories={categories}
        canWrite={can(session, "finances.manage") && featureAccess(session, "finance") === "full"}
      />
    </AppShell>
  );
}
