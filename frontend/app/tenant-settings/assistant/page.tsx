import { MobileTenantSettings } from "@/components/mobile/areas/mobile-admin";
import { ResponsiveView } from "@/components/mobile/responsive-view";
import { getTranslations } from "next-intl/server";
import { redirect } from "next/navigation";

import { TenantAssistantSettings } from "@/components/assistant/tenant-assistant-settings";
import { AppShell } from "@/components/ui/app-shell";
import { DocsLink } from "@/components/ui/help-popover";
import { StatusBanner } from "@/components/ui/status-banner";
import { backendFetchWithSession, requireSession } from "@/lib/api/server";
import { ASSISTANT_API, type AssistantTenantSettings } from "@/lib/assistant/api";
import { can } from "@/lib/permissions";

// Mandant-Einstellungen › Assistent (1.16, KI-Assistent A1): Opt-in der Organisation. Recht
// settings.manage wie Claude-Zugriff; Einschalten verlangt das Feature «assistant».
export default async function TenantAssistantPage() {
  const session = await requireSession();
  if (!can(session, "settings.manage")) {
    redirect("/");
  }
  const [t, tTenant, settings] = await Promise.all([
    getTranslations("assistant.settings"),
    getTranslations("tenantSettings"),
    backendFetchWithSession<AssistantTenantSettings>(ASSISTANT_API.tenant),
  ]);
  const content = settings ? <TenantAssistantSettings initialSettings={settings} /> : <StatusBanner tone="error" message={t("loadFailed")} />;

  return (
    <AppShell initialSession={session}>
      <ResponsiveView
        mobile={
          <MobileTenantSettings title={tTenant("pageTitle")}>
            <div className="mobile-section section-stack">
              <p className="muted">{t("intro")}</p>
              <p className="muted">
                <DocsLink page="assistent">{t("docsLink")}</DocsLink>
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
                  <h1 className="page-title">{t("title")}</h1>
                  <p className="muted">{t("intro")}</p>
                </div>
                <DocsLink page="assistent">{t("docsLink")}</DocsLink>
              </div>
              {content}
            </div>
          </section>
        }
      />
    </AppShell>
  );
}
