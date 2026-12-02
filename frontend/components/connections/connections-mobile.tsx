"use client";

import { useCallback, useEffect, useRef, useState } from "react";
import { usePathname, useRouter, useSearchParams } from "next/navigation";
import type { Route } from "next";
import { useLocale, useTranslations } from "next-intl";

import { ClaudeConnectionsSection } from "@/components/claude-access/claude-connections-section";
import { CalendarSubscribeMobile } from "@/components/connections/calendar-subscribe-mobile";
import { CalendarFeedsBlock } from "@/components/connections/connections-view";
import {
  DeviceOptions,
  DeviceWarnings,
  deviceEventsSummary,
  deviceTodosSummary,
  useDeviceActions,
} from "@/components/connections/reminders-section";
import { RemindersWizard } from "@/components/connections/reminders-wizard";
import { PmButtonRow, PmCallout, PmGroup, PmHeader, PmInfoRow, PmLinkRow } from "@/components/profile/profile-mobile-ui";
import type { CalDavConnection, CalDavCredentials, CalDavWritePolicy } from "@/lib/caldav";
import { openConnections } from "@/lib/claude-access/config";
import type { ClaudeAccessMe, ClaudeConnection } from "@/lib/claude-access/types";
import { formatDate, formatDateTime } from "@/lib/utils/format";
import type { CalendarFeed, CalendarFeedKind, CalendarTagOptions } from "@/types/api";

type View = { kind: "list" } | { kind: "device"; id: string } | { kind: "calendar" } | { kind: "calendarNew" } | { kind: "claude" };

function viewFrom(params: URLSearchParams | null): View {
  const view = params?.get("view");
  const id = params?.get("id");
  if (view === "device" && id) return { kind: "device", id };
  if (view === "calendar") return { kind: "calendar" };
  if (view === "calendar-new") return { kind: "calendarNew" };
  if (view === "claude") return { kind: "claude" };
  return { kind: "list" };
}

/**
 * «Mein Profil › Verbindungen» auf dem Smartphone (Design «hocX Profil Mobile», 1.11): oben, was
 * aktiv ist (Zustand, letzter Abruf), darunter, was sich einrichten lässt, und ein Hinweis zum
 * Widerrufen. Ein Gerät, das Kalender-Abo und Claude öffnen je eine eigene Ansicht (`?view=`, damit
 * «Zurück» im Browser funktioniert). Die Bausteine (Assistent, Optionen, Claude) sind dieselben wie am
 * Computer; Claude wird nur eingebunden (Assistent «Claude verbinden» gehört zu Claude-Zugriff).
 */
export function ConnectionsMobile({
  feedKinds,
  initialFeeds,
  tenantName,
  caldavConnections,
  tagOptions,
  mfaActive,
  writePolicy,
  claude,
}: {
  feedKinds: CalendarFeedKind[];
  initialFeeds: CalendarFeed[];
  tenantName: string;
  caldavConnections: CalDavConnection[] | null;
  tagOptions: CalendarTagOptions;
  mfaActive: boolean;
  writePolicy: CalDavWritePolicy | null;
  claude: { me: ClaudeAccessMe; connections: ClaudeConnection[] } | null;
}) {
  const t = useTranslations("connections");
  const tm = useTranslations("connections.mobile");
  const tr = useTranslations("connections.reminders");
  const tClaude = useTranslations("claudeAccess.user");
  const locale = useLocale();
  const router = useRouter();
  const pathname = usePathname();
  const params = useSearchParams();
  const view = viewFrom(params);
  const [devices, setDevices] = useState<CalDavConnection[]>(caldavConnections ?? []);
  const [feeds, setFeeds] = useState<CalendarFeed[]>(initialFeeds);
  const [wizardOpen, setWizardOpen] = useState(false);
  const [resume, setResume] = useState<CalDavCredentials | null>(null);
  const [started, setStarted] = useState<"claude" | null>(null);
  const headingRef = useRef<HTMLHeadingElement>(null);
  const viewKey = view.kind === "device" ? `device:${view.id}` : view.kind;
  const firstView = useRef(true);

  // Nach router.refresh() (Rückkehr aus Claude) kommen frische Serverdaten
  useEffect(() => setDevices(caldavConnections ?? []), [caldavConnections]);
  useEffect(() => setFeeds(initialFeeds), [initialFeeds]);

  // Beim Wechsel der Ansicht: Fokus auf den Titel (Tastatur, Screenreader) und nach oben
  useEffect(() => {
    if (firstView.current) {
      firstView.current = false;
      return;
    }
    window.scrollTo({ top: 0 });
    headingRef.current?.focus();
  }, [viewKey]);

  const go = useCallback(
    (next: string | null) => {
      router.push((next ? `${pathname}?${next}` : pathname) as Route, { scroll: false });
    },
    [router, pathname],
  );

  function backToList() {
    // Claude verwaltet seine Liste selbst: beim Zurückkehren frisch laden
    if (view.kind === "claude") router.refresh();
    setStarted(null);
    go(null);
  }

  const upsert = useCallback((next: CalDavConnection) => {
    setDevices((current) => (current.some((item) => item.id === next.id) ? current.map((item) => (item.id === next.id ? next : item)) : [...current, next]));
  }, []);

  function openWizard(credentials: CalDavCredentials | null = null) {
    setResume(credentials);
    setWizardOpen(true);
  }

  const wizard = caldavConnections ? (
    <RemindersWizard
      open={wizardOpen}
      tenantName={tenantName}
      tagOptions={tagOptions.todos}
      eventTagOptions={tagOptions.events}
      mfaActive={mfaActive}
      writePolicy={writePolicy}
      resume={resume}
      onClose={() => setWizardOpen(false)}
      onCreated={upsert}
      onUseSubscription={
        feedKinds.length > 0
          ? () => {
              setWizardOpen(false);
              go("view=calendar-new");
            }
          : undefined
      }
    />
  ) : null;

  if (view.kind === "device") {
    const device = devices.find((item) => item.id === view.id);
    return (
      <>
        {device ? (
          <DeviceDetail
            key={device.id}
            connection={device}
            tenantName={tenantName}
            tagOptions={tagOptions}
            mfaActive={mfaActive}
            headingRef={headingRef}
            onBack={backToList}
            onChange={upsert}
            onRemoved={() => {
              setDevices((current) => current.filter((item) => item.id !== device.id));
              go(null);
            }}
            onReset={(credentials) => {
              upsert(credentials.connection);
              openWizard(credentials);
            }}
          />
        ) : (
          <PmHeader backLabel={tm("back")} onBack={backToList} title={tm("deviceMissing")} headingRef={headingRef} />
        )}
        {wizard}
      </>
    );
  }

  if (view.kind === "calendarNew" && feedKinds.length > 0) {
    return (
      <CalendarSubscribeMobile
        kinds={feedKinds}
        feeds={feeds}
        tenantName={tenantName}
        headingRef={headingRef}
        onBack={backToList}
        onFeedsChange={setFeeds}
        onDone={backToList}
      />
    );
  }

  if (view.kind === "calendar" && feedKinds.length > 0) {
    return (
      <>
        <PmHeader backLabel={tm("back")} onBack={backToList} title={tm("calendarTitle")} text={t("overview.kinds.calendar.description")} headingRef={headingRef} />
        <div className="connections-mobile-block">
          <CalendarFeedsBlock kinds={feedKinds} initialFeeds={feeds} tenantName={tenantName} tagOptions={tagOptions} started={false} onFeedsChange={setFeeds} />
          <button type="button" className="button-secondary pm-block-button" onClick={() => go("view=calendar-new")}>
            {tm("calAdd")}
          </button>
        </div>
      </>
    );
  }

  if (view.kind === "claude" && claude) {
    return (
      <>
        <PmHeader backLabel={tm("back")} onBack={backToList} title={t("overview.kinds.claude.title")} text={t("overview.kinds.claude.text")} headingRef={headingRef} />
        <div className="connections-mobile-block">
          <ClaudeConnectionsSection initialMe={claude.me} initialConnections={claude.connections} mobile autoStart={started === "claude"} />
        </div>
      </>
    );
  }

  const activeFeeds = feeds.filter((feed) => feedKinds.includes(feed.kind));
  const claudeOpen = claude ? openConnections(claude.connections) : [];
  const hasActive = devices.length > 0 || activeFeeds.length > 0 || claudeOpen.length > 0;
  const nothing = !caldavConnections && feedKinds.length === 0 && !claude;
  const claudeUnavailable = claude && !claude.me.available ? tClaude(`unavailable.${claude.me.reason ?? "tenant_disabled"}`) : null;

  return (
    <>
      {nothing ? <p className="pm-foot">{t("overview.none")}</p> : null}
      {hasActive ? (
        <PmGroup label={tm("activeTitle")}>
          {devices.map((device) => (
            <PmLinkRow
              key={device.id}
              href={`${pathname}?view=device&id=${encodeURIComponent(device.id)}`}
              icon="phone"
              title={device.name}
              sub={
                device.last_accessed_at
                  ? tm("deviceSub", { date: formatDateTime(device.last_accessed_at, locale) })
                  : tm("deviceSubWaiting")
              }
              badge={deviceBadge(tr, device)}
            />
          ))}
          {activeFeeds.map((feed) => (
            <PmLinkRow
              key={feed.kind}
              href={`${pathname}?view=calendar`}
              icon="calendar"
              title={tm(`feed.${feed.kind}`)}
              sub={feed.last_accessed_at ? tm("feedSub", { date: formatDateTime(feed.last_accessed_at, locale) }) : t("meta.neverAccessed")}
              badge={feed.status === "active" ? { variant: "success", label: tm("statusActive") } : { variant: "danger", label: t("status.invalid") }}
            />
          ))}
          {claudeOpen.map((connection) => (
            <PmLinkRow
              key={connection.id}
              href={`${pathname}?view=claude`}
              icon="spark"
              title={connection.name}
              sub={connection.expires_at ? tm("claudeSub", { date: formatDate(connection.expires_at) }) : tm("claudeSubPending")}
              badge={connection.status === "active" ? { variant: "success", label: tm("statusActive") } : { variant: "warning", label: tm("statusPending") }}
            />
          ))}
        </PmGroup>
      ) : null}

      {!nothing ? (
        <PmGroup label={tm("setupTitle")}>
          {caldavConnections ? (
            <PmButtonRow icon="plus" iconTone="accent" title={tr("title")} sub={tm("setupDeviceSub")} onClick={() => openWizard()} />
          ) : null}
          {feedKinds.length > 0 ? (
            <PmButtonRow
              icon="plus"
              iconTone="accent"
              title={tm("calendarTitle")}
              sub={tm("setupCalendarSub")}
              onClick={() => go("view=calendar-new")}
            />
          ) : null}
          {claude ? (
            claudeUnavailable ? (
              <PmInfoRow icon="spark" title={tm("setupClaude")} sub={claudeUnavailable} />
            ) : (
              <PmButtonRow
                icon="plus"
                iconTone="accent"
                title={tm("setupClaude")}
                sub={tm("setupClaudeSub")}
                onClick={() => {
                  setStarted("claude");
                  go("view=claude");
                }}
              />
            )
          ) : null}
        </PmGroup>
      ) : null}

      <PmCallout tone="neutral" icon="info" title={t("overview.calloutTitle")}>
        {t("overview.callout")}
      </PmCallout>
      {wizard}
    </>
  );
}

function deviceBadge(t: ReturnType<typeof useTranslations>, device: CalDavConnection) {
  if (device.status === "invalid") return { variant: "warning" as const, label: t("status.invalid") };
  if (device.last_accessed_at) return { variant: "success" as const, label: t("status.connected") };
  return { variant: "neutral" as const, label: t("status.waiting") };
}

/** Ein Gerät: Zustand, was es bekommt, Optionen ändern, neues Passwort und Widerrufen. */
function DeviceDetail({
  connection,
  tenantName,
  tagOptions,
  mfaActive,
  headingRef,
  onBack,
  onChange,
  onRemoved,
  onReset,
}: {
  connection: CalDavConnection;
  tenantName: string;
  tagOptions: CalendarTagOptions;
  mfaActive: boolean;
  headingRef: React.RefObject<HTMLHeadingElement | null>;
  onBack: () => void;
  onChange: (next: CalDavConnection) => void;
  onRemoved: () => void;
  onReset: (credentials: CalDavCredentials) => void;
}) {
  const t = useTranslations("connections.reminders");
  const tm = useTranslations("connections.mobile");
  const locale = useLocale();
  const { busy, save, reset, remove } = useDeviceActions({ connection, tenantName, onChange, onRemoved, onReset });
  const [optionsOpen, setOptionsOpen] = useState(false);
  const optionsId = `pm-device-options-${connection.id}`;
  const invalid = connection.status === "invalid";
  return (
    <>
      <PmHeader
        backLabel={tm("back")}
        onBack={onBack}
        kicker={t("title")}
        title={connection.name}
        headingRef={headingRef}
        actions={
          <button type="button" className="button-secondary button-ghost" aria-expanded={optionsOpen} aria-controls={optionsId} onClick={() => setOptionsOpen((value) => !value)}>
            {optionsOpen ? tm("optionsDone") : tm("optionsChange")}
          </button>
        }
      />
      <div className="pm-body">
        {invalid ? null : connection.last_accessed_at ? (
          <PmCallout tone="success" icon="ok" title={t("status.connected")} role="status">
            {tm("lastFetched", { date: formatDateTime(connection.last_accessed_at, locale), client: t(`client.${connection.last_client ?? "other"}`) })}
          </PmCallout>
        ) : (
          <PmCallout tone="info" icon="info" role="status">
            {t("meta.neverAccessed")}
          </PmCallout>
        )}
        <DeviceWarnings connection={connection} />
        <PmGroup label={t("options.contentLabel")}>
          {connection.include_events ? <PmInfoRow icon="calendar" title={t("wizard.content.events.title")} sub={deviceEventsSummary(t, connection)} /> : null}
          {connection.include_todos ? <PmInfoRow icon="check" title={t("wizard.content.todos.title")} sub={deviceTodosSummary(t, connection)} /> : null}
        </PmGroup>
        <div className="pm-card connections-mobile-options" hidden={!optionsOpen}>
          <DeviceOptions id={optionsId} connection={connection} busy={busy} save={save} tagOptions={tagOptions.todos} eventTagOptions={tagOptions.events} mfaActive={mfaActive} />
        </div>
        <PmGroup label={tm("actionsTitle")} foot={tm("removeHint")}>
          <PmButtonRow
            icon={invalid ? "refresh" : "key"}
            title={invalid ? t("actions.setupAgain") : t("actions.newPassword")}
            sub={invalid ? tm("setupAgainSub") : tm("newPasswordSub")}
            disabled={busy}
            onClick={() => void reset()}
          />
          <PmButtonRow icon="remove" danger title={t("actions.remove")} sub={tm("removeSub")} chevron={false} disabled={busy} onClick={() => void remove()} />
        </PmGroup>
      </div>
    </>
  );
}

