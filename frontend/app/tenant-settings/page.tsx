import { MobileTenantSettings } from "@/components/mobile/areas/mobile-admin";
import { MobileTenantGeneral } from "@/components/mobile/areas/mobile-tenant";
import { ResponsiveView } from "@/components/mobile/responsive-view";
import { getTranslations } from "next-intl/server";

import { TenantGeneralSettings } from "@/components/settings/tenant-general-settings";
import { AppShell } from "@/components/ui/app-shell";
import { requireSession, resolveManageableTenant } from "@/lib/api/server";

// Einstellungen › Organisation › Profil (Design «hocX Organisationsprofil», 1.12): nur noch die
// Stammdaten. Die Währung liegt unter Einstellungen › Finanzen (/tenant-settings/finance), die
// Spezialfelder der Termine unter Einstellungen › Termine (/tenant-settings/events).
export default async function TenantSettingsPage({ searchParams }: { searchParams: Promise<{ tenantId?: string }> }) {
  const { tenantId } = await searchParams;
  const session = await requireSession();
  const tenant = await resolveManageableTenant(session, tenantId);
  const [t, tTenant, tSettings] = await Promise.all([getTranslations("nav"), getTranslations("tenantSettings"), getTranslations("settings")]);
  const isCurrentTenant = tenant.id === session.current_tenant?.id;
  // Support für den verifizierten Namen: dieselbe Kontaktadresse wie die Website
  const supportEmail = process.env.WEBSITE_CONTACT_EMAIL?.trim() || null;

  return (
    <AppShell initialSession={session}>
      <ResponsiveView
        mobile={<MobileTenantSettings title={tTenant("pageTitle")}><MobileTenantGeneral initialTenant={tenant} supportEmail={supportEmail} /></MobileTenantSettings>}
        desktop={
          <div className="tenant-profile-page">
            <div className="page-header">
              <div>
                <h1 className="page-title">{t("organisationProfile")}</h1>
                <p className="muted">{isCurrentTenant ? tSettings("hub.cards.organisationProfile.description") : tTenant("pageDescription", { tenant: tenant.name })}</p>
              </div>
            </div>
            <TenantGeneralSettings initialTenant={tenant} supportEmail={supportEmail} />
          </div>
        }
      />
    </AppShell>
  );
}
