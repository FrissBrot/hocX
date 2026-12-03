import { MobileTenantSettings } from "@/components/mobile/areas/mobile-admin";
import { ResponsiveView } from "@/components/mobile/responsive-view";
import { getTranslations } from "next-intl/server";
import { redirect } from "next/navigation";

import { FinanceCurrencySettings } from "@/components/settings/finance-currency-settings";
import { AppShell } from "@/components/ui/app-shell";
import { FeatureNotice } from "@/components/ui/feature-notice";
import { requireSession } from "@/lib/api/server";
import { can, featureAccess } from "@/lib/permissions";

// Einstellungen › Finanzen (1.12): Währung der Organisation, vorher im Organisationsprofil. Nur mit
// settings.manage und Feature finance; im Nur-Lesen-Abo nur lesend (PATCH /api/finance-settings
// verlangt das Feature voll). Das Finanzpaket (1.13 ff.) erweitert diese Seite.
export default async function FinanceSettingsPage() {
  const session = await requireSession();
  const access = featureAccess(session, "finance");
  if (!can(session, "settings.manage") || access === "none") redirect("/");
  const [t, tTenant] = await Promise.all([getTranslations("nav"), getTranslations("tenantSettings")]);
  const currency = session.current_tenant?.finance_currency ?? "CHF";
  const readOnly = access !== "full";

  return (
    <AppShell initialSession={session}>
      <ResponsiveView
        mobile={
          <MobileTenantSettings title={tTenant("pageTitle")}>
            <div className="mobile-section">
              <FeatureNotice feature="finance" access={access} />
              <FinanceCurrencySettings initialCurrency={currency} readOnly={readOnly} />
            </div>
          </MobileTenantSettings>
        }
        desktop={
          <div className="tenant-profile-page">
            <div className="page-header">
              <div>
                <h1 className="page-title">{t("financeSettings")}</h1>
                <p className="muted">{tTenant("financeSettingsPage.description")}</p>
              </div>
            </div>
            <FeatureNotice feature="finance" access={access} />
            <FinanceCurrencySettings initialCurrency={currency} readOnly={readOnly} />
          </div>
        }
      />
    </AppShell>
  );
}
