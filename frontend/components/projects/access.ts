import { can, featureAccess } from "@/lib/permissions";
import type { SessionInfo } from "@/types/api";

import type { ProjectAccess } from "./types";

/**
 * Rechte und Abo für die Projekt-Oberfläche (nur Benutzerführung, das Backend prüft jede Abfrage).
 * Vereins-Sicht «Anlässe»: ohne Zeiterfassung und ohne Verrechnung gibt es weder Stunden noch Kunden-Aufträge -
 * die Liste zeigt dann die Spalten eines Anlasses (Datum, Ort, Leitung, Budget) und heisst «Anlässe».
 */
export function projectAccess(session: Pick<SessionInfo, "permissions" | "current_tenant"> | null): ProjectAccess {
  const time = featureAccess(session, "time_tracking") !== "none";
  const billing = featureAccess(session, "project_billing") !== "none";
  return {
    manage: can(session, "projects.manage") && featureAccess(session, "projects") === "full",
    meetingsRead: can(session, "meetings.read"),
    meetingsEdit: can(session, "meetings.edit"),
    financesRead: can(session, "finances.read"),
    accounting: can(session, "finances.read") && featureAccess(session, "accounting") !== "none",
    billingRead: billing && (can(session, "billing.manage") || can(session, "finances.read")),
    billingManage: can(session, "billing.manage") && featureAccess(session, "project_billing") === "full" && featureAccess(session, "invoicing") === "full",
    partners: can(session, "partners.read") && featureAccess(session, "business_partners") !== "none",
    time: time && (can(session, "time.track") || can(session, "time.approve") || can(session, "time.read_all")),
    timeTrack: featureAccess(session, "time_tracking") === "full" && can(session, "time.track"),
    participantsRead: can(session, "participants.read"),
    eventView: isEventView(session),
  };
}

/** Vereins-Sicht: weder Zeiterfassung noch Verrechnung gebucht (Navigation «Anlässe»). */
export function isEventView(session: Pick<SessionInfo, "current_tenant"> | null): boolean {
  return featureAccess(session, "time_tracking") === "none" && featureAccess(session, "project_billing") === "none";
}
