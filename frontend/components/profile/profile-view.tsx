"use client";

import Link from "next/link";
import type { Route } from "next";
import { type ReactNode, useCallback, useEffect, useRef, useState } from "react";
import { useTranslations } from "next-intl";

import { NotificationPreferencesPanel } from "@/components/notifications/notification-preferences-panel";
import { ProfileAccountSection } from "@/components/profile/profile-account-section";
import { ProfileDataSection } from "@/components/profile/profile-data-section";
import { ProfileIcon, type ProfileIconName } from "@/components/profile/profile-icons";
import { ProfileMobileView } from "@/components/profile/profile-mobile";
import { ProfileSecuritySection } from "@/components/profile/profile-security-section";
import { InboxSubjectSeen } from "@/components/notifications/inbox-subject-seen";
import { Badge } from "@/components/ui/badge";
import { DocsLink } from "@/components/ui/help-popover";
import { useConfirm } from "@/contexts/confirm-context";
import { useShellAccount } from "@/contexts/shell-account-context";
import { useContentIsMobile } from "@/lib/hooks/use-is-mobile";
import { can, rolesLabel } from "@/lib/permissions";
import { PROFILE_SECTIONS, type ProfileSection } from "@/lib/profile/sections";
import type { NotificationPreferences, SessionInfo, UserSummary } from "@/types/api";

const SECTION_ICONS: Record<ProfileSection, ProfileIconName> = {
  profile: "user",
  notifications: "bell",
  security: "shield",
  connections: "link",
  data: "data",
  setup: "check",
};

type Props = {
  section: ProfileSection;
  /** /profile/account: auf dem Smartphone der Bildschirm «Angaben», am Computer wie /profile */
  account?: boolean;
  session: SessionInfo;
  /** GET /api/users/me (Vor-/Nachname, Rollen, Eintritt, MFA-Status); null, wenn nicht ladbar */
  me: UserSummary | null;
  notifications: NotificationPreferences | null;
  /** Inhalt eines Bereichs mit eigenen Serverdaten (Verbindungen: app/profile/connections/page.tsx) */
  children?: ReactNode;
};

/** Initialen für den Avatar: Vor- und Nachname, sonst die ersten zwei Wörter des Anzeigenamens. */
export function profileInitials(first: string | null | undefined, last: string | null | undefined, display: string): string {
  const parts = first?.trim() && last?.trim() ? [first.trim(), last.trim()] : display.trim().split(/\s+/);
  return parts.filter(Boolean).slice(0, 2).map((part) => part.charAt(0).toUpperCase()).join("") || "?"; // i18n-ok: Platzhalter-Zeichen, kein Text
}

/**
 * «Mein Profil» (Design «hocX Benutzerprofil», 2026-11-29): Kopf mit Person, Badges und Abmelden,
 * links die Bereiche als Links (eigene Routen), rechts der Inhalt des Bereichs. Ersetzt den
 * früheren Profil-Dialog mit Reitern; alle Funktionen von dort stehen in den Bereichen.
 * 1.9.1: Bereich «Verbindungen» (Inhalt kommt als `children` von der Route).
 */
export function ProfileView({ section, account: accountScreen = false, session, me, notifications, children }: Props) {
  const t = useTranslations("settings.profilePage");
  const tNav = useTranslations("nav");
  const confirm = useConfirm();
  const account = useShellAccount();
  const mobile = useContentIsMobile();
  const user = session.user;
  const displayName = me?.display_name ?? user?.display_name ?? "";
  const email = me?.email ?? user?.email ?? "";
  const tenantName = session.current_tenant?.name ?? me?.tenant_name ?? "";
  const roles = rolesLabel(me?.roles ?? session.roles, tNav);
  const mfaEnabled = me?.mfa_enabled ?? false;
  const mfaRequired = Boolean(session.current_tenant?.require_mfa);
  const mailOff = notifications ? !notifications.email_enabled : false;

  // «Automatisch gespeichert» neben dem Titel (Design): kurz sichtbar, als Statusmeldung vorgelesen
  const [saved, setSaved] = useState("");
  const savedTimer = useRef<number | null>(null);
  const announceSaved = useCallback((message: string) => {
    setSaved(message);
    if (savedTimer.current) window.clearTimeout(savedTimer.current);
    savedTimer.current = window.setTimeout(() => setSaved(""), 2400);
  }, []);
  useEffect(() => () => { if (savedTimer.current) window.clearTimeout(savedTimer.current); }, []);

  async function logout() {
    if (!account) return;
    const ok = await confirm({ title: t("logout.title"), message: t("logout.message"), confirmLabel: tNav("logout"), tone: "danger" });
    if (ok) await account.logout();
  }

  const mfaBadge = mfaEnabled
    ? { variant: "success" as const, label: t("hero.mfaActive") }
    : mfaRequired
      ? { variant: "warning" as const, label: t("hero.mfaMissing") }
      : { variant: "neutral" as const, label: t("hero.mfaOff") };

  const initials = profileInitials(me?.first_name ?? user?.first_name, me?.last_name ?? user?.last_name, displayName);

  // Smartphone/Tablet (1.11, Design «hocX Profil Mobile»): Einstieg mit Liste, Bereiche als Bildschirme
  if (mobile) {
    return (
      <ProfileMobileView
        section={section}
        hub={section === "profile" && !accountScreen}
        session={session}
        me={me}
        notifications={notifications}
        initials={initials}
        displayName={displayName}
        email={email}
        tenantName={tenantName}
        roles={roles}
        mfaBadge={mfaBadge}
        mailOff={mailOff}
        onLogout={account ? () => void logout() : null}
      >
        {children}
      </ProfileMobileView>
    );
  }

  return (
    <div className="profile-page">
      <section className="profile-hero" aria-label={t("hero.label")}>
        <div className="profile-hero-band" aria-hidden="true" />
        <div className="profile-hero-body">
          <span className="profile-avatar" aria-hidden="true">{initials}</span>
          <div className="profile-hero-text">
            <h1 className="profile-hero-name">{displayName}</h1>
            <div className="profile-hero-meta">
              {email ? <span className="profile-hero-email">{email}</span> : null}
              {roles ? <Badge variant="info">{roles}</Badge> : null}
              {tenantName ? <Badge variant="neutral">{tenantName}</Badge> : null}
              <Badge variant={mfaBadge.variant} dot>{mfaBadge.label}</Badge>
            </div>
          </div>
          {account ? (
            <button type="button" className="button-secondary button-danger profile-hero-logout" onClick={() => void logout()}>
              <ProfileIcon name="logout" />
              {tNav("logout")}
            </button>
          ) : null}
        </div>
      </section>

      <div className="profile-layout">
        <nav className="profile-nav" aria-label={t("nav.label")}>
          {/* Einrichtung (1.11): Admins sehen ihre Schritte unter Einstellungen › Einrichtung */}
          {PROFILE_SECTIONS.filter((entry) => entry.id !== "setup" || section === "setup" || !can(session, "settings.manage")).map((entry) => {
            const active = entry.id === section;
            const warn = entry.id === "notifications" && mailOff;
            return (
              <Link
                key={entry.id}
                href={entry.href as Route}
                className={active ? "profile-nav-link profile-nav-link-active" : "profile-nav-link"}
                aria-current={active ? "page" : undefined}
              >
                <ProfileIcon name={SECTION_ICONS[entry.id]} size={18} className="profile-nav-icon" />
                <span className="profile-nav-text">
                  <span className="profile-nav-label">{tNav(`profileSections.${entry.id}`)}</span>
                  <span className="profile-nav-sub">{t(`nav.${entry.id}`)}</span>
                </span>
                {warn ? (
                  <span className="profile-nav-warn" role="img" aria-label={t("nav.mailOff")} />
                ) : null}
              </Link>
            );
          })}
          <div className="profile-nav-docs">
            {section === "security" ? (
              <DocsLink page="konto" anchor="mfa">{t("docs.security")}</DocsLink>
            ) : section === "notifications" ? (
              <DocsLink page="benachrichtigungen">{t("docs.notifications")}</DocsLink>
            ) : section === "connections" ? (
              <DocsLink page="verknuepfungen">{t("docs.connections")}</DocsLink>
            ) : (
              <DocsLink page="konto">{t("docs.account")}</DocsLink>
            )}
          </div>
        </nav>

        <div className="profile-content">
          <div className="profile-content-head">
            <div>
              <h2 className="profile-content-title">{tNav(`profileSections.${section}`)}</h2>
              <p className="muted">{t(`descriptions.${section}`)}</p>
            </div>
            <span className="profile-saved" role="status">
              {saved ? (
                <>
                  <ProfileIcon name="check" size={14} />
                  {saved}
                </>
              ) : null}
            </span>
          </div>
          <div className="profile-blocks">
            {section === "profile" ? (
              <ProfileAccountSection me={me} session={session} tenantName={tenantName} roles={roles} onSaved={announceSaved} mailOff={mailOff} />
            ) : null}
            {section === "notifications" ? (
              <NotificationPreferencesPanel open initial={notifications} email={email} onSaved={() => announceSaved(t("savedAuto"))} />
            ) : null}
            {section === "security" ? (
              <>
                {/* Sicherheitshinweise (neues Gerät, Passwort geändert …) sind hier angesehen (1.11) */}
                <InboxSubjectSeen type="account" subjectRef="self" />
                <ProfileSecuritySection email={email} displayName={displayName} />
              </>
            ) : null}
            {section === "data" ? <ProfileDataSection tenantName={tenantName} /> : null}
            {children}
          </div>
        </div>
      </div>
    </div>
  );
}
