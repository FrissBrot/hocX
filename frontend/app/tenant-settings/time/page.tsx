import { getTranslations } from "next-intl/server";
import { redirect } from "next/navigation";

import { MobileTenantSettings } from "@/components/mobile/areas/mobile-admin";
import { ResponsiveView } from "@/components/mobile/responsive-view";
import { TimeSettingsView } from "@/components/time/time-settings-view";
import { AppShell } from "@/components/ui/app-shell";
import { FeatureNotice } from "@/components/ui/feature-notice";
import { requireSession } from "@/lib/api/server";
import { can, featureAccess } from "@/lib/permissions";

// Einstellungen › Zeit (1.19 P7, Brief 76): Tätigkeiten, Sätze, Rundung, Monatssperre. Nur «Zeiterfassung
// einrichten» (MFA im Katalog); das Backend prüft jede Änderung selbst.
export default async function TimeSettingsPage() {
  const session = await requireSession();
  if (!can(session, "time.manage")) redirect("/");
  const access = featureAccess(session, "time_tracking");
  const [tNav, t] = await Promise.all([getTranslations("nav"), getTranslations("time")]);
  const currency = session.current_tenant?.finance_currency ?? "CHF";
  const seesPartners = can(session, "partners.read") && featureAccess(session, "business_partners") !== "none";
  // Ertragskonto je Tätigkeit: sehen mit Leserecht Finanzen, wählen nur mit «Finanzen verwalten» (Entscheid K3)
  const seesAccounts = can(session, "finances.read") && featureAccess(session, "accounting") !== "none";
  const editsAccounts = seesAccounts && can(session, "finances.manage");
  const content = access === "full"
    ? <TimeSettingsView currency={currency} seesPartners={seesPartners} editsAccounts={editsAccounts} />
    : <FeatureNotice feature="time_tracking" access={access} />;
  return (
    <AppShell initialSession={session}>
      <ResponsiveView
        mobile={<MobileTenantSettings title={tNav("timeSettings")}><div className="mobile-section">{content}</div></MobileTenantSettings>}
        desktop={
          <section className="panel">
            <div className="section-stack">
              <div className="page-header">
                <div>
                  <h1 className="page-title">{tNav("timeSettings")}</h1>
                  <p className="muted">{t("settings.intro")}</p>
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
