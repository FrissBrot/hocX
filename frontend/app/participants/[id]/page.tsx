import { notFound, redirect } from "next/navigation";

import { PersonAssignmentsSection } from "@/components/participants/person-assignments-section";
import { PersonPage } from "@/components/participants/person-page";
import { MemberBillingCard } from "@/components/partners/member-billing-card";
import { AppShell } from "@/components/ui/app-shell";
import { backendFetchWithSession, requireSession } from "@/lib/api/server";
import { can, featureAccess } from "@/lib/permissions";
import { finesEnabled } from "@/lib/fines-access";
import type { FineTariffGroup, ParticipantInvite, ParticipantSummary, ProfileAssignment, RoleRead, TemplateSummary, UserMfaOverview } from "@/types/api";

const UUID_PATTERN = /^[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}$/i;

/** Personenseite (Konzept «Personen an einem Ort»): Stammdaten, Mitgliedschaft, Tarif, Login und
 * Rollen einer Person. Die Rechte prüft das Backend je Aktion; hier nur die Benutzerführung. */
export default async function PersonDetailPage({ params }: { params: Promise<{ id: string }> }) {
  const { id } = await params;
  const session = await requireSession();
  if (!can(session, "participants.read")) {
    redirect("/");
  }
  if (!UUID_PATTERN.test(id)) {
    notFound();
  }
  const access = can(session, "access.manage");
  // Tarif der Person gehört zum Bussen-System: ohne Bussen (1.15) weder Spalte, Filter noch Feld
  const financeRead = can(session, "finances.read") && featureAccess(session, "finance") !== "none" && finesEnabled(session);
  const financeManage = can(session, "fines.manage") && featureAccess(session, "finance") === "full";
  const encoded = encodeURIComponent(id);

  const [person, templates, assigned, roles, tariffs, invites, assignments] = await Promise.all([
    backendFetchWithSession<ParticipantSummary>(`/api/participants/${encoded}`),
    backendFetchWithSession<TemplateSummary[]>("/api/templates"),
    backendFetchWithSession<TemplateSummary[]>(`/api/participants/${encoded}/templates`),
    access ? backendFetchWithSession<RoleRead[]>("/api/roles") : Promise.resolve(null),
    financeRead ? backendFetchWithSession<FineTariffGroup[]>("/api/todo-fines/tariffs") : Promise.resolve(null),
    access ? backendFetchWithSession<ParticipantInvite[]>("/api/participants/invites") : Promise.resolve(null),
    // Funktionen und Zuweisungen aus Profil-Listen (1.17, P3), mit Verlauf; Sicht je Liste prüft das Backend
    backendFetchWithSession<ProfileAssignment[]>(`/api/participants/${encoded}/assignments?history=true`),
  ]);
  if (!person) {
    notFound();
  }
  // Zahler-Zuordnung (1.19): lesen mit finances.read + partners.read und den Features invoicing + business_partners
  const payerRead = can(session, "finances.read") && can(session, "partners.read") && featureAccess(session, "invoicing") !== "none";
  const payerWrite = payerRead && can(session, "finances.manage") && featureAccess(session, "invoicing") === "full"
    && featureAccess(session, "business_partners") === "full";
  // Karte «Beiträge und Rechnungen» (Mockup Nr. 96): Rechnungen mit finances.read + invoicing, Zahler-Zeile zusätzlich partners.read
  const billingRead = can(session, "finances.read") && featureAccess(session, "invoicing") !== "none";
  // MFA-Status nur für Konten mit Login (Höherberechtigte liefern 403 -> kein Status)
  const mfa = access && person.login_enabled
    ? await backendFetchWithSession<UserMfaOverview>(`/api/users/${encoded}/mfa`)
    : null;

  return (
    <AppShell initialSession={session}>
      <PersonPage
        initialPerson={person}
        templates={templates ?? []}
        initialTemplateIds={(assigned ?? []).map((template) => template.id)}
        roles={roles ?? []}
        tariffs={tariffs ?? []}
        initialInvite={(invites ?? []).find((invite) => invite.participant_id === person.id) ?? null}
        initialMfa={mfa}
        permissions={{
          access, financeRead, financeManage, dataExport: can(session, "participants.export"),
          integrations: can(session, "integrations.manage") && can(session, "participants.manage"),
          templates: can(session, "meetings.read"),
          contactDetails: can(session, "participants.contact_details"),
          contactEdit: can(session, "participants.contact_details") && can(session, "participants.manage"),
        }}
        actorPermissions={session.permissions ?? []}
        actorAssignedOnly={session.assigned_only ?? []}
        enabledFeatures={session.current_tenant?.enabled_features ?? []}
        ownUserId={session.user?.id ?? null}
        tenantRequiresMfa={Boolean(session.current_tenant?.require_mfa)}
        payerSection={billingRead ? (
          <MemberBillingCard member={{ id: person.id, name: person.display_name }} payerRead={payerRead} payerWrite={payerWrite} />
        ) : null}
        assignmentsSection={assignments ? (
          <PersonAssignmentsSection rows={assignments} canEdit={can(session, "meetings.edit")} personId={id} />
        ) : null}
      />
    </AppShell>
  );
}
