import { MobileLists } from "@/components/mobile/areas/mobile-lists";
import { ResponsiveView } from "@/components/mobile/responsive-view";
import { redirect } from "next/navigation";

import { ListManager } from "@/components/lists/list-manager";
import { AppShell } from "@/components/ui/app-shell";
import { backendFetchAllPagesWithSession, backendFetchWithSession, requireSession } from "@/lib/api/server";
import {
  EventSummary,
  ListCircleBinding,
  ParticipantSummary,
  StructuredListDefinition,
  StructuredListEntry,
} from "@/types/api";
import { can } from "@/lib/permissions";

export default async function ListsPage({ searchParams }: { searchParams: Promise<{ open?: string }> }) {
  const session = await requireSession();
  const { open } = await searchParams;
  const canWrite = can(session, "meetings.edit");

  if (!canWrite) {
    redirect("/");
  }

  // Einträge aller Listen in einem Aufruf (Audit 07, C6: vorher ein Request je Liste).
  const [lists, entriesByList, participants, events, circleBindings] = await Promise.all([
    backendFetchWithSession<StructuredListDefinition[]>("/api/lists"),
    backendFetchWithSession<Record<string, StructuredListEntry[]>>("/api/list-entries"),
    backendFetchWithSession<ParticipantSummary[]>("/api/participants?include_former=true&limit=2000"),
    // Alle Seiten: GET /api/events liefert pro Aufruf nur die neusten Termine, ältere fehlten sonst
    // in der Terminauswahl der Listen.
    backendFetchAllPagesWithSession<EventSummary>("/api/events"),
    // Kreise aus Listen (1.16): Kennzeichen «steuert Lesekreise» und MFA-Hinweis
    backendFetchWithSession<ListCircleBinding[]>("/api/list-circle-bindings"),
  ]);

  const initialEntriesByList = Object.fromEntries((lists ?? []).map((definition) => [definition.id, entriesByList?.[definition.id] ?? []]));

  return (
    <AppShell initialSession={session}>
      <ResponsiveView
        mobile={<MobileLists initialLists={lists ?? []} initialEntriesByList={initialEntriesByList} participants={participants ?? []} events={events ?? []} autoOpenId={open ?? null} />}
        desktop={
          <>
          <section className="panel lists-page">
            <ListManager
              initialLists={lists ?? []}
              initialEntriesByList={initialEntriesByList}
              availableParticipants={participants ?? []}
              availableEvents={events ?? []}
              autoOpenId={open ?? null}
              canEditHistory={can(session, "history.edit")}
              circleBindings={circleBindings ?? []}
              canManageCircles={can(session, "reading_circles.manage")}
            />
          </section>
          </>
        }
      />
    </AppShell>
  );
}
