import { MobileTenantSettings } from "@/components/mobile/areas/mobile-admin";
import { ResponsiveView } from "@/components/mobile/responsive-view";
import { getTranslations } from "next-intl/server";
import { redirect } from "next/navigation";

import { EventFieldSettings } from "@/components/settings/event-field-settings";
import { EventReminderSettings } from "@/components/settings/event-reminder-settings";
import { EventTagSettings } from "@/components/settings/event-tag-settings";
import { AppShell } from "@/components/ui/app-shell";
import { requireSession } from "@/lib/api/server";
import { can } from "@/lib/permissions";

// Einstellungen › Termine (1.12): Spezialfelder der Termine (eigene Namen, Sichtbarkeit), vorher
// im Organisationsprofil. Steht unter «Bereiche» neben den anderen Einstellungen eines
// Arbeitsbereichs; der Kalender verlinkt per Zahnrad hierher. Ändern: settings.manage
// (PUT /api/event-field-config).
export default async function EventSettingsPage() {
  const session = await requireSession();
  if (!can(session, "settings.manage")) redirect("/");
  const [t, tTenant] = await Promise.all([getTranslations("nav"), getTranslations("tenantSettings")]);

  return (
    <AppShell initialSession={session}>
      <ResponsiveView
        mobile={<MobileTenantSettings title={tTenant("pageTitle")}><div className="mobile-section"><EventFieldSettings /><EventReminderSettings /><EventTagSettings /></div></MobileTenantSettings>}
        desktop={
          <div className="tenant-profile-page">
            <div className="page-header">
              <div>
                <h1 className="page-title">{t("eventSettings")}</h1>
                <p className="muted">{tTenant("eventSettingsPage.description")}</p>
              </div>
            </div>
            <EventFieldSettings />
            <EventReminderSettings />
            <EventTagSettings />
          </div>
        }
      />
    </AppShell>
  );
}
