"use client";

import { useState } from "react";
import { useLocale, useTranslations } from "next-intl";

import { ProfileCallout, ProfileCard } from "@/components/profile/profile-blocks";
import { ProfileContactSection } from "@/components/profile/profile-contact-section";
import { ProfileEmailChange } from "@/components/profile/profile-email-change";
import { ProfileLanguageModal, languageDisplayName } from "@/components/profile/profile-language-modal";
import { SegmentedControl } from "@/components/ui/segmented-control";
import { useShellAccount, type ThemePreference } from "@/contexts/shell-account-context";
import { defaultLocale, isLocale, localeConfig } from "@/i18n/locale-config.generated";
import { formatDate } from "@/lib/utils/format";
import type { SessionInfo, UserSummary } from "@/types/api";

type Props = {
  me: UserSummary | null;
  session: SessionInfo;
  tenantName: string;
  roles: string;
  onSaved: (message: string) => void;
  /** Mailversand nicht eingerichtet (Login-E-Mail lässt sich dann nicht selbst ändern) */
  mailOff?: boolean;
};

/** Bereich «Profil»: Angaben aus dem Mitgliedereintrag (nur lesen), Sprache, Darstellung. */
export function ProfileAccountSection({ me, session, tenantName, roles, onSaved, mailOff = false }: Props) {
  const t = useTranslations("settings.profilePage.account");
  const tNav = useTranslations("nav");
  const uiLocale = useLocale();
  const account = useShellAccount();
  const [languageOpen, setLanguageOpen] = useState(false);
  const user = session.user;
  const stored = me?.preferred_language ?? user?.preferred_language ?? defaultLocale;
  const current = isLocale(stored) ? stored : defaultLocale;
  const empty = t("empty");
  const roleValue = roles ? (me?.joined_at ? t("roleSince", { roles, date: formatDate(me.joined_at) }) : roles) : empty;

  const facts: { label: string; value: string }[] = [
    { label: t("firstName"), value: me?.first_name ?? user?.first_name ?? "" },
    { label: t("lastName"), value: me?.last_name ?? user?.last_name ?? "" },
    { label: t("displayName"), value: me?.display_name ?? user?.display_name ?? "" },
    { label: t("email"), value: me?.email ?? user?.email ?? "" },
    { label: t("role"), value: roleValue },
  ];

  const themeOptions: { value: ThemePreference; label: string }[] = [
    { value: "light", label: tNav("themeLight") },
    { value: "dark", label: tNav("themeDark") },
    { value: "auto", label: tNav("themeAuto") },
  ];

  return (
    <>
      <ProfileCard width="wide" title={t("personalTitle")} description={tenantName ? t("personalDescription", { tenant: tenantName }) : t("personalDescriptionNoTenant")}>
        <dl className="profile-facts">
          {facts.map((fact) => (
            <div key={fact.label} className="profile-fact">
              <dt className="field-label">{fact.label}</dt>
              <dd>{fact.value || empty}</dd>
            </div>
          ))}
        </dl>
      </ProfileCard>
      <ProfileCallout width="narrow" title={t("whyTitle")}>
        {t("whyText")}
      </ProfileCallout>

      <ProfileContactSection onSaved={onSaved} />

      {me ? <ProfileEmailChange me={me} mailOff={mailOff} /> : null}

      <ProfileCard width="wide" title={t("languageTitle")} description={t("languageDescription")}>
        <div className="profile-row" data-search-anchor="profile-language">
          <span className="profile-row-mark" aria-hidden="true">{current.toUpperCase()}</span>
          <span className="profile-row-text">
            <strong>{localeConfig[current].nativeLabel}</strong>
            <span className="field-help">{t("languageSub", { name: languageDisplayName(current, uiLocale) })}</span>
          </span>
          <button type="button" className="button-secondary" onClick={() => setLanguageOpen(true)} aria-label={t("languageChangeLabel")}>
            {t("languageChange")}
          </button>
        </div>
      </ProfileCard>

      <ProfileCard width="narrow" title={t("appearanceTitle")} description={t("appearanceDescription")}>
        <div className="field-stack" data-search-anchor="profile-appearance">
          <SegmentedControl
            aria-label={t("appearanceTitle")}
            options={themeOptions}
            // Vor dem Lesen der gespeicherten Wahl nichts als gewählt zeigen (sonst springt die Auswahl)
            value={account?.themeReady ? account.themePreference : ("" as ThemePreference)}
            onChange={(value) => {
              account?.selectTheme(value);
              onSaved(t("appearanceSaved"));
            }}
          />
          <span className="field-help">{t("appearanceHelp")}</span>
        </div>
      </ProfileCard>

      {languageOpen ? (
        <ProfileLanguageModal
          current={current}
          onClose={() => setLanguageOpen(false)}
          onSaved={() => {
            setLanguageOpen(false);
            onSaved(t("languageSaved"));
          }}
        />
      ) : null}
    </>
  );
}
