"use client";

import { useEffect, useState } from "react";
import { useTranslations } from "next-intl";

import { ProfileCallout, ProfileCard } from "@/components/profile/profile-blocks";
import { ProfileIcon } from "@/components/profile/profile-icons";
import { PmCallout, PmCustomRow, PmGroup, PmInfoRow } from "@/components/profile/profile-mobile-ui";
import { Badge } from "@/components/ui/badge";
import { LoadState } from "@/components/ui/load-state";
import { useToast } from "@/contexts/toast-context";
import { browserApiFetch } from "@/lib/api/client";
import type { NotificationPreference, NotificationPreferences } from "@/types/api";

// Gruppen wie im Design «hocX Benachrichtigungen» (Einstellungen). Eine neue Kategorie ohne Eintrag
// hier landet unter «Weitere», damit nie ein Schalter verschwindet.
type GroupKey = "tasks" | "events" | "submissions" | "connections" | "security" | "org" | "other";
const GROUP_OF: Record<string, GroupKey> = {
  todo_new: "tasks",
  todo_reminders: "tasks",
  todo_submissions: "tasks",
  fines: "tasks",
  setup_reminders: "tasks",
  events: "events",
  event_reminders: "events",
  meeting_mail: "events",
  time_reminders: "tasks",
  submission_changes: "submissions",
  submission_arrivals: "submissions",
  exports: "submissions",
  imports: "submissions",
  integrations: "connections",
  integration_events: "connections",
  security_logins: "security",
  account: "security",
  circle_changes: "security",
  publication: "security",
  claude_access: "org",
  platform_notices: "org",
  platform_announcements: "org",
  storage_alerts: "org",
};
const GROUP_ORDER: GroupKey[] = ["tasks", "events", "submissions", "connections", "security", "org", "other"];
type Channel = "app" | "mail";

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

/** Eigene Benachrichtigungen im Profil: je Kategorie «In hocX» und «E-Mail». Jeder Schalter
 * speichert sofort; mindestens ein Kanal bleibt an. Pflichtmitteilungen kommen immer per Mail. */
export function NotificationPreferencesPanel({ open, initial = null, email, onSaved, variant = "cards" }: Props) {
  const t = useTranslations("settings.profileModal.notifications");
  const showToast = useToast();
  const [data, setData] = useState<NotificationPreferences | null>(initial);
  const [busy, setBusy] = useState(false);
  const [loadError, setLoadError] = useState<string | null>(null);
  const [attempt, setAttempt] = useState(0);

  useEffect(() => {
    if (!open || initial) return;
    let cancelled = false;
    setLoadError(null);
    browserApiFetch<NotificationPreferences>("/api/users/me/notification-preferences")
      .then((loaded) => { if (!cancelled) setData(loaded); })
      .catch((error) => { if (!cancelled) setLoadError(error instanceof Error ? error.message : t("loadFailed")); });
    return () => { cancelled = true; };
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [open, attempt]);

  async function toggle(preference: NotificationPreference, channel: Channel, value: boolean) {
    const mail = channel === "mail" ? value : preference.enabled;
    const app = channel === "app" ? value : preference.app_enabled;
    if (!mail && !app) {
      showToast(t("oneChannel"), "info");
      return;
    }
    setBusy(true);
    try {
      setData(await browserApiFetch<NotificationPreferences>("/api/users/me/notification-preferences", {
        method: "PUT",
        body: JSON.stringify({ preferences: [channel === "mail" ? { category: preference.category, enabled: value } : { category: preference.category, app_enabled: value }] }),
      }));
      onSaved?.();
    } catch (error) {
      showToast(error instanceof Error ? error.message : t("saveFailed"), "error");
    } finally {
      setBusy(false);
    }
  }

  if (!data) return <LoadState failed={loadError} onRetry={() => setAttempt((value) => value + 1)} loadingLabel={t("loading")} />;
  const groups = GROUP_ORDER.map((key) => ({
    key,
    items: data.preferences.filter((preference) => (GROUP_OF[preference.category] ?? "other") === key),
  })).filter((group) => group.items.length > 0);

  function label(preference: NotificationPreference) {
    const key = `category.${preference.category}.label`;
    return t.has(key) ? t(key) : preference.category;
  }

  function channelCell(preference: NotificationPreference, channel: Channel) {
    const name = label(preference);
    if (channel === "mail" && preference.mail_locked) {
      return <span className="inbox-pref-always" title={t("alwaysHint")}>{t("always")}</span>;
    }
    const available = channel === "mail" ? preference.mail_available : preference.app_available;
    if (!available) return <span className="inbox-pref-always muted" aria-label={t(channel === "mail" ? "noMail" : "noApp", { name })}>–</span>;
    const checked = channel === "mail" ? preference.enabled : preference.app_enabled;
    return (
      <label className="inbox-pref-switch">
        <input
          type="checkbox"
          role="switch"
          aria-label={t(channel === "mail" ? "switchMail" : "switchApp", { name })}
          checked={checked}
          disabled={busy}
          onChange={(event) => void toggle(preference, channel, event.target.checked)}
        />
        <span className="album-picker-switch-track" aria-hidden="true" />
      </label>
    );
  }

  const channelHead = (
    <div className="profile-notification-head inbox-pref-head" aria-hidden="true">
      <span>{t("columnNotification")}</span>
      <span>{t("columnApp")}</span>
      <span>{t("columnEmail")}</span>
    </div>
  );

  const channelRow = (preference: NotificationPreference) => (
    <div key={preference.category} className="profile-notification-row inbox-pref-row">
      <span className="profile-toggle-text">
        <span>{label(preference)}</span>
        {t.has(`category.${preference.category}.hint`) ? <span className="field-help">{t(`category.${preference.category}.hint`)}</span> : null}
      </span>
      {channelCell(preference, "app")}
      {channelCell(preference, "mail")}
    </div>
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
          <PmGroup key={group.key} label={t(`groups.${group.key}`)} className="pm-switch-group profile-notification-group">
            <PmCustomRow>{channelHead}</PmCustomRow>
            {group.items.map((preference) => (
              <PmCustomRow key={preference.category}>{channelRow(preference)}</PmCustomRow>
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
        <ProfileCard
          key={group.key}
          title={t(`groups.${group.key}`)}
          className="profile-notification-group"
          actions={group.key === "org" ? <Badge variant="neutral">{t("adminOnly")}</Badge> : undefined}
        >
          {channelHead}
          {group.items.map(channelRow)}
        </ProfileCard>
      ))}
      <ProfileCallout title={t("alwaysTitle")}>{t("securityNote")}</ProfileCallout>
    </>
  );
}
