"use client";

import { ReactNode, useCallback, useEffect, useId, useRef, useState } from "react";
import { useLocale, useTranslations } from "next-intl";

import { ClaudeConnectionsSection } from "@/components/claude-access/claude-connections-section";
import { ConnectionsMobile } from "@/components/connections/connections-mobile";
import { RemindersSection } from "@/components/connections/reminders-section";
import { CalendarGuide } from "@/components/connections/setup-guides";
import { TagFilterField } from "@/components/connections/tag-filter-field";
import { MobileIcon } from "@/components/mobile/mobile-icons";
import { ProfileCallout, ProfileCard } from "@/components/profile/profile-blocks";
import { Badge, BadgeVariant } from "@/components/ui/badge";
import { CopyField } from "@/components/ui/copy-field";
import { Select } from "@/components/ui/select";
import { StatusBanner } from "@/components/ui/status-banner";
import { useConfirm } from "@/contexts/confirm-context";
import { useContentIsMobile } from "@/lib/hooks/use-is-mobile";
import { useToast } from "@/contexts/toast-context";
import { browserApiFetch } from "@/lib/api/client";
import {
  CONNECTIONS_ANCHORS,
  appleSubscribeUrl,
  calendarFeedUrl,
  canSubscribeCalendar,
  googleSubscribeUrl,
  outlookSubscribeUrl,
} from "@/lib/calendar-feeds";
import type { CalDavConnection, CalDavWritePolicy } from "@/lib/caldav";
import { openConnections } from "@/lib/claude-access/config";
import type { ClaudeAccessMe, ClaudeConnection } from "@/lib/claude-access/types";
import { formatDateTime } from "@/lib/utils/format";
import type { CalendarFeed, CalendarFeedKind, CalendarTagOptions } from "@/types/api";

type Options = Pick<CalendarFeed, "todo_scope" | "include_completed" | "hide_details" | "filter_tags" | "include_holidays">;

const DEFAULT_OPTIONS: Options = {
  todo_scope: "mine",
  include_completed: false,
  hide_details: true,
  filter_tags: [],
  include_holidays: false,
};

const STATUS_VARIANT: Record<CalendarFeed["status"] | "off", BadgeVariant> = { active: "success", invalid: "danger", off: "neutral" };

type Translate = ReturnType<typeof useTranslations>;

/** Eine Art von Verbindung auf der Seite. Neue Arten (z. B. hitobito) kommen als weiterer Eintrag dazu:
 * `configured` entscheidet zwischen vollem Block und kurzer «Einrichten»-Zeile, `render(started)`
 * liefert den Block (`started`: über «Einrichten» geöffnet - Assistent bzw. Einrichtung gleich zeigen). */
type ConnectionKind = {
  id: keyof typeof CONNECTIONS_ANCHORS;
  icon: "calendar" | "check" | "document";
  configured: boolean;
  /** Grund, warum die Art nicht eingerichtet werden kann (statt «Einrichten») */
  unavailable?: string | null;
  render: (started: boolean) => ReactNode;
};

/**
 * «Mein Profil › Verbindungen» (1.9.1, vorher Seite «Verknüpfungen» unter /connections): alles, was
 * ausserhalb von hocX mit dem eigenen Konto Daten abruft - je Art ein Block mit den Einträgen (Daten,
 * zuletzt abgerufen, Widerrufen/Neu), nicht eingerichtete Arten als kurze Zeile mit «Einrichten».
 * Einrichtung, Assistenten und Anleitungen sind dieselben Bausteine wie bisher.
 */
export function ConnectionsView({
  initialFeeds,
  permissions,
  tenantName,
  caldavConnections = null,
  tagOptions = { events: [], todos: [] },
  mfaActive = false,
  writePolicy = null,
  claude = null,
}: {
  initialFeeds: CalendarFeed[];
  permissions: string[];
  tenantName: string;
  /** Verbindungen «Pendenzen in Apple Erinnerungen» (null = ohne Leserecht, Art fehlt) */
  caldavConnections?: CalDavConnection[] | null;
  tagOptions?: CalendarTagOptions;
  /** Konto nutzt einen zweiten Faktor bzw. der Verein verlangt ihn (Hinweis beim Abhaken) */
  mfaActive?: boolean;
  /** Abhaken für ein neues Gerät (Assistent): erlaubt, vom Verein gesperrt, ohne Berechtigung */
  writePolicy?: CalDavWritePolicy | null;
  /** Claude-Zugriff (null = Feature nicht im Abo, Art fehlt) */
  claude?: { me: ClaudeAccessMe; connections: ClaudeConnection[] } | null;
}) {
  const t = useTranslations("connections");
  const tClaude = useTranslations("claudeAccess.user");
  const mobile = useContentIsMobile();
  const [started, setStarted] = useState<ConnectionKind["id"] | null>(null);
  const [opened, setOpened] = useState<Set<ConnectionKind["id"]>>(() => new Set());

  const feedKinds = (["events", "todos"] as CalendarFeedKind[]).filter((kind) => canSubscribeCalendar(permissions, kind));
  const kinds: ConnectionKind[] = [];
  // 1.10: Standard ist das Gerät (ein Konto mit Terminen und Pendenzen); das Kalender-Abo folgt als
  // «Weitere Möglichkeiten» (nötig für Google Kalender/Outlook)
  if (caldavConnections) {
    kinds.push({
      id: "reminders",
      icon: "check",
      configured: caldavConnections.length > 0,
      render: (isStarted) => (
        <RemindersSection
          initialConnections={caldavConnections}
          tenantName={tenantName}
          tagOptions={tagOptions.todos}
          eventTagOptions={tagOptions.events}
          mfaActive={mfaActive}
          writePolicy={writePolicy}
          autoStart={isStarted}
          onUseSubscription={feedKinds.length > 0 ? () => start("calendar") : undefined}
        />
      ),
    });
  }
  if (feedKinds.length > 0) {
    kinds.push({
      id: "calendar",
      icon: "calendar",
      configured: initialFeeds.some((feed) => feedKinds.includes(feed.kind)),
      render: (isStarted) => (
        <CalendarFeedsBlock kinds={feedKinds} initialFeeds={initialFeeds} tenantName={tenantName} tagOptions={tagOptions} started={isStarted} />
      ),
    });
  }
  if (claude) {
    kinds.push({
      id: "claude",
      icon: "document",
      configured: openConnections(claude.connections).length > 0,
      unavailable: claude.me.available ? null : tClaude(`unavailable.${claude.me.reason ?? "tenant_disabled"}`),
      render: (isStarted) => <ClaudeConnectionsSection initialMe={claude.me} initialConnections={claude.connections} autoStart={isStarted} />,
    });
  }

  const shown = kinds.filter((kind) => kind.configured || opened.has(kind.id));
  const lines = kinds.filter((kind) => !kind.configured && !opened.has(kind.id));

  function start(id: ConnectionKind["id"]) {
    setOpened((current) => new Set(current).add(id));
    setStarted(id);
  }

  // Smartphone/Tablet (Design «hocX Profil Mobile», 1.11): Liste «Aktiv»/«Einrichten», Geräte als
  // eigene Ansicht. Gleiche Daten und Bausteine, nur andere Anordnung.
  if (mobile) {
    return (
      <ConnectionsMobile
        feedKinds={feedKinds}
        initialFeeds={initialFeeds}
        tenantName={tenantName}
        caldavConnections={caldavConnections}
        tagOptions={tagOptions}
        mfaActive={mfaActive}
        writePolicy={writePolicy}
        claude={claude}
      />
    );
  }

  return (
    <div className="connections-overview profile-card-full">
      <ProfileCallout tone="info" title={t("overview.calloutTitle")}>
        {t("overview.callout")}
      </ProfileCallout>
      {kinds.length === 0 ? <p className="muted">{t("overview.none")}</p> : null}
      {shown.map((kind) => (
        <div key={kind.id} id={CONNECTIONS_ANCHORS[kind.id]} className="connections-kind">
          {kind.render(started === kind.id)}
        </div>
      ))}
      {lines.length > 0 ? (
        <ProfileCard title={shown.length > 0 ? t("overview.moreTitle") : t("overview.noneYetTitle")} description={t("overview.moreDescription")}>
          <ul className="profile-list connections-kind-lines">
            {lines.map((kind) => (
              <KindLine key={kind.id} kind={kind} t={t} onStart={() => start(kind.id)} />
            ))}
          </ul>
        </ProfileCard>
      ) : null}
    </div>
  );
}

function KindLine({ kind, t, onStart }: { kind: ConnectionKind; t: Translate; onStart: () => void }) {
  const textId = useId();
  return (
    <li id={CONNECTIONS_ANCHORS[kind.id]} className="profile-row connections-kind-line">
      <span className="connections-card-icon" aria-hidden="true">
        <MobileIcon name={kind.icon} size={18} />
      </span>
      <span className="profile-row-text" id={textId}>
        <strong>{t(`overview.kinds.${kind.id}.title`)}</strong>
        <span className="field-help">{kind.unavailable ?? t(`overview.kinds.${kind.id}.text`)}</span>
      </span>
      {kind.unavailable ? null : (
        <button type="button" className="button-secondary connections-kind-setup" aria-describedby={textId} onClick={onStart}>
          {t("overview.setup")}
        </button>
      )}
    </li>
  );
}

/** Block «Kalender-Abos»: Termine und Pendenzen als Zeilen, Anleitung zum Aufklappen. */
export function CalendarFeedsBlock({
  kinds,
  initialFeeds,
  tenantName,
  tagOptions,
  started,
  onFeedsChange,
}: {
  kinds: CalendarFeedKind[];
  initialFeeds: CalendarFeed[];
  tenantName: string;
  tagOptions: CalendarTagOptions;
  started: boolean;
  /** Stand nach jeder Änderung (Liste «Aktiv» auf dem Smartphone) */
  onFeedsChange?: (feeds: CalendarFeed[]) => void;
}) {
  const t = useTranslations("connections");
  const [feeds, setFeeds] = useState<CalendarFeed[]>(initialFeeds);
  // Erst nach dem Mount bekannt - die Abo-Links brauchen die echte Origin (sonst Hydration-Abweichung).
  const [origin, setOrigin] = useState<string | null>(null);
  const headingRef = useRef<HTMLHeadingElement>(null);

  useEffect(() => {
    setOrigin(window.location.origin);
  }, []);

  // Über «Einrichten» geöffnet: Fokus auf den Block, die Einrichtung der Zeilen ist schon offen.
  useEffect(() => {
    if (started) headingRef.current?.focus();
  }, [started]);

  function replaceFeed(kind: CalendarFeedKind, next: CalendarFeed | null) {
    setFeeds((current) => {
      const updated = [...current.filter((feed) => feed.kind !== kind), ...(next ? [next] : [])];
      onFeedsChange?.(updated);
      return updated;
    });
  }

  return (
    <section className="section-card connections-card" aria-labelledby="connections-calendar-title">
      <div className="connections-card-header">
        <span className="connections-card-icon" aria-hidden="true">
          <MobileIcon name="calendar" size={20} />
        </span>
        <div className="connections-card-heading">
          <h3 id="connections-calendar-title" className="connections-card-title" ref={headingRef} tabIndex={-1}>
            {t("overview.kinds.calendar.title")}
          </h3>
          <p className="connections-card-description">{t("overview.kinds.calendar.description")}</p>
        </div>
      </div>
      <ul className="connections-rows" aria-label={t("overview.kinds.calendar.title")}>
        {kinds.map((kind) => (
          <FeedRow
            key={kind}
            kind={kind}
            feed={feeds.find((feed) => feed.kind === kind) ?? null}
            tenantName={tenantName}
            origin={origin}
            tagOptions={tagOptions[kind]}
            setupOpen={started}
            onChange={(next) => replaceFeed(kind, next)}
          />
        ))}
      </ul>
      <details className="claude-connection-details connections-guide-details">
        <summary>{t("guides.calendar.title")}</summary>
        <CalendarGuide />
      </details>
    </section>
  );
}

/** Was ein Kalender-Abo überträgt, in einer Zeile (Umfang, Tags, Feiertage, Details). */
export function feedSummary(t: Translate, kind: CalendarFeedKind, options: Options): string {
  const parts: string[] = [];
  if (kind === "todos") {
    parts.push(options.todo_scope === "all" ? t("options.scopeAll") : t("options.scopeMine"));
    parts.push(options.include_completed ? t("summary.withCompleted") : t("summary.openOnly"));
  } else {
    parts.push(t("summary.allEvents"));
    if (options.include_holidays) parts.push(t("summary.withHolidays"));
  }
  const tags = options.filter_tags ?? [];
  parts.push(tags.length > 0 ? t("summary.tags", { tags: tags.join(", ") }) : t("summary.allTags"));
  parts.push(options.hide_details ? t("summary.titleOnly") : t("summary.withDetails"));
  return parts.join(" · ");
}

function FeedRow({
  kind,
  feed,
  tenantName,
  origin,
  tagOptions,
  setupOpen,
  onChange,
}: {
  kind: CalendarFeedKind;
  feed: CalendarFeed | null;
  tenantName: string;
  origin: string | null;
  tagOptions: string[];
  /** Einrichtung (ohne Abo) gleich aufgeklappt zeigen */
  setupOpen: boolean;
  onChange: (next: CalendarFeed | null) => void;
}) {
  const t = useTranslations("connections");
  const locale = useLocale();
  const showToast = useToast();
  const confirm = useConfirm();
  const [busy, setBusy] = useState(false);
  const [open, setOpen] = useState(!feed && setupOpen);
  // Vor dem Anlegen gewaehlte Optionen; danach gilt der gespeicherte Stand (jede Aenderung speichert sofort).
  const [draft, setDraft] = useState<Options>(DEFAULT_OPTIONS);
  const options: Options = feed ?? draft;
  const status = feed?.status ?? "off";
  const titleId = `connections-${kind}-title`;
  const panelId = `connections-${kind}-panel`;
  const previewScope = options.todo_scope;
  const previewCompleted = options.include_completed;
  const previewHolidays = options.include_holidays ?? false;
  const preview = useCallback(
    (tags: string[]) =>
      browserApiFetch<{ count: number }>(`/api/calendar-feeds/${kind}/preview`, {
        method: "POST",
        body: JSON.stringify({ todo_scope: previewScope, include_completed: previewCompleted, filter_tags: tags, include_holidays: previewHolidays }),
      }).then((result) => result.count),
    [kind, previewScope, previewCompleted, previewHolidays],
  );

  async function save(next: Options, successToast: string) {
    setBusy(true);
    try {
      const saved = await browserApiFetch<CalendarFeed>(`/api/calendar-feeds/${kind}`, {
        method: "PUT",
        body: JSON.stringify({ calendar_name: t(`${kind}.calendarName`, { tenant: tenantName }), ...next }),
      });
      onChange(saved);
      showToast(successToast, "success");
    } catch (error) {
      showToast(error instanceof Error ? error.message : t("toasts.failed"), "error");
    } finally {
      setBusy(false);
    }
  }

  function updateOption(patch: Partial<Options>) {
    // Alle Optionen mitsenden: PUT ersetzt den Stand, ein fehlendes Feld fiele auf den Standard zurück
    const next: Options = {
      todo_scope: options.todo_scope,
      include_completed: options.include_completed,
      hide_details: options.hide_details,
      filter_tags: options.filter_tags ?? [],
      include_holidays: options.include_holidays ?? false,
      ...patch,
    };
    if (feed) {
      void save(next, t("toasts.saved"));
    } else {
      setDraft(next);
    }
  }

  async function regenerate() {
    if (!(await confirm({ message: t("confirm.regenerate"), tone: "danger", confirmLabel: t("confirm.regenerateLabel") }))) return;
    setBusy(true);
    try {
      onChange(await browserApiFetch<CalendarFeed>(`/api/calendar-feeds/${kind}/regenerate`, { method: "POST" }));
      // Die neue Adresse muss in den Kalender-Apps neu abonniert werden: gleich zeigen
      setOpen(true);
      showToast(t("toasts.regenerated"), "success");
    } catch (error) {
      showToast(error instanceof Error ? error.message : t("toasts.failed"), "error");
    } finally {
      setBusy(false);
    }
  }

  async function remove() {
    if (!(await confirm({ message: t("confirm.remove"), tone: "danger", confirmLabel: t("confirm.removeLabel") }))) return;
    setBusy(true);
    try {
      await browserApiFetch(`/api/calendar-feeds/${kind}`, { method: "DELETE" });
      onChange(null);
      setDraft(DEFAULT_OPTIONS);
      setOpen(false);
      showToast(t("toasts.removed"), "success");
    } catch (error) {
      showToast(error instanceof Error ? error.message : t("toasts.failed"), "error");
    } finally {
      setBusy(false);
    }
  }

  return (
    <li className="connections-row" aria-labelledby={titleId}>
      <div className="connections-card-title-row">
        <h4 id={titleId} className="connections-row-title">
          {t(`${kind}.title`)}
        </h4>
        <Badge variant={STATUS_VARIANT[status]} dot>
          {t(`status.${status}`)}
        </Badge>
      </div>
      {feed ? (
        <>
          <p className="connections-row-scope">
            <span className="connections-row-scope-label">{t("summary.label")}</span> {feedSummary(t, kind, options)}
          </p>
          <span className="connections-card-meta">
            {feed.last_accessed_at ? t("meta.lastAccess", { date: formatDateTime(feed.last_accessed_at, locale) }) : t("meta.neverAccessed")}
          </span>
        </>
      ) : (
        <p className="connections-card-description">{t(`${kind}.description`, { tenant: tenantName })}</p>
      )}

      {feed?.status === "invalid" ? <StatusBanner tone="error" message={t("invalid")} /> : null}

      <div className="connections-card-actions">
        <button
          type="button"
          className={feed ? "button-ghost" : "button-secondary"}
          aria-expanded={open}
          aria-controls={panelId}
          aria-describedby={titleId}
          onClick={() => setOpen((value) => !value)}
        >
          {feed ? (open ? t("actions.hideSettings") : t("actions.settings")) : open ? t("actions.hideSetup") : t("overview.setup")}
        </button>
        {feed ? (
          <>
            <button type="button" className="button-ghost" disabled={busy} aria-describedby={titleId} onClick={() => void regenerate()}>
              {t("actions.regenerate")}
            </button>
            <button type="button" className="button-danger" disabled={busy} aria-describedby={titleId} onClick={() => void remove()}>
              {t("actions.remove")}
            </button>
          </>
        ) : null}
      </div>

      <div id={panelId} className="connections-row-panel" hidden={!open}>
        {feed?.status === "active" && origin ? (
          <>
            <div className="connections-subscribe">
              <a className="connections-subscribe-link" href={appleSubscribeUrl(feed.path, origin)}>
                <CalendarGlyph />
                {t("actions.apple")}
              </a>
              <a className="connections-subscribe-link" href={googleSubscribeUrl(feed.path, origin)} target="_blank" rel="noopener noreferrer">
                <ExternalGlyph />
                {t("actions.google")}
              </a>
              <a className="connections-subscribe-link" href={outlookSubscribeUrl(feed.path, origin, feed.calendar_name)} target="_blank" rel="noopener noreferrer">
                <ExternalGlyph />
                {t("actions.outlook")}
              </a>
            </div>
            <div className="field-stack connections-url">
              <span className="field-label">{t("url.label")}</span>
              <CopyField label={t("url.label")} value={calendarFeedUrl(feed.path, origin)} />
              <span className="field-help">{t("url.help")}</span>
            </div>
          </>
        ) : null}

        <fieldset className="share-metadata-fieldset connections-options" disabled={busy}>
          {kind === "todos" ? (
            <label className="field-stack">
              <span className="field-label">{t("options.scope")}</span>
              <Select value={options.todo_scope} onChange={(event) => updateOption({ todo_scope: event.target.value as Options["todo_scope"] })}>
                <option value="mine">{t("options.scopeMine")}</option>
                <option value="all">{t("options.scopeAll")}</option>
              </Select>
            </label>
          ) : null}
          {kind === "todos" ? (
            <Switch checked={options.include_completed} onChange={(value) => updateOption({ include_completed: value })} label={t("options.includeCompleted")} />
          ) : null}
          {kind === "events" ? (
            <Switch
              checked={options.include_holidays ?? false}
              onChange={(value) => updateOption({ include_holidays: value })}
              label={t("options.includeHolidays")}
              help={t("options.includeHolidaysHelp")}
            />
          ) : null}
          <TagFilterField
            label={t("options.tags")}
            options={tagOptions}
            value={options.filter_tags ?? []}
            onChange={(next) => updateOption({ filter_tags: next })}
            preview={preview}
            previewKind={kind}
            disabled={busy}
          />
          <Switch
            checked={options.hide_details}
            onChange={(value) => updateOption({ hide_details: value })}
            label={t("options.hideDetails")}
            help={t("options.hideDetailsHelp")}
          />
        </fieldset>

        {feed ? null : (
          <div className="connections-card-footer">
            <button type="button" className="button-primary connections-enable" disabled={busy} onClick={() => void save(options, t("toasts.enabled"))}>
              {t("actions.enable")}
            </button>
          </div>
        )}
      </div>
    </li>
  );
}

function Switch({ checked, onChange, label, help }: { checked: boolean; onChange: (value: boolean) => void; label: string; help?: string }) {
  return (
    <label className="share-metadata-option">
      <input type="checkbox" role="switch" checked={checked} onChange={(event) => onChange(event.target.checked)} />
      <span className="album-picker-switch-track" aria-hidden="true" />
      <span className="share-metadata-text">
        <span>{label}</span>
        {help ? <span className="field-help">{help}</span> : null}
      </span>
    </label>
  );
}

// Neutrale Symbole statt Markenlogos (Kalender bzw. "oeffnet extern") - Farbe aus currentColor.
function CalendarGlyph() {
  return (
    <svg viewBox="0 0 24 24" width={18} height={18} fill="none" stroke="currentColor" strokeWidth={1.8} strokeLinecap="round" strokeLinejoin="round" aria-hidden="true">
      <rect x="3.5" y="5" width="17" height="15.5" rx="2" />
      <path d="M3.5 10h17M8 3v4M16 3v4" />
    </svg>
  );
}

function ExternalGlyph() {
  return (
    <svg viewBox="0 0 24 24" width={18} height={18} fill="none" stroke="currentColor" strokeWidth={1.8} strokeLinecap="round" strokeLinejoin="round" aria-hidden="true">
      <path d="M14 4h6v6M20 4l-8 8" />
      <path d="M18 14v4.5a1.5 1.5 0 0 1-1.5 1.5h-11A1.5 1.5 0 0 1 4 18.5v-11A1.5 1.5 0 0 1 5.5 6H10" />
    </svg>
  );
}
