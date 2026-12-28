import { redirect } from "next/navigation";

import { EventManager } from "@/components/events/event-manager";
import { MobileEvents } from "@/components/mobile/mobile-events";
import { ResponsiveView } from "@/components/mobile/responsive-view";
import { AppShell } from "@/components/ui/app-shell";
import { backendFetchWithSession, requireSession } from "@/lib/api/server";
import { EventSummary, ParticipantSummary } from "@/types/api";
import { can, featureAccess } from "@/lib/permissions";
import { nameOnlyParticipants, type ParticipantName } from "@/lib/participants/name-only";

export default async function EventsPage() {
  const session = await requireSession();
  const canWrite = can(session, "meetings.edit");

  // Lesen reicht für die Ansicht (wie API und Kalender-Abo); Bearbeiten nur mit meetings.edit.
  if (!can(session, "meetings.read")) {
    redirect("/");
  }

  // Personen: mit participants.read die Mitgliederliste (auch für die Auswahl), sonst die Namen der
  // in Terminen eingetragenen Personen - Leser sahen vorher «2» neben «Niemand ausgewählt» (A-5).
  const [events, participants] = await Promise.all([
    backendFetchWithSession<EventSummary[]>("/api/events"),
    can(session, "participants.read")
      ? backendFetchWithSession<ParticipantSummary[]>("/api/participants?limit=500")
      : backendFetchWithSession<ParticipantName[]>("/api/events/people").then(nameOnlyParticipants),
  ]);

  // Abrechnung je Termin (1.16): Knopf im Termin-Dialog nur mit Kassenrecht
  const canSeeSettlement = can(session, "finances.read") && featureAccess(session, "finance") !== "none";

  return (
    <AppShell initialSession={session}>
      <ResponsiveView
        mobile={<MobileEvents initialEvents={events ?? []} participants={participants ?? []} canEdit={canWrite} canPickPeople={can(session, "participants.read")} canSeeSettlement={canSeeSettlement} />}
        desktop={
          <section className="panel">
            <EventManager
              initialEvents={events ?? []}
              availableParticipants={participants ?? []}
              tenantName={session.current_tenant?.name ?? null}
              canEdit={canWrite}
              canManageCycles={can(session, "templates.manage")}
              canManageSettings={can(session, "settings.manage")}
              canSeeActivities={can(session, "photos.read")}
              canManageActivities={can(session, "time_markers.manage")}
              canPickPeople={can(session, "participants.read")}
              canSeeSettlement={canSeeSettlement}
              canSendInvitation={can(session, "meetings.edit")}
              canTakeOverTodos={can(session, "meetings.edit")}
            />
          </section>
        }
      />
    </AppShell>
  );
}
