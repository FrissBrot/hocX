import type { NavIconKey } from "@/components/ui/nav-icons";
import { can, featureAccess } from "@/lib/permissions";
import type { FeatureCode } from "@/lib/features.generated";
import type { PermissionKey } from "@/lib/permissions.generated";
import type { SearchEntry } from "@/lib/search/static-entries";
import type { SessionInfo } from "@/types/api";

/**
 * Einzelne Einstellungen für die Suche (Ctrl+K): Abschnitte, Felder und Schalter innerhalb der
 * Einstellungsseiten (Registry). Ein Treffer öffnet `href` (mit Reiter ?tab=), springt zum Element
 * mit `data-search-anchor="<anchor>"`, fokussiert und hebt es hervor (SearchAnchorTarget). Liegt
 * das Ziel in einem Dialog oder Reiter ohne eigene Adresse, klickt der Sprung vorher den Knopf mit
 * `data-search-opener="<opener>"`.
 *
 * Sichtbarkeit: nur wenn die Seite `page` in der Navigation steht (Rechte/Features prüft buildNav
 * bzw. buildSettingsNav), dazu `permission`/`feature` des Abschnitts. `page: "profile"` = eigenes
 * Profil, für jedes angemeldete Konto.
 *
 * Texte: search.json › settingEntries.<id>.label ist wortgleich mit dem sichtbaren Text `labelKey`
 * (Test setting-entries.test.ts, alle Sprachen); Stichwörter in settingEntries.<id>.keywords.
 * `section` = Kennung des übergeordneten Abschnitts für die Unterzeile «Seite › Abschnitt».
 * Neue Einstellung: Anker im TSX setzen, hier eintragen, Texte in allen Sprachen ergänzen.
 */
export type SettingDef = {
  id: string;
  page: string;
  href: string;
  /** fehlt nur bei Reitern ohne eigenen Abschnitt (href mit ?tab=) */
  anchor?: string;
  labelKey: string;
  icon: NavIconKey;
  section?: string;
  /** Seitentitel der Unterzeile als nav-Schlüssel (sonst der Titel von `page`) */
  pageKeys?: string[];
  opener?: string;
  permission?: PermissionKey;
  feature?: FeatureCode;
};

const PROFILE = "profile";

export const SETTING_DEFS: SettingDef[] = [
  // Organisation › Profil
  { id: "tenantMasterData", page: "/tenant-settings", href: "/tenant-settings", anchor: "stammdaten", labelKey: "tenantSettings.masterDataEyebrow", icon: "building" },
  { id: "tenantName", page: "/tenant-settings", href: "/tenant-settings", anchor: "org-name", section: "tenantMasterData", labelKey: "tenantSettings.tenantNameLabel", icon: "building" },
  { id: "tenantLogo", page: "/tenant-settings", href: "/tenant-settings", anchor: "org-logo", section: "tenantMasterData", labelKey: "tenantSettings.changeProfileImage", icon: "building" },
  { id: "tenantLanguage", page: "/tenant-settings", href: "/tenant-settings", anchor: "org-language", section: "tenantMasterData", labelKey: "tenantSettings.localeRegion.languageLabel", icon: "building" },
  { id: "tenantIdentity", page: "/tenant-settings", href: "/tenant-settings", anchor: "kennung", labelKey: "tenantSettings.profile.identityTitle", icon: "building" },
  { id: "organizationDetails", page: "/tenant-settings", href: "/tenant-settings", anchor: "kontakt", labelKey: "tenantSettings.organizationDetails.title", icon: "building" },
  { id: "orgAddress", page: "/tenant-settings", href: "/tenant-settings", anchor: "org-address", section: "organizationDetails", labelKey: "tenantSettings.organizationDetails.group.address", icon: "building" },
  { id: "orgPhone", page: "/tenant-settings", href: "/tenant-settings", anchor: "org-phone", section: "organizationDetails", labelKey: "tenantSettings.organizationDetails.field.phone", icon: "building" },
  { id: "orgEmail", page: "/tenant-settings", href: "/tenant-settings", anchor: "org-email", section: "organizationDetails", labelKey: "tenantSettings.organizationDetails.field.email", icon: "building" },
  { id: "orgWebsite", page: "/tenant-settings", href: "/tenant-settings", anchor: "org-website", section: "organizationDetails", labelKey: "tenantSettings.organizationDetails.field.website", icon: "building" },
  { id: "orgBank", page: "/tenant-settings", href: "/tenant-settings", anchor: "org-bank", section: "organizationDetails", labelKey: "tenantSettings.organizationDetails.field.bank_name", icon: "building" },
  { id: "orgIban", page: "/tenant-settings", href: "/tenant-settings", anchor: "org-iban", section: "organizationDetails", labelKey: "tenantSettings.organizationDetails.field.iban", icon: "building" },
  { id: "orgUid", page: "/tenant-settings", href: "/tenant-settings", anchor: "org-uid", section: "organizationDetails", labelKey: "tenantSettings.organizationDetails.field.uid", icon: "building" },
  { id: "orgFooterNote", page: "/tenant-settings", href: "/tenant-settings", anchor: "org-footer-note", section: "organizationDetails", labelKey: "tenantSettings.organizationDetails.field.footer_note", icon: "building" },
  // Abo & Nutzung (Reiter über ?tab=)
  { id: "mediaSettings", page: "/tenant-settings/abo", href: "/tenant-settings/abo?tab=storage", anchor: "media-settings", labelKey: "tenantSettings.mediaSettings.title", icon: "gauge" },
  { id: "assistantPackages", page: "/tenant-settings/abo", href: "/tenant-settings/abo?tab=assistant", anchor: "abo-assistant-packages", labelKey: "tenantSettings.aboAssistant.packagesTitle", feature: "assistant", icon: "gauge" },
  // Datenschutz (Reiter: ?tab= beim Laden, sonst Klick auf den Reiter)
  { id: "privacyDpa", page: "/tenant-settings/privacy", href: "/tenant-settings/privacy?tab=contract", anchor: "privacy-dpa", opener: "contract", labelKey: "tenantSettings.dpa.cardTitle", icon: "shield" },
  { id: "privacyNotice", page: "/tenant-settings/privacy", href: "/tenant-settings/privacy?tab=contract", anchor: "privacy-notice", opener: "contract", labelKey: "tenantSettings.privacy.noticeTitle", icon: "shield" },
  { id: "privacyStatistics", page: "/tenant-settings/privacy", href: "/tenant-settings/privacy?tab=visibility", anchor: "privacy-statistics", opener: "visibility", labelKey: "tenantSettings.privacy.statisticsTitle", icon: "shield" },
  { id: "privacyAttendance", page: "/tenant-settings/privacy", href: "/tenant-settings/privacy?tab=visibility", anchor: "privacy-attendance", opener: "visibility", labelKey: "tenantSettings.privacy.attendanceTitle", icon: "shield" },
  { id: "fileVisibility", page: "/tenant-settings/privacy", href: "/tenant-settings/privacy?tab=visibility", anchor: "file-visibility", opener: "visibility", labelKey: "tenantSettings.privacy.fileVisibility.title", icon: "shield" },
  { id: "retentionRules", page: "/tenant-settings/privacy", href: "/tenant-settings/privacy?tab=retention", anchor: "retention-rules", opener: "retention", labelKey: "tenantSettings.retention.rulesTitle", icon: "shield" },
  { id: "retentionProposals", page: "/tenant-settings/privacy", href: "/tenant-settings/privacy?tab=retention", anchor: "retention-proposals", opener: "retention", labelKey: "tenantSettings.retention.proposalsTitle", icon: "shield" },
  { id: "privacyExport", page: "/tenant-settings/privacy", href: "/tenant-settings/privacy?tab=export", anchor: "privacy-export", opener: "export", labelKey: "tenantSettings.privacy.export.newTitle", permission: "data.export", icon: "shield" },
  // Weitere Seiten der Organisation
  { id: "caldavSettings", page: "/tenant-settings/links", href: "/tenant-settings/links", anchor: "caldav-settings", labelKey: "tenantSettings.caldav.title", icon: "link" },
  { id: "claudeEnable", page: "/tenant-settings/claude", href: "/tenant-settings/claude", anchor: "claude-enable", labelKey: "claudeAccess.tenant.hero.title", icon: "spark" },
  { id: "claudeAreas", page: "/tenant-settings/claude", href: "/tenant-settings/claude", anchor: "claude-areas", opener: "settings", labelKey: "claudeAccess.tenant.areas.title", feature: "claude_access", icon: "spark" },
  { id: "assistantEnable", page: "/tenant-settings/assistant", href: "/tenant-settings/assistant", anchor: "assistant-enable", labelKey: "assistant.settings.step1Title", icon: "assistant" },
  { id: "assistantData", page: "/tenant-settings/assistant", href: "/tenant-settings/assistant", anchor: "assistant-data", labelKey: "assistant.settings.data.title", feature: "assistant", icon: "assistant" },
  { id: "assistantConfidential", page: "/tenant-settings/assistant", href: "/tenant-settings/assistant", anchor: "assistant-confidential", labelKey: "assistant.settings.data.confidentialTitle", feature: "assistant", icon: "assistant" },
  { id: "assistantHistory", page: "/tenant-settings/assistant", href: "/tenant-settings/assistant", anchor: "assistant-history", section: "assistantConfidential", labelKey: "assistant.settings.history.title", feature: "assistant", icon: "assistant" },
  { id: "searchSynonyms", page: "/tenant-settings/search", href: "/tenant-settings/search", anchor: "search-synonyms", labelKey: "tenantSettings.searchSynonyms.ownTitle", icon: "search" },
  { id: "functionList", page: "/tenant-settings/people", href: "/tenant-settings/people", anchor: "function-list", labelKey: "tenantSettings.functionList.title", icon: "participants" },
  { id: "eventFields", page: "/tenant-settings/events", href: "/tenant-settings/events", anchor: "event-fields", labelKey: "tenantSettings.eventFields.eyebrow", icon: "events" },
  { id: "verificationPublic", page: "/tenant-settings/domains", pageKeys: ["documentVerification"], href: "/tenant-settings/verification", anchor: "verification-public", labelKey: "documents.verification.publicTitle", icon: "globe" },
  { id: "verificationLevels", page: "/tenant-settings/domains", pageKeys: ["documentVerification"], href: "/tenant-settings/verification", anchor: "verification-levels", labelKey: "documents.verification.levelsTitle", icon: "globe" },
  // Finanzen
  { id: "currencies", page: "/tenant-settings/finance", href: "/tenant-settings/finance", anchor: "currencies", labelKey: "tenantSettings.finance.currencyLabel", icon: "finances" },
  { id: "financeBooks", page: "/tenant-settings/finance", href: "/tenant-settings/finance", anchor: "books", labelKey: "finances.books.title", icon: "finances" },
  { id: "financeAccounting", page: "/tenant-settings/finance", href: "/tenant-settings/finance", anchor: "accounting", labelKey: "tenantSettings.finance.accountingTitle", permission: "finances.read", feature: "accounting", icon: "finances" },
  { id: "financeFines", page: "/tenant-settings/finance", href: "/tenant-settings/finance", anchor: "fines", labelKey: "tenantSettings.finance.finesTitle", feature: "fines", icon: "finances" },
  // Bussen-Konfiguration (Reiter über ?tab=, ohne eigenen Abschnitt)
  { id: "fineTariff", page: "/fine-settings", href: "/fine-settings?tab=attendance", labelKey: "finances.fineSettings.tabAttendance", icon: "finances" },
  { id: "fineTariffGroups", page: "/fine-settings", href: "/fine-settings?tab=tariffs", labelKey: "finances.fineSettings.tabTariffs", permission: "fines.manage", icon: "finances" },
  { id: "todoFineRules", page: "/fine-settings", href: "/fine-settings?tab=rules", labelKey: "finances.fineSettings.tabTodoRules", feature: "todo_fines", icon: "finances" },
  // Kasse › Rechnungen: Dialog «Rechnungs-Einstellungen»
  { id: "invoiceQrIban", page: "/finances/invoices", href: "/finances/invoices", anchor: "invoice-qr-iban", opener: "invoice-settings-dialog", section: "invoiceSettings", labelKey: "finances.invoices.qrIban", feature: "invoicing", icon: "finances" },
  { id: "invoicePrefix", page: "/finances/invoices", href: "/finances/invoices", anchor: "invoice-prefix", opener: "invoice-settings-dialog", section: "invoiceSettings", labelKey: "finances.invoices.invoicePrefix", feature: "invoicing", icon: "finances" },
  { id: "invoicePaymentTerms", page: "/finances/invoices", href: "/finances/invoices", anchor: "invoice-payment-terms", opener: "invoice-settings-dialog", section: "invoiceSettings", labelKey: "finances.invoices.paymentTerms", feature: "invoicing", icon: "finances" },
  { id: "invoiceVat", page: "/finances/invoices", href: "/finances/invoices", anchor: "invoice-vat", opener: "invoice-settings-dialog", section: "invoiceSettings", labelKey: "finances.invoices.vat.sectionTitle", feature: "invoicing", icon: "finances" },
  { id: "invoiceVatSettled", page: "/finances/invoices", href: "/finances/invoices", anchor: "invoice-vat-settled", opener: "invoice-settings-dialog", section: "invoiceSettings", labelKey: "finances.invoices.vat.settledUntil", feature: "invoicing", icon: "finances" },
  // Kasse › Bankabgleich: Dialog «Bankabgleich und Erinnerungen» (Knopf nur mit finances.manage)
  { id: "bankAutoMatch", page: "/finances/bank", href: "/finances/bank", anchor: "bank-auto-match", opener: "bank-settings-dialog", section: "bankSettings", labelKey: "finances.bank.autoMatchLabel", permission: "finances.manage", feature: "accounting", icon: "finances" },
  { id: "bankReminders", page: "/finances/bank", href: "/finances/bank", anchor: "bank-reminders", opener: "bank-settings-dialog", section: "bankSettings", labelKey: "finances.bank.autoReminderLabel", permission: "finances.manage", feature: "accounting", icon: "finances" },
  // Rechte & Zugang › Zugangssicherheit
  { id: "accessLogin", page: "/users", pageKeys: ["accessSecurity"], href: "/users/security", anchor: "access-login", labelKey: "users.security.loginTitle", icon: "users" },
  { id: "accessRequireMfa", page: "/users", pageKeys: ["accessSecurity"], href: "/users/security", anchor: "access-require-mfa", section: "accessLogin", labelKey: "users.security.allTitle", icon: "users" },
  { id: "accessPasskey", page: "/users", pageKeys: ["accessSecurity"], href: "/users/security", anchor: "access-passkey", section: "accessLogin", labelKey: "users.security.passkeyTitle", icon: "users" },
  { id: "accessProtocols", page: "/users", pageKeys: ["accessSecurity"], href: "/users/security", anchor: "access-protocols", labelKey: "users.security.protocolsTitle", permission: "settings.manage", icon: "users" },
  // Erscheinungsbild (zugeklappte Abschnitte klappt der Sprung auf)
  { id: "brandColors", page: "/documents/brand", href: "/documents/brand", anchor: "brand-colors", labelKey: "documentStudio.brand.colors", icon: "studio" },
  { id: "brandLogos", page: "/documents/brand", href: "/documents/brand", anchor: "brand-logos", labelKey: "documentStudio.identity.section.logos", icon: "studio" },
  { id: "brandFonts", page: "/documents/brand", href: "/documents/brand", anchor: "brand-fonts", labelKey: "documentStudio.identity.section.fonts", icon: "studio" },
  { id: "brandFooter", page: "/documents/brand", href: "/documents/brand", anchor: "brand-footer", labelKey: "documentStudio.identity.section.footer", icon: "studio" },
  { id: "brandStationery", page: "/documents/brand", href: "/documents/brand", anchor: "brand-stationery", labelKey: "documentStudio.identity.section.stationery", icon: "studio" },
  { id: "brandLayout", page: "/documents/brand", href: "/documents/brand", anchor: "brand-layout", labelKey: "documentStudio.brand.layout", icon: "studio" },
  { id: "brandHeaderFooter", page: "/documents/brand", href: "/documents/brand", anchor: "brand-header-footer", labelKey: "documentStudio.brand.headerFooter", icon: "studio" },
  // Mein Profil (für jedes Konto)
  { id: "profileContact", page: PROFILE, pageKeys: ["myProfile", "profileSections.profile"], href: "/profile/account", anchor: "profile-contact", labelKey: "contactDetails.profile.title", icon: "users" },
  { id: "profileLoginEmail", page: PROFILE, pageKeys: ["myProfile", "profileSections.profile"], href: "/profile/account", anchor: "profile-login-email", labelKey: "settings.profilePage.account.loginEmail.title", icon: "users" },
  { id: "profileLanguage", page: PROFILE, pageKeys: ["myProfile", "profileSections.profile"], href: "/profile/account", anchor: "profile-language", labelKey: "settings.profilePage.account.languageTitle", icon: "users" },
  { id: "profileAppearance", page: PROFILE, pageKeys: ["myProfile", "profileSections.profile"], href: "/profile/account", anchor: "profile-appearance", labelKey: "settings.profilePage.account.appearanceTitle", icon: "users" },
  { id: "profileMfa", page: PROFILE, pageKeys: ["myProfile", "profileSections.security"], href: "/profile/security", anchor: "profile-mfa", labelKey: "security.mfaProfile.factorsTitle", icon: "lock" },
  { id: "profilePasskey", page: PROFILE, pageKeys: ["myProfile", "profileSections.security"], href: "/profile/security", anchor: "profile-passkey", section: "profileMfa", labelKey: "security.mfaProfile.addPasskey", icon: "lock" },
  { id: "profileTotp", page: PROFILE, pageKeys: ["myProfile", "profileSections.security"], href: "/profile/security", anchor: "profile-totp", section: "profileMfa", labelKey: "security.mfaProfile.setUpTotp", icon: "lock" },
  { id: "profileMfaDefault", page: PROFILE, pageKeys: ["myProfile", "profileSections.security"], href: "/profile/security", anchor: "profile-mfa-default", labelKey: "security.mfaProfile.defaultTitle", icon: "lock" },
  { id: "profilePassword", page: PROFILE, pageKeys: ["myProfile", "profileSections.security"], href: "/profile/security", anchor: "profile-password", labelKey: "security.passwordChange.title", icon: "lock" },
  { id: "profileSessions", page: PROFILE, pageKeys: ["myProfile", "profileSections.security"], href: "/profile/security", anchor: "profile-sessions", labelKey: "security.sessions.title", icon: "lock" },
  { id: "profileDataExport", page: PROFILE, pageKeys: ["myProfile", "profileSections.data"], href: "/profile/data", anchor: "profile-data-export", labelKey: "settings.profilePage.data.exportTitle", icon: "users" },
];

/** Abschnitts-Titel, die nur als Unterzeile dienen (kein eigener Treffer, z. B. Dialogtitel). */
export const SETTING_SECTIONS: Record<string, string> = {
  invoiceSettings: "finances.invoices.settingsTitle",
  bankSettings: "finances.bank.settingsTitle",
};

const BY_ANCHOR = new Map(SETTING_DEFS.flatMap((def) => (def.anchor ? [[def.anchor, def] as const] : [])));

/** Registry-Eintrag zu einer Sprungmarke (nur bekannte Marken lösen einen Sprung aus). */
export function isAnchorKnown(anchor: string): SettingDef | null {
  return BY_ANCHOR.get(anchor) ?? null;
}

type HasT = ((key: string) => string) & { has?: (key: string) => boolean };

function allowed(def: SettingDef, session: SessionInfo | null, visiblePages: Set<string>): boolean {
  if (def.page === PROFILE ? !session?.user : !visiblePages.has(def.page)) return false;
  if (def.permission && !can(session, def.permission)) return false;
  if (def.feature && featureAccess(session, def.feature) === "none") return false;
  return true;
}

export function buildSettingEntries(
  session: SessionInfo | null,
  visiblePages: Set<string>,
  tNav: (key: string) => string,
  tSearch: HasT,
  pageLabel: (href: string) => string | undefined,
): SearchEntry[] {
  const label = (id: string) => tSearch(`settingEntries.${id}.label`);
  const sectionLabel = (id: string) => (SETTING_SECTIONS[id] ? tSearch(`settingSections.${id}`) : label(id));
  return SETTING_DEFS.filter((def) => allowed(def, session, visiblePages)).map((def) => {
    const keywords = `settingEntries.${def.id}.keywords`;
    const page = def.pageKeys ? def.pageKeys.map((key) => tNav(key)).join(" › ") : pageLabel(def.page);
    return {
      id: `setting:${def.id}`,
      group: "settings",
      label: label(def.id),
      sublabel: [page, def.section ? sectionLabel(def.section) : null].filter(Boolean).join(" › ") || undefined,
      keywords: tSearch.has?.(keywords) ? tSearch(keywords) : undefined,
      icon: def.icon,
      href: def.anchor ? `${def.href}#${def.anchor}` : def.href,
    };
  });
}
