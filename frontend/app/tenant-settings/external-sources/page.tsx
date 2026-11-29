import { MobileTenantSettings } from "@/components/mobile/areas/mobile-admin";
import { ResponsiveView } from "@/components/mobile/responsive-view";
import { getTranslations } from "next-intl/server";
import { redirect } from "next/navigation";

import { ExternalSourcesSettings, type ExternalConnection, type ExternalProvider } from "@/components/settings/external-sources-settings";
import { AppShell } from "@/components/ui/app-shell";
import { backendFetchWithSession, requireSession } from "@/lib/api/server";
import { can } from "@/lib/permissions";

// Externe Quellen (eCamp, hocX 1.7): Verbindungen des Vereins, eigenes Recht integrations.manage
// (backend routes/external_sources.py).
export default async function TenantExternalSourcesPage() {
  const session = await requireSession();
  if (!can(session, "integrations.manage")) {
    redirect("/");
  }
  const [t, tTenant, tSources, connections, providers] = await Promise.all([
    getTranslations("nav"),
    getTranslations("tenantSettings"),
    getTranslations("tenantSettings.externalSources"),
    backendFetchWithSession<ExternalConnection[]>("/api/integrations/connections"),
    backendFetchWithSession<ExternalProvider[]>("/api/integrations/providers"),
  ]);
  const content = <ExternalSourcesSettings initialConnections={connections ?? []} providers={providers ?? []} />;

  return (
    <AppShell initialSession={session}>
      <ResponsiveView
        mobile={
          <MobileTenantSettings title={tTenant("pageTitle")}>
            <div className="mobile-section">{content}</div>
          </MobileTenantSettings>
        }
        desktop={
          <section className="panel">
            <div className="section-stack">
              <div className="page-header">
                <div>
                  <div className="eyebrow">{tSources("eyebrow")}</div>
                  <h1 className="page-title">{t("externalSources")}</h1>
                  <p className="muted">{tSources("intro")}</p>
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
