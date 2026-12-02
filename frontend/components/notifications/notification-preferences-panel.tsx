"use client";

import { useEffect, useState } from "react";
import { useTranslations } from "next-intl";

import { ProfileCallout, ProfileCard } from "@/components/profile/profile-blocks";
import { ProfileIcon } from "@/components/profile/profile-icons";
import { PmCallout, PmCustomRow, PmGroup, PmInfoRow } from "@/components/profile/profile-mobile-ui";
import { useToast } from "@/contexts/toast-context";
import { browserApiFetch } from "@/lib/api/client";
import type { NotificationCategory, NotificationPreferences } from "@/types/api";

// Gruppen wie im Design «hocX Benutzerprofil». Eine neue Kategorie ohne Eintrag hier landet unter
// «Weitere», damit nie ein Schalter verschwindet.
type GroupKey = "tasks" | "submissions" | "security" | "other";
const GROUP_OF: Partial<Record<NotificationCategory, GroupKey>> = {
  todo_new: "tasks",
  todo_reminders: "tasks",
  fines: "tasks",
  todo_submissions: "tasks",
  submission_changes: "submissions",
  exports: "submissions",
  imports: "submissions",
  integrations: "submissions",
  claude_access: "security",
  security_logins: "security",
};
const GROUP_ORDER: GroupKey[] = ["tasks", "submissions", "security", "other"];

type Props = {
  open: boolean;
  /** Serverseitig vorgeladen (Profilseite); ohne: beim Öffnen laden */
  initial?: NotificationPreferences | null;
  /** Empfangsadresse für den Hinweis «E-Mails gehen an …» */
  email?: string;
  onSaved?: () => void;
  /** Smartphone (1.11): Gruppen als Listen, Sicherheit als feste Zeile «Immer» */
  variant?: "cards" | "mobile";
};

/** Eigene E-Mail-Benachrichtigungen im Profil. Jeder Schalter speichert sofort. */
export function NotificationPreferencesPanel({ open, initial = null, email, onSaved, variant = "cards" }: Props) {
  const t = useTranslations("settings.profileModal.notifications");
  const showToast = useToast();
  const [data, setData] = useState<NotificationPreferences | null>(initial);
  const [busy, setBusy] = useState(false);

  useEffect(() => {
    if (!open || initial) return;
    let cancelled = false;
    browserApiFetch<NotificationPreferences>("/api/users/me/notification-preferences")
      .then((loaded) => { if (!cancelled) setData(loaded); })
      .catch((error) => { if (!cancelled) showToast(error instanceof Error ? error.message : t("loadFailed"), "error"); });
    return () => { cancelled = true; };
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [open]);

  async function toggle(category: NotificationCategory, enabled: boolean) {
    setBusy(true);
    try {
      setData(await browserApiFetch<NotificationPreferences>("/api/users/me/notification-preferences", {
        method: "PUT",
        body: JSON.stringify({ preferences: [{ category, enabled }] }),
      }));
      onSaved?.();
    } catch (error) {
      showToast(error instanceof Error ? error.message : t("saveFailed"), "error");
    } finally {
      setBusy(false);
    }
  }

  if (!data) return <p className="muted">{t("loading")}</p>;
  const groups = GROUP_ORDER.map((key) => ({
    key,
    items: data.preferences.filter((preference) => (GROUP_OF[preference.category] ?? "other") === key),
  })).filter((group) => group.items.length > 0);

  const switchRow = (preference: NotificationPreferences["preferences"][number]) => (
    <label key={preference.category} className="profile-toggle profile-notification-row">
      <span className="profile-toggle-text">
        <span>{t(`category.${preference.category}.label`)}</span>
        <span className="field-help">{t(`category.${preference.category}.hint`)}</span>
      </span>
      <input
        type="checkbox"
        role="switch"
        checked={preference.enabled}
        disabled={busy}
        onChange={(event) => void toggle(preference.category, event.target.checked)}
      />
      <span className="album-picker-switch-track" aria-hidden="true" />
    </label>
  );

  if (variant === "mobile") {
    return (
      <>
        {!data.email_enabled ? (
          <PmCallout tone="warning" icon="warn" title={t("platformOffTitle")} role="status">{t("platformOff")}</PmCallout>
        ) : data.has_email && email ? (
          <PmCallout tone="info" icon="mail">{t("sentTo", { email })}</PmCallout>
        ) : null}
        {!data.has_email ? <PmCallout tone="warning" icon="warn">{t("noEmail")}</PmCallout> : null}
        {groups.map((group) => (
          <PmGroup key={group.key} label={t(`groups.${group.key}`)} className="pm-switch-group">
            {group.items.map((preference) => (
              <PmCustomRow key={preference.category}>{switchRow(preference)}</PmCustomRow>
            ))}
          </PmGroup>
        ))}
        <PmGroup label={t("alwaysTitle")} foot={t("securityNote")}>
          <PmInfoRow icon="shield" title={t("alwaysRow")} right={<span className="pm-locked"><ProfileIcon name="lock" size={13} />{t("always")}</span>} />
        </PmGroup>
      </>
    );
  }

  return (
    <>
      {!data.email_enabled ? (
        <ProfileCallout tone="warning" title={t("platformOffTitle")}>{t("platformOff")}</ProfileCallout>
      ) : data.has_email && email ? (
        <ProfileCallout tone="info">{t("sentTo", { email })}</ProfileCallout>
      ) : null}
      {!data.has_email ? <ProfileCallout tone="warning">{t("noEmail")}</ProfileCallout> : null}
      {groups.map((group) => (
        <ProfileCard key={group.key} title={t(`groups.${group.key}`)} className="profile-notification-group">
          <div className="profile-notification-head" aria-hidden="true">
            <span>{t("columnNotification")}</span>
            <span>{t("columnEmail")}</span>
          </div>
          {group.items.map(switchRow)}
        </ProfileCard>
      ))}
      <ProfileCallout title={t("alwaysTitle")}>{t("securityNote")}</ProfileCallout>
    </>
  );
}
