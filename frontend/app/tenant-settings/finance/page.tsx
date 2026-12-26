import { MobileTenantSettings } from "@/components/mobile/areas/mobile-admin";
import { ResponsiveView } from "@/components/mobile/responsive-view";
import { getTranslations } from "next-intl/server";
import { redirect } from "next/navigation";

import { FinanceAccountingSwitch } from "@/components/settings/finance-accounting-switch";
import { FinanceBooksSettings } from "@/components/settings/finance-books-settings";
import { FinanceCurrencySettings } from "@/components/settings/finance-currency-settings";
import { FinanceFinesSwitch } from "@/components/settings/finance-fines-switch";
import { AppShell } from "@/components/ui/app-shell";
import { FeatureNotice } from "@/components/ui/feature-notice";
import { backendFetchWithSession, requireSession } from "@/lib/api/server";
import { can, featureAccess } from "@/lib/permissions";
import type { AccountingSettings, FinanceBook } from "@/types/api";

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
  // Bussen ein-/ausschaltbar (1.15): Schalter und Buchungsstand des Features fines (ohne Buchung kein Abschnitt)
  const finesSettings = await backendFetchWithSession<{ fines_enabled: boolean; fines_feature: "full" | "read_only" | null }>("/api/finance-settings");
  const finesSwitch = finesSettings ? (
    <FinanceFinesSwitch initialEnabled={finesSettings.fines_enabled} feature={finesSettings.fines_feature} readOnly={readOnly} />
  ) : null;
  // Finanzbücher (FB, 1.18): mehrere Bücher je Organisation
  const books = (await backendFetchWithSession<FinanceBook[]>("/api/finance/books")) ?? [];
  // Buchhaltung einschalten (F-Journal, 1.18): nur für Personen mit finances.read sichtbar (Endpunkt
  // verlangt es); ohne gebuchtes Feature accounting blendet die Komponente sich selbst aus.
  const accountingSettings = can(session, "finances.read")
    ? await backendFetchWithSession<AccountingSettings>("/api/finance/accounting/settings").catch(() => null)
    : null;
  // Methode umstellen (1.19 C3) nur mit eingeschalteter, voll gebuchter Buchhaltung und Finanzen verwalten
  const canSwitch = Boolean(accountingSettings?.enabled && accountingSettings.feature === "full" && can(session, "finances.manage"));
  const booksSection = <FinanceBooksSettings initialBooks={books} readOnly={readOnly} accountingEnabled={canSwitch} />;
  const defaultBook = books.find((book) => book.is_default && book.method === "cashbook" && !book.is_archived) ?? null;
  const accountingSection = accountingSettings ? (
    <FinanceAccountingSwitch initialSettings={accountingSettings} readOnly={readOnly} previewBook={can(session, "finances.manage") ? defaultBook : null} />
  ) : null;

  return (
    <AppShell initialSession={session}>
      <ResponsiveView
        mobile={
          <MobileTenantSettings title={tTenant("pageTitle")}>
            <div className="mobile-section">
              <FeatureNotice feature="finance" access={access} />
              <FinanceCurrencySettings initialCurrency={currency} readOnly={readOnly} />
              {booksSection}
              {accountingSection}
              {finesSwitch}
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
            {booksSection}
            {accountingSection}
            {finesSwitch}
          </div>
        }
      />
    </AppShell>
  );
}
