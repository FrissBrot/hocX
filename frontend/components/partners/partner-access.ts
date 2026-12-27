import type { PartnerAccess } from "@/components/partners/partner-types";
import { can, featureAccess } from "@/lib/permissions";
import type { SessionInfo } from "@/types/api";

/** Rechte und Features der Partnerseiten (nur Benutzerführung; das Backend prüft jeden Aufruf selbst). */
export function partnerAccess(session: SessionInfo): PartnerAccess {
  const partners = featureAccess(session, "business_partners");
  const invoicing = featureAccess(session, "invoicing");
  return {
    manage: can(session, "partners.manage") && partners === "full",
    contactDetails: can(session, "participants.contact_details"),
    financeRead: can(session, "finances.read") && invoicing !== "none",
    financeManage: can(session, "finances.manage") && invoicing === "full" && partners === "full",
    supplierRead: can(session, "finances.read") && featureAccess(session, "finance") !== "none",
    projects: can(session, "projects.read") && featureAccess(session, "projects") !== "none",
    participants: can(session, "participants.read"),
    dataExport: can(session, "participants.export"),
  };
}
