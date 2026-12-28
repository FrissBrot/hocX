import { redirect } from "next/navigation";
import { getTranslations } from "next-intl/server";

import { PartnerListView } from "@/components/partners/partner-list-view";
import type { PartnerListResponse } from "@/components/partners/partner-types";
import { AppShell } from "@/components/ui/app-shell";
import { FeatureNotice } from "@/components/ui/feature-notice";
import { backendFetchWithSession, requireSession } from "@/lib/api/server";
import { can, featureAccess } from "@/lib/permissions";

import { partnerAccess } from "@/components/partners/partner-access";

// Stammdaten › Geschäftspartner (1.19 GP2-UI, Brief Nr. 51): Lesen mit partners.read und Feature
// business_partners. Ohne Feature erscheint die Seite nicht in der Navigation; direkt aufgerufen nur der Hinweis.
export default async function PartnersPage({ searchParams }: { searchParams: Promise<{ view?: string }> }) {
  const session = await requireSession();
  if (!can(session, "partners.read")) redirect("/");
  const feature = featureAccess(session, "business_partners");
  if (feature === "none") {
    const t = await getTranslations("partners");
    return (
      <AppShell initialSession={session}>
        <div className="grid">
          <h1 className="page-title">{t("title")}</h1>
          <FeatureNotice feature="business_partners" access={feature} />
        </div>
      </AppShell>
    );
  }
  const access = partnerAccess(session);
  const initial = await backendFetchWithSession<PartnerListResponse>("/api/partners?limit=200&status=active");
  const { view } = await searchParams;
  return (
    <AppShell initialSession={session}>
      <FeatureNotice feature="business_partners" access={feature} />
      <PartnerListView
        initial={initial}
        access={access}
        payersVisible={access.financeRead}
        initialView={view === "payers" ? "payers" : "partners"}
      />
    </AppShell>
  );
}
