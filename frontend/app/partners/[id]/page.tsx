import { notFound, redirect } from "next/navigation";

import { PartnerDetail } from "@/components/partners/partner-detail";
import type { PartnerRead, PartnerSummary } from "@/components/partners/partner-types";
import { AppShell } from "@/components/ui/app-shell";
import { FeatureNotice } from "@/components/ui/feature-notice";
import { backendFetchWithSession, requireSession } from "@/lib/api/server";
import { can, featureAccess } from "@/lib/permissions";

import { partnerAccess } from "@/components/partners/partner-access";

const UUID_PATTERN = /^[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}$/i;

/** Detailseite eines Geschäftspartners (Brief Nr. 52). Fremde oder unbekannte IDs: «nicht gefunden». */
export default async function PartnerDetailPage({ params }: { params: Promise<{ id: string }> }) {
  const { id } = await params;
  const session = await requireSession();
  if (!can(session, "partners.read")) redirect("/");
  const feature = featureAccess(session, "business_partners");
  if (feature === "none") redirect("/partners");
  if (!UUID_PATTERN.test(id)) notFound();
  const encoded = encodeURIComponent(id);
  const [partner, summary] = await Promise.all([
    backendFetchWithSession<PartnerRead>(`/api/partners/${encoded}`),
    backendFetchWithSession<PartnerSummary>(`/api/partners/${encoded}/summary`),
  ]);
  if (!partner) notFound();
  return (
    <AppShell initialSession={session}>
      <FeatureNotice feature="business_partners" access={feature} />
      <PartnerDetail initialPartner={partner} initialSummary={summary} access={partnerAccess(session)} />
    </AppShell>
  );
}
