import { MobileTenantSettings } from "@/components/mobile/areas/mobile-admin";
import { ResponsiveView } from "@/components/mobile/responsive-view";
import { getTranslations } from "next-intl/server";
import { redirect } from "next/navigation";

import { FunctionListSettings } from "@/components/settings/function-list-settings";
import { AppShell } from "@/components/ui/app-shell";
import { backendFetchWithSession, requireSession } from "@/lib/api/server";
import { can } from "@/lib/permissions";
import type { FunctionListSettings as Settings } from "@/types/api";

// Einstellungen › Personen (1.17, P3): Funktions-Liste wählen. Ändern: settings.manage und
// meetings.edit (GET/PUT /api/settings/function-list).
export default async function PeopleSettingsPage() {
  const session = await requireSession();
  if (!can(session, "settings.manage") || !can(session, "meetings.edit")) redirect("/");
  const [t, tTenant, settings] = await Promise.all([
    getTranslations("nav"),
    getTranslations("tenantSettings"),
    backendFetchWithSession<Settings>("/api/settings/function-list"),
  ]);

  return (
    <AppShell initialSession={session}>
      <ResponsiveView
        mobile={<MobileTenantSettings title={tTenant("pageTitle")}><div className="mobile-section"><FunctionListSettings initial={settings} /></div></MobileTenantSettings>}
        desktop={
          <div className="tenant-profile-page">
            <div className="page-header">
              <div>
                <h1 className="page-title">{t("peopleSettings")}</h1>
                <p className="muted">{tTenant("peopleSettingsPage.description")}</p>
              </div>
            </div>
            <FunctionListSettings initial={settings} />
          </div>
        }
      />
    </AppShell>
  );
}
