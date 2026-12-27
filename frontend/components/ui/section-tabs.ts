import type { RouteTab } from "@/components/ui/route-tabs";
import { finesEnabled, type FeatureSession } from "@/lib/fines-access";
import { featureAccess } from "@/lib/permissions";

// Tab sets for the sidebar sections that span several routes. Keep the routes in sync with the
// `match` lists in app-shell-nav.ts so the sidebar entry stays highlighted on every tab.
//
// Functions, not plain constants: this module has no React component to call useTranslations()
// in, so each caller passes its own `t` (usually `useTranslations("nav")`) and gets back the
// RouteTab array with already-translated labels.
type TFunc = (key: string) => string;

export function dashboardTabs(t: TFunc): RouteTab[] {
  return [
    { href: "/", label: t("dashboard") },
    { href: "/statistics", label: t("statistics") },
  ];
}

/** Bussen aller Arten (Anwesenheit, Pendenzen) stehen in einer Liste unter /fines; ihre
 * Einstellungen unter Konfiguration > Bussen-Konfiguration (/fine-settings). Ohne Bussen-System
 * (1.15, `finesEnabled` aus lib/fines-access.ts) entfällt der Reiter «Bussen». */
export function financeTabs(
  t: TFunc, includeFines: boolean, includeDouble = false, includeInvoices = false, includeBank = false, includeSuppliers = false,
  includeProjectBilling = false,
): RouteTab[] {
  return [
    { href: "/finances", label: t("financeAccounts") },
    ...(includeFines ? [{ href: "/fines", label: t("fines") }] : []),
    // Rechnungen mit QR (F4, 1.18) - nur mit Feature «invoicing»
    ...(includeInvoices ? [{ href: "/finances/invoices", label: t("financeInvoices") }] : []),
    // Beiträge und Rechnungslauf (F5, 1.18) - dasselbe Feature «invoicing»
    ...(includeInvoices ? [{ href: "/finances/dues", label: t("financeDues") }] : []),
    // Projekte verrechnen und Nachkalkulation (1.19 P8) - Feature «project_billing» (verlangt projects + invoicing)
    ...(includeProjectBilling ? [{ href: "/finances/project-billing", label: t("financeProjectBilling") }] : []),
    // Kontenplan und Journal (F-Journal, 1.18) - nur für ein doppisches Buch (method=double)
    ...(includeDouble ? [{ href: "/finances/accounts", label: t("financeChart") }] : []),
    ...(includeDouble ? [{ href: "/finances/journal", label: t("financeJournal") }] : []),
    // Abschreibungen (Anlagegüter, Paket 4, 1.18) - nur für ein doppisches Buch (method=double)
    ...(includeDouble ? [{ href: "/finances/assets", label: t("financeAssets") }] : []),
    // Bankabgleich (camt) (F6, 1.18) - mit Buchhaltung (accounting)
    ...(includeBank ? [{ href: "/finances/bank", label: t("financeBank") }] : []),
    // Geschäftsjahre und Kategorien (1.13)
    { href: "/finances/years", label: t("financeYears") },
    // Kassenübergabe-Assistent (Paket 6, 1.18): für beide Methoden (Saldo je Geldkonto gibt es im
    // Kassenbuch und im doppischen Buch), darum ohne includeDouble.
    { href: "/finances/handover", label: t("financeHandover") },
    // Zahlungsaufträge mit pain.001-Export (Paket 9, 1.18): für beide Methoden (ausgehende Zahlungen
    // vom Geldkonto gibt es überall), nur Feature «finance».
    // Lieferantenrechnungen (Kreditoren, 1.19 GP6): Features «finance» + «business_partners», beide Methoden
    ...(includeSuppliers ? [{ href: "/finances/supplier-invoices", label: t("financeSupplierInvoices") }] : []),
    { href: "/finances/payment-orders", label: t("financePaymentOrders") },
    // Finanz-Archiv (1.19 B0): importierte alte Buchhaltungen, beide Methoden, Feature «finance»
    { href: "/finances/archive", label: t("financeArchive") },
    // Berichte: Bilanz, Erfolgsrechnung, Gruppen, Gesamtsicht (F3, 1.18) - nur für ein doppisches Buch
    ...(includeDouble ? [{ href: "/finances/reports", label: t("financeReports") }] : []),
    // Jahresbudget mit Ist-Abgleich (Budget-Kern, 1.18) - nur für ein doppisches Buch
    ...(includeDouble ? [{ href: "/finances/budget", label: t("financeBudget") }] : []),
    // Projekt-/Lagerbudget je Termin mit Ist-Abgleich (Paket 3, 1.18) - nur für ein doppisches Buch
    ...(includeDouble ? [{ href: "/finances/project-budget", label: t("financeProjectBudget") }] : []),
    // Aufgabenpaket-Budget je Aufgabenpaket mit Ist-Abgleich (Paket 3b, 1.18) - nur für ein doppisches Buch
    ...(includeDouble ? [{ href: "/finances/task-package-budget", label: t("financeTaskPackageBudget") }] : []),
  ];
}

/**
 * Kasse-Reiter, soweit sich die Features aus der Session ableiten lassen (Suche Strg+K, 1.19): Bussen,
 * Rechnungen, Buchhaltung. Die Buchmethode (doppelt) steht nicht in der Session; Kontenplan, Journal
 * usw. gelten daher als sichtbar, sobald die Buchhaltung läuft (die Seite selbst weist ein
 * Kassenbuch darauf hin). Der Seitenkopf (kasse-header.tsx) filtert zusätzlich nach dem aktiven Buch.
 */
export function financeTabsForSession(t: TFunc, session: FeatureSession): RouteTab[] {
  const accounting = featureAccess(session, "accounting") !== "none";
  // Lieferantenrechnungen (1.19 GP6): Features finance + business_partners, wie InvoicingProvider
  const suppliers = featureAccess(session, "finance") !== "none" && featureAccess(session, "business_partners") !== "none";
  const projectBilling = featureAccess(session, "project_billing") !== "none" && featureAccess(session, "projects") !== "none";
  return financeTabs(t, finesEnabled(session), accounting, featureAccess(session, "invoicing") !== "none", accounting, suppliers, projectBilling);
}

// Konfiguration ist in drei Bereiche geteilt, je mit eigenem Eintrag in der Seitenleiste
// (app-shell-nav.ts): was in einer Sitzung vorkommt, wie Sitzungen ablaufen (nur mit
// templates.manage, die Routen leiten alle anderen selbst um) und wie die PDFs aussehen. Der
// Export-Verlauf ist kein Tab, sondern über die Dokumentvorlagen erreichbar.
/** Sitzungsvorlagen: Protokollvorlagen, Bausteine und der Jahreszyklus (Zyklen, nur mit
 * templates.manage - die Seite prüft es selbst, der Tab erscheint nur, wenn er sich öffnen lässt). */
export function protocolTemplateTabs(t: TFunc, includeWorkYear = false): RouteTab[] {
  return [
    { href: "/templates", label: t("templates") },
    { href: "/elements", label: t("elements") },
    ...(includeWorkYear ? [{ href: "/cycles", label: t("workYear") }] : []),
  ];
}

export function designAreaTabs(t: TFunc): RouteTab[] {
  return [
    { href: "/documents", label: t("documentTemplates") },
    { href: "/documents/brand", label: t("documentBrand") },
    { href: "/documents/assets", label: t("documentAssets") },
  ];
}

// Benutzerverwaltung (access.manage): Konten und Rollen - die Routen leiten ohne die
// Berechtigung selbst um. Lesekreise (1.15, K2) mit eigenem Recht reading_circles.manage.
export function userAreaTabs(t: TFunc, access = true, readingCircles = false): RouteTab[] {
  // «Zugriff» (Konzept «Personen an einem Ort»): Logins und Rollen einer Person ändert man auf
  // ihrer Personenseite; hier stehen Rollen, die Übersicht und die Sicherheitsregeln.
  const tabs: RouteTab[] = access
    ? [
        { href: "/users/roles", label: t("roleManagement") },
        { href: "/users", label: t("accessWho") },
        { href: "/users/security", label: t("accessSecurity") },
      ]
    : [];
  return readingCircles ? [...tabs, { href: "/users/reading-circles", label: t("readingCircles") }] : tabs;
}

/** Datenschutz: Einstellungen und Aufbewahrungsregeln (beide nur mit settings.manage). */
export function privacyTabs(t: TFunc): RouteTab[] {
  return [
    { href: "/tenant-settings/privacy", label: t("privacy") },
    { href: "/tenant-settings/retention", label: t("retention") },
  ];
}

export function domainTabs(t: TFunc): RouteTab[] {
  return [
    { href: "/tenant-settings/domains", label: t("domains") },
    { href: "/tenant-settings/verification", label: t("documentVerification") },
  ];
}
