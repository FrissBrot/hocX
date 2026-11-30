import { MobileTenantSettings } from "@/components/mobile/areas/mobile-admin";
import { ResponsiveView } from "@/components/mobile/responsive-view";
import { getTranslations } from "next-intl/server";
import { redirect } from "next/navigation";

import type { DpaState } from "@/components/settings/dpa-section";
import { PrivacySettings, type PrivacySettingsState } from "@/components/settings/privacy-settings";
import type { RetentionPolicy, RetentionProposal } from "@/components/settings/retention-settings";
import type { TenantDataExport } from "@/components/settings/tenant-data-export";
import { AppShell } from "@/components/ui/app-shell";
import { backendFetchWithSession, requireSession } from "@/lib/api/server";
import { can } from "@/lib/permissions";
import { ContextVisibilityModule } from "@/types/api";

type SearchParams = Promise<Record<string, string | string[] | undefined>>;

// Datenschutz-Einstellungen des aktiven Mandanten (nur Mandanten-Admins), Design 2026-11-30: Vertrag &
// Hinweise, Sichtbarkeit, Aufbewahrung (früher eigene Seite /tenant-settings/retention) und Gesamtexport.
export default async function TenantPrivacyPage({ searchParams }: { searchParams: SearchParams }) {
  const params = await searchParams;
  // ?dpa=review (Popup «Ansehen und annehmen», Mail): Vertragstext gleich geöffnet
  const dpaReview = params.dpa === "review";
  const initialTab = typeof params.tab === "string" ? params.tab : null;
  const session = await requireSession();
  if (!can(session, "settings.manage")) {
    redirect("/");
  }
  const canExport = can(session, "data.export");
  const [t, tTenant, state, fileVisibility, dpa, retention, proposals, exports] = await Promise.all([
    getTranslations("nav"),
    getTranslations("tenantSettings"),
    backendFetchWithSession<PrivacySettingsState>("/api/privacy-settings"),
    // Kontext-Freigaben (Plan «Berechtigungen», Phase 5)
    backendFetchWithSession<ContextVisibilityModule[]>("/api/context-visibility"),
    // Auftragsbearbeitungsvertrag (LEG-003): Stand, aktuelle Version, Verlauf
    backendFetchWithSession<DpaState>("/api/dpa"),
    // Aufbewahrung (Datenschutz-Audit Paket 8)
    backendFetchWithSession<RetentionPolicy>("/api/retention/policy"),
    backendFetchWithSession<RetentionProposal[]>("/api/retention/proposals"),
    canExport ? backendFetchWithSession<TenantDataExport[]>("/api/tenant-data-exports") : Promise.resolve(null),
  ]);
  const content = state ? (
    <PrivacySettings
      initialState={state}
      fileVisibility={fileVisibility}
      dpa={dpa}
      dpaReview={dpaReview}
      retention={retention}
      proposals={proposals}
      exports={exports}
      canExport={canExport}
      tenantName={session.current_tenant?.name ?? null}
      initialTab={initialTab}
    />
  ) : null;

  return (
    <AppShell initialSession={session}>
      <ResponsiveView
        mobile={<MobileTenantSettings title={tTenant("pageTitle")}><div className="mobile-section">{content}</div></MobileTenantSettings>}
        desktop={
          <section className="panel">
            <div className="section-stack">
              <div className="page-header">
                <div>
                  <h1 className="page-title">{t("privacy")}</h1>
                  <p className="muted">{tTenant("privacy.pageIntro")}</p>
                </div>
              </div>
              {content}
            </div>
          </section>
        }
      />
    </AppShell>
  );
}
