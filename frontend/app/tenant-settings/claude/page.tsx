import { MobileTenantSettings } from "@/components/mobile/areas/mobile-admin";
import { ResponsiveView } from "@/components/mobile/responsive-view";
import { getTranslations } from "next-intl/server";
import { redirect } from "next/navigation";

import { TenantClaudeSettings } from "@/components/claude-access/tenant-claude-settings";
import { AppShell } from "@/components/ui/app-shell";
import { DocsLink } from "@/components/ui/help-popover";
import { StatusBanner } from "@/components/ui/status-banner";
import { backendFetchWithSession, requireSession } from "@/lib/api/server";
import { CLAUDE_API, CLAUDE_TENANT_PAGE_SIZE } from "@/lib/claude-access/paths";
import type { ClaudePage, ClaudeTenantConnection, ClaudeTenantSettings, ClaudeTenantUser } from "@/lib/claude-access/types";
import { can } from "@/lib/permissions";

// Mandant-Einstellungen › Claude-Zugriff (1.8, Plan «Claude-Zugriff» Abschnitt 6; Design 1.10):
// Freigabe, Obergrenze, Mitglieder und Verbindungen der Organisation. Recht settings.manage wie «Zugangslinks».
export default async function TenantClaudeAccessPage() {
  const session = await requireSession();
  if (!can(session, "settings.manage")) {
    redirect("/");
  }
  const [t, tTenant, tCommon, settings, users, connections] = await Promise.all([
    getTranslations("claudeAccess.tenant"),
    getTranslations("tenantSettings"),
    getTranslations("common"),
    backendFetchWithSession<ClaudeTenantSettings>(CLAUDE_API.tenant),
    backendFetchWithSession<ClaudePage<ClaudeTenantUser>>(`${CLAUDE_API.tenantUsers}?offset=0&limit=${CLAUDE_TENANT_PAGE_SIZE}`),
    backendFetchWithSession<ClaudePage<ClaudeTenantConnection>>(`${CLAUDE_API.tenantConnections}?offset=0&limit=${CLAUDE_TENANT_PAGE_SIZE}`),
  ]);
  const content = settings ? (
    <TenantClaudeSettings
      initialSettings={settings}
      initialUsers={users?.items ?? []}
      initialUsersTotal={users?.total}
      initialConnections={connections?.items ?? []}
    />
  ) : (
    <StatusBanner tone="error" message={t("loadFailed")} />
  );

  return (
    <AppShell initialSession={session}>
      <ResponsiveView
        mobile={
          <MobileTenantSettings title={tTenant("pageTitle")}>
            <div className="mobile-section section-stack">
              <p className="muted">{t("intro")}</p>
              <p className="muted">
                <DocsLink page="claudeZugriff">{t("docsLink")}</DocsLink>
              </p>
              {content}
            </div>
          </MobileTenantSettings>
        }
        desktop={
          <section className="panel">
            <div className="section-stack">
              <div className="page-header">
                <div>
                  <div className="eyebrow">{t("eyebrow")}</div>
                  <h1 className="page-title">{tCommon("features.claude_access")}</h1>
                  <p className="muted">{t("intro")}</p>
                </div>
                <DocsLink page="claudeZugriff">{t("docsLink")}</DocsLink>
              </div>
              {content}
            </div>
          </section>
        }
      />
    </AppShell>
  );
}
