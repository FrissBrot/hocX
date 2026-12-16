"use client";

import { type ReactNode, useEffect, useState } from "react";
import { useSearchParams } from "next/navigation";
import { useLocale, useTranslations } from "next-intl";

import { InboxSubjectSeen } from "@/components/notifications/inbox-subject-seen";
import { NotificationPreferencesPanel } from "@/components/notifications/notification-preferences-panel";
import { ProfileContactSection } from "@/components/profile/profile-contact-section";
import { ProfileEmailChange } from "@/components/profile/profile-email-change";
import type { ProfileIconName } from "@/components/profile/profile-icons";
import { ProfileLanguageModal, languageDisplayName } from "@/components/profile/profile-language-modal";
import { PmButtonRow, PmGroup, PmHeader, PmInfoRow, PmLinkRow } from "@/components/profile/profile-mobile-ui";
import { ProfileSecurityMobile } from "@/components/profile/profile-security-mobile";
import { ProfileSheetConfirmProvider } from "@/components/profile/profile-sheet-confirm";
import { Badge, type BadgeVariant } from "@/components/ui/badge";
import { useDocsUrl } from "@/components/ui/help-popover";
import { ProtectedExportForm } from "@/components/ui/protected-export-modal";
import { SegmentedControl } from "@/components/ui/segmented-control";
import { useLocalConfirm } from "@/contexts/local-confirm-context";
import { useShellAccount, type ThemePreference } from "@/contexts/shell-account-context";
import { defaultLocale, isLocale, localeConfig } from "@/i18n/locale-config.generated";
import { browserApiFetch } from "@/lib/api/client";
import { CALDAV_API } from "@/lib/caldav";
import { openConnections } from "@/lib/claude-access/config";
import { CLAUDE_API, claudeFeatureEnabled } from "@/lib/claude-access/paths";
import type { ClaudeConnection } from "@/lib/claude-access/types";
import { can } from "@/lib/permissions";
import { PROFILE_ACCOUNT_HREF, PROFILE_HREF, PROFILE_SECTIONS, type ProfileSection } from "@/lib/profile/sections";
import { formatDate } from "@/lib/utils/format";
import type { CalendarFeed, NotificationPreferences, SessionInfo, UserSummary } from "@/types/api";

const SECTION_ICONS: Record<ProfileSection, ProfileIconName> = {
  profile: "user",
  notifications: "bell",
  security: "shield",
  connections: "link",
  data: "data",
  setup: "check",
};

// Inhalt der Selbstauskunft wie backend/app/services/data_export/personal.py::collect
const DATA_CONTENTS: { key: string; icon: ProfileIconName }[] = [
  { key: "account", icon: "user" },
  { key: "attendance", icon: "calendar" },
  { key: "tasks", icon: "check" },
  { key: "files", icon: "file" },
  { key: "security", icon: "shield" },
];

export type ProfileMobileProps = {
  section: ProfileSection;
  /** /profile selbst: Einstieg mit allen Bereichen (Angaben stehen unter /profile/account) */
  hub: boolean;
  session: SessionInfo;
  me: UserSummary | null;
  notifications: NotificationPreferences | null;
  initials: string;
  displayName: string;
  email: string;
  tenantName: string;
  roles: string;
  mfaBadge: { variant: BadgeVariant; label: string };
  mailOff: boolean;
  onLogout: (() => void) | null;
  children?: ReactNode;
};

/**
 * «Mein Profil» auf Smartphone und Tablet (Mobile-Shell bis 900 px, Design «hocX Profil Mobile»):
 * /profile ist der Einstieg mit Person, allen Bereichen als Liste und «Abmelden» ganz unten; jeder
 * Bereich ist ein eigener Bildschirm mit «‹ Profil». Inhalte und Speichern wie am Computer.
 */
export function ProfileMobileView(props: ProfileMobileProps) {
  const { section, hub, children } = props;
  const t = useTranslations("settings.profilePage");
  const tMobile = useTranslations("settings.profilePage.mobile");
  const tNav = useTranslations("nav");
  const params = useSearchParams();
  // Unteransicht der Verbindungen (Gerät, Kalender-Abo, Claude) bzw. der Sicherheit (Aktivität)
  // bringt ihren eigenen Kopf mit
  const subView = (section === "connections" || section === "security") && Boolean(params?.get("view"));

  if (hub) {
    return (
      <ProfileSheetConfirmProvider>
        <ProfileMobileHub {...props} />
      </ProfileSheetConfirmProvider>
    );
  }
  return (
    <ProfileSheetConfirmProvider>
    <div className="mobile-page pm-page">
      {subView ? null : (
        <PmHeader
          backLabel={tMobile("back")}
          backHref={PROFILE_HREF}
          title={section === "profile" ? tMobile("accountTitle") : tNav(`profileSections.${section}`)}
          text={t(`descriptions.${section}`)}
        />
      )}
      <div className="pm-body">
        {section === "profile" ? <MobileAccount {...props} /> : null}
        {section === "notifications" ? <NotificationPreferencesPanel open initial={props.notifications} email={props.email} variant="mobile" /> : null}
        {section === "security" ? (
          <>
            {/* Sicherheitshinweise (neues Gerät, Passwort geändert …) sind hier angesehen (1.11) */}
            <InboxSubjectSeen type="account" subjectRef="self" />
            <ProfileSecurityMobile email={props.email} displayName={props.displayName} />
          </>
        ) : null}
        {section === "data" ? <MobileData tenantName={props.tenantName} /> : null}
        {children}
      </div>
    </div>
    </ProfileSheetConfirmProvider>
  );
}

/** Anzahl aktiver Verbindungen für «Verbindungen · 3 aktiv» (nur Anzeige, ohne Antwort ohne Zahl). */
function useActiveConnections(session: SessionInfo): number | null {
  const [count, setCount] = useState<number | null>(null);
  useEffect(() => {
    let cancelled = false;
    const canRead = can(session, "meetings.read");
    void Promise.all([
      browserApiFetch<CalendarFeed[]>("/api/calendar-feeds").catch(() => []),
      canRead ? browserApiFetch<{ status: string }[]>(CALDAV_API.connections).catch(() => []) : Promise.resolve([]),
      claudeFeatureEnabled(session) ? browserApiFetch<ClaudeConnection[]>(CLAUDE_API.connections).catch(() => []) : Promise.resolve([]),
    ]).then(([feeds, devices, claude]) => {
      if (cancelled) return;
      const active =
        (feeds ?? []).filter((feed) => feed.status === "active").length +
        (devices ?? []).filter((device) => device.status === "active").length +
        openConnections(claude ?? []).length;
      setCount(active);
    });
    return () => {
      cancelled = true;
    };
  }, [session]);
  return count;
}

function ProfileMobileHub({ session, initials, displayName, email, tenantName, roles, mfaBadge, mailOff, onLogout }: ProfileMobileProps) {
  const t = useTranslations("settings.profilePage");
  const tMobile = useTranslations("settings.profilePage.mobile");
  const tNav = useTranslations("nav");
  const confirm = useLocalConfirm();
  const shell = useShellAccount();
  // Rückfrage «Abmelden?» als Blatt von unten (Bildschirm 1 → Bestätigung)
  const logout = shell
    ? () => {
        void confirm({ title: t("logout.title"), message: t("logout.message"), confirmLabel: tNav("logout"), tone: "danger" }).then((ok) => {
          if (ok) void shell.logout();
        });
      }
    : onLogout;
  const docs = useDocsUrl("konto");
  const active = useActiveConnections(session);
  return (
    <div className="mobile-page pm-page">
      <section className="pm-hero" aria-label={t("hero.label")}>
        <span className="pm-avatar" aria-hidden="true">
          {initials}
        </span>
        <h1 className="pm-hero-name">{displayName}</h1>
        {email ? <span className="pm-hero-email">{email}</span> : null}
        <span className="pm-hero-badges">
          {roles ? <Badge variant="info">{roles}</Badge> : null}
          {tenantName ? <Badge variant="neutral">{tenantName}</Badge> : null}
          <Badge variant={mfaBadge.variant} dot>
            {mfaBadge.label}
          </Badge>
        </span>
      </section>
      <div className="pm-body">
        <nav aria-label={t("nav.label")}>
          <PmGroup>
            {/* Einrichtung nur für Konten ohne settings.manage (wie am Computer, profile-view.tsx) */}
            {PROFILE_SECTIONS.filter((entry) => entry.id !== "setup" || !can(session, "settings.manage")).map((entry) => {
              const warn = entry.id === "notifications" && mailOff;
              return (
                <PmLinkRow
                  key={entry.id}
                  href={entry.id === "profile" ? PROFILE_ACCOUNT_HREF : entry.href}
                  icon={SECTION_ICONS[entry.id]}
                  title={entry.id === "profile" ? tMobile("accountTitle") : tNav(`profileSections.${entry.id}`)}
                  sub={warn ? t("nav.mailOff") : t(`nav.${entry.id}`)}
                  dotLabel={warn ? t("nav.mailOff") : undefined}
                  right={entry.id === "connections" && active ? tMobile("activeCount", { count: active }) : undefined}
                />
              );
            })}
          </PmGroup>
        </nav>
        {docs ? (
          <PmGroup>
            <PmLinkRow href={docs} external icon="help" title={t("docs.account")} />
          </PmGroup>
        ) : null}
        {logout ? (
          <button type="button" className="button-secondary button-danger pm-block-button" onClick={logout}>
            {tNav("logout")}
          </button>
        ) : null}
      </div>
    </div>
  );
}

/** Bildschirm «Angaben»: was die Verwaltung pflegt (ohne Pfeil), Login-E-Mail, Sprache, Darstellung. */
function MobileAccount({ me, session, tenantName, roles, mailOff }: ProfileMobileProps) {
  const t = useTranslations("settings.profilePage.account");
  const tNav = useTranslations("nav");
  const uiLocale = useLocale();
  const account = useShellAccount();
  const [languageOpen, setLanguageOpen] = useState(false);
  const [savedNote, setSavedNote] = useState("");
  const user = session.user;
  const stored = me?.preferred_language ?? user?.preferred_language ?? defaultLocale;
  const current = isLocale(stored) ? stored : defaultLocale;
  const empty = t("empty");
  const roleValue = roles ? (me?.joined_at ? t("roleSince", { roles, date: formatDate(me.joined_at) }) : roles) : empty;
  const themeOptions: { value: ThemePreference; label: string }[] = [
    { value: "auto", label: tNav("themeAuto") },
    { value: "light", label: tNav("themeLight") },
    { value: "dark", label: tNav("themeDark") },
  ];
  return (
    <>
      <PmGroup label={t("personalTitle")} foot={`${tenantName ? t("personalDescription", { tenant: tenantName }) : t("personalDescriptionNoTenant")} ${t("whyText")}`}>
        <PmInfoRow title={me?.first_name ?? user?.first_name ?? empty} sub={t("firstName")} />
        <PmInfoRow title={me?.last_name ?? user?.last_name ?? empty} sub={t("lastName")} />
        <PmInfoRow title={me?.display_name ?? user?.display_name ?? empty} sub={t("displayName")} />
        <PmInfoRow title={roleValue} sub={t("role")} />
      </PmGroup>
      <ProfileContactSection variant="mobile" onSaved={setSavedNote} />
      {me ? <ProfileEmailChange me={me} mailOff={mailOff} variant="mobile" /> : null}
      <PmGroup label={t("languageTitle")} foot={t("languageDescription")}>
        <PmButtonRow
          icon="globe"
          title={localeConfig[current].nativeLabel}
          sub={t("languageSub", { name: languageDisplayName(current, uiLocale) })}
          right={t("languageChange")}
          onClick={() => setLanguageOpen(true)}
        />
      </PmGroup>
      <div className="pm-group">
        <h2 className="pm-group-label" id="pm-appearance-label">
          {t("appearanceTitle")}
        </h2>
        <SegmentedControl
          aria-labelledby="pm-appearance-label"
          className="pm-segmented"
          options={themeOptions}
          value={account?.themeReady ? account.themePreference : ("" as ThemePreference)}
          onChange={(value) => {
            account?.selectTheme(value);
            setSavedNote(t("appearanceSaved"));
          }}
        />
        <p className="pm-foot">
          {t("appearanceDescription")} {t("appearanceHelp")}
        </p>
        <span className="visually-hidden" role="status">
          {savedNote}
        </span>
      </div>
      {languageOpen ? (
        <ProfileLanguageModal
          current={current}
          onClose={() => setLanguageOpen(false)}
          onSaved={() => {
            setLanguageOpen(false);
            setSavedNote(t("languageSaved"));
          }}
        />
      ) : null}
    </>
  );
}

/** Bildschirm «Meine Daten»: Inhalt, Export mit Passwort, Hinweis zum Löschen. */
function MobileData({ tenantName }: { tenantName: string }) {
  const t = useTranslations("settings.profilePage.data");
  const tModal = useTranslations("settings.profileModal");
  return (
    <>
      <PmGroup label={t("contentsTitle")}>
        {DATA_CONTENTS.map((item) => (
          <PmInfoRow key={item.key} icon={item.icon} title={t(`contents.${item.key}.title`)} sub={t(`contents.${item.key}.text`)} />
        ))}
      </PmGroup>
      <div className="pm-group">
        <h2 className="pm-group-label">{t("exportTitle")}</h2>
        <div className="pm-card">
          <ProtectedExportForm path="/api/users/me/personal-data" fallbackFilename="hocx-data.zip" submitLabel={tModal("personalData.download")} />
        </div>
      </div>
      <PmGroup label={t("deleteTitle")}>
        <PmInfoRow icon="info" title={t("deleteTitle")} sub={tenantName ? t("deleteText", { tenant: tenantName }) : t("deleteTextNoTenant")} />
      </PmGroup>
    </>
  );
}
