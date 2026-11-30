import { MobileTenantSettings } from "@/components/mobile/areas/mobile-admin";
import { ResponsiveView } from "@/components/mobile/responsive-view";
import { getTranslations } from "next-intl/server";
import { redirect } from "next/navigation";

import { ExternalSourcesSettings, type ExternalConnection, type ExternalProvider } from "@/components/settings/external-sources-settings";
import { AppShell } from "@/components/ui/app-shell";
import { backendFetchWithSession, requireSession } from "@/lib/api/server";
import { can } from "@/lib/permissions";

// Externe Quellen (eCamp, hocX 1.7, Design 2026-11-29): Verbindungen des Vereins, eigenes Recht integrations.manage
// (backend routes/external_sources.py).
export default async function TenantExternalSourcesPage() {
  const session = await requireSession();
  if (!can(session, "integrations.manage")) {
    redirect("/");
  }
  const [tTenant, connections, providers] = await Promise.all([
    getTranslations("tenantSettings"),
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
          // Kopf mit Titel und Aktionen rendert ExternalSourcesSettings selbst (Design 2026-11-29)
          <section className="panel">{content}</section>
        }
      />
    </AppShell>
  );
}
