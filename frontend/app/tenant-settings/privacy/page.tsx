import { MobileTenantSettings } from "@/components/mobile/areas/mobile-admin";
import { ResponsiveView } from "@/components/mobile/responsive-view";
import { getTranslations } from "next-intl/server";
import { redirect } from "next/navigation";

import type { DpaState } from "@/components/settings/dpa-section";
import { PrivacySettings, type PrivacySettingsState } from "@/components/settings/privacy-settings";
import { AppShell } from "@/components/ui/app-shell";
import { RouteTabs } from "@/components/ui/route-tabs";
import { privacyTabs } from "@/components/ui/section-tabs";
import { backendFetchWithSession, requireSession } from "@/lib/api/server";
import { can } from "@/lib/permissions";
import { ContextVisibilityModule } from "@/types/api";

// Datenschutz-Einstellungen des aktiven Mandanten (nur Mandanten-Admins).
export default async function TenantPrivacyPage({ searchParams }: { searchParams: Promise<Record<string, string | string[] | undefined>> }) {
  // ?dpa=review (Popup «Ansehen und annehmen», Mail): Vertragstext gleich geöffnet
  const dpaReview = (await searchParams).dpa === "review";
  const session = await requireSession();
  if (!can(session, "settings.manage")) {
    redirect("/");
  }
  const [t, tTenant, tSettings, state, fileVisibility, dpa] = await Promise.all([
    getTranslations("nav"),
    getTranslations("tenantSettings"),
    getTranslations("settings"),
    backendFetchWithSession<PrivacySettingsState>("/api/privacy-settings"),
    // Kontext-Freigaben (Plan «Berechtigungen», Phase 5)
    backendFetchWithSession<ContextVisibilityModule[]>("/api/context-visibility"),
    // Auftragsbearbeitungsvertrag (LEG-003): Stand, aktuelle Version, Verlauf
    backendFetchWithSession<DpaState>("/api/dpa"),
  ]);
  const content = state ? <PrivacySettings initialState={state} fileVisibility={fileVisibility} dpa={dpa} dpaReview={dpaReview} /> : null;

  return (
    <AppShell initialSession={session}>
      <ResponsiveView
        mobile={<MobileTenantSettings title={tTenant("pageTitle")}><div className="mobile-section">{content}</div></MobileTenantSettings>}
        desktop={
          <>
          <section className="panel">
            <div className="section-stack">
              <div className="page-header">
                <div>
                  <h1 className="page-title">{t("privacy")}</h1>
                  <p className="muted">{tSettings("hub.cards.privacy.description")}</p>
                </div>
              </div>
              <RouteTabs tabs={privacyTabs(t)} activeHref="/tenant-settings/privacy" variant="pill" />
              {content}
            </div>
          </section>
          </>
        }
      />
    </AppShell>
  );
}
