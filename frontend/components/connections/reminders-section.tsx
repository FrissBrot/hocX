"use client";

import { useCallback, useEffect, useRef, useState } from "react";
import { useLocale, useTranslations } from "next-intl";

import { MobileIcon } from "@/components/mobile/mobile-icons";
import { LockedOption, MfaWriteWarning, RemindersWizard } from "@/components/connections/reminders-wizard";
import { TagFilterField } from "@/components/connections/tag-filter-field";
import { Badge } from "@/components/ui/badge";
import { DocsLink } from "@/components/ui/help-popover";
import { Select } from "@/components/ui/select";
import { StatusBanner } from "@/components/ui/status-banner";
import { useLocalConfirm } from "@/contexts/local-confirm-context";
import { useToast } from "@/contexts/toast-context";
import {
  connectionInput,
  previewCalDav,
  previewCalDavEvents,
  resetCalDavPassword,
  revokeCalDavConnection,
  updateCalDavConnection,
  type CalDavConnection,
  type CalDavConnectionInput,
  type CalDavCredentials,
  type CalDavWritePolicy,
} from "@/lib/caldav";
import { formatDateTime } from "@/lib/utils/format";

/**
 * Block «Termine und Pendenzen auf deinem Gerät» unter «Mein Profil › Verbindungen»: Einstieg in
 * den Assistenten und je Gerät eine Zeile (Status, letzter Abruf, Daten der Sammlungen «Termine»/
 * «Pendenzen», Optionen, neues Passwort, widerrufen). Ein Gerät = ein Konto (1.10). Das Wort
 * «CalDAV» steht nur im Kleingedruckten (Plan «Bedienbarkeit»). `autoStart`: über «Einrichten»
 * geöffnet - Assistent gleich zeigen (Fokus kehrt danach auf den Einstiegsknopf zurück).
 */
export function RemindersSection({
  initialConnections,
  tenantName,
  tagOptions,
  eventTagOptions = [],
  mfaActive = false,
  writePolicy = null,
  mobile = false,
  autoStart = false,
  onUseSubscription,
}: {
  initialConnections: CalDavConnection[];
  tenantName: string;
  tagOptions: string[];
  /** Tag-Vorschläge der Termine (1.10) */
  eventTagOptions?: string[];
  mfaActive?: boolean;
  /** Abhaken für ein neues Gerät (Assistent, 1.11) */
  writePolicy?: CalDavWritePolicy | null;
  mobile?: boolean;
  autoStart?: boolean;
  /** «Weitere Möglichkeiten»: zum Abo-Link wechseln (Assistent schliesst sich) */
  onUseSubscription?: () => void;
}) {
  const t = useTranslations("connections.reminders");
  const [items, setItems] = useState<CalDavConnection[]>(initialConnections);
  const [wizardOpen, setWizardOpen] = useState(false);
  const [resume, setResume] = useState<CalDavCredentials | null>(null);

  const upsert = useCallback((next: CalDavConnection) => {
    setItems((current) => (current.some((item) => item.id === next.id) ? current.map((item) => (item.id === next.id ? next : item)) : [...current, next]));
  }, []);

  const entryRef = useRef<HTMLButtonElement>(null);

  function openWizard(credentials: CalDavCredentials | null = null) {
    setResume(credentials);
    setWizardOpen(true);
  }

  useEffect(() => {
    if (!autoStart) return;
    entryRef.current?.focus();
    setWizardOpen(true);
  }, [autoStart]);

  return (
    <section className={`${mobile ? "mobile-card" : "section-card"} connections-card`} aria-labelledby="connections-reminders-title">
      <div className="connections-card-header">
        <span className="connections-card-icon" aria-hidden="true">
          <MobileIcon name="check" size={20} />
        </span>
        <div className="connections-card-heading">
          <h3 id="connections-reminders-title" className="connections-card-title">
            {t("title")}
          </h3>
          <p className="connections-card-description">{t("description")}</p>
        </div>
      </div>

      {items.length > 0 ? (
        <ul className="reminders-list" aria-label={t("listLabel")}>
          {items.map((item) => (
            <ConnectionRow
              key={item.id}
              connection={item}
              tagOptions={tagOptions}
              eventTagOptions={eventTagOptions}
              tenantName={tenantName}
              mfaActive={mfaActive}
              onChange={upsert}
              onRemoved={() => setItems((current) => current.filter((entry) => entry.id !== item.id))}
              onReset={(credentials) => {
                upsert(credentials.connection);
                openWizard(credentials);
              }}
            />
          ))}
        </ul>
      ) : null}

      <div className="connections-card-footer">
        <span className="connections-card-meta reminders-fineprint">
          {t("fineprint")} <DocsLink page="erinnerungen">{t("docsLink")}</DocsLink>
        </span>
        <button type="button" ref={entryRef} className="button-primary connections-enable" onClick={() => openWizard()}>
          {items.length > 0 ? t("addDevice") : t("entry")}
        </button>
      </div>

      <RemindersWizard
        open={wizardOpen}
        tenantName={tenantName}
        tagOptions={tagOptions}
        eventTagOptions={eventTagOptions}
        mfaActive={mfaActive}
        writePolicy={writePolicy}
        resume={resume}
        onClose={() => setWizardOpen(false)}
        onCreated={upsert}
        onUseSubscription={
          onUseSubscription
            ? () => {
                setWizardOpen(false);
                onUseSubscription();
              }
            : undefined
        }
      />
    </section>
  );
}

/**
 * Aktionen eines verbundenen Geräts (Optionen speichern, neues Passwort, widerrufen) - gemeinsam für
 * die Zeile am Computer und die Gerätedetails auf dem Smartphone (connections-mobile.tsx).
 */
export function useDeviceActions({
  connection,
  tenantName,
  onChange,
  onRemoved,
  onReset,
}: {
  connection: CalDavConnection;
  tenantName: string;
  onChange: (next: CalDavConnection) => void;
  onRemoved: () => void;
  onReset: (credentials: CalDavCredentials) => void;
}) {
  const t = useTranslations("connections.reminders");
  const showToast = useToast();
  const confirm = useLocalConfirm();
  const [busy, setBusy] = useState(false);

  async function save(patch: Partial<CalDavConnectionInput>) {
    setBusy(true);
    try {
      const input = { ...connectionInput(connection), ...patch };
      if (input.include_events && !input.event_list_name) {
        // Bestandsgerät schaltet Termine ein: Kalendername in der UI-Sprache vorbelegen
        input.event_list_name = t("eventListName", { tenant: tenantName });
      }
      const next = await updateCalDavConnection(connection.id, input);
      onChange(next);
      showToast(t("toasts.saved"), "success");
    } catch (error) {
      showToast(error instanceof Error && error.message ? error.message : t("errors.failed"), "error");
    } finally {
      setBusy(false);
    }
  }

  async function reset() {
    if (!(await confirm({ message: t("confirm.reset"), tone: "danger", confirmLabel: t("confirm.resetLabel") }))) return;
    setBusy(true);
    try {
      onReset(await resetCalDavPassword(connection.id));
    } catch (error) {
      showToast(error instanceof Error && error.message ? error.message : t("errors.failed"), "error");
    } finally {
      setBusy(false);
    }
  }

  async function remove() {
    if (!(await confirm({ title: t("confirm.removeTitle", { name: connection.name }), message: t("confirm.remove", { name: connection.name }), tone: "danger", confirmLabel: t("confirm.removeLabel") }))) return;
    setBusy(true);
    try {
      await revokeCalDavConnection(connection.id);
      onRemoved();
      showToast(t("toasts.removed"), "success");
    } catch (error) {
      showToast(error instanceof Error && error.message ? error.message : t("errors.failed"), "error");
      setBusy(false);
    }
  }

  return { busy, save, reset, remove };
}

/** Was das Gerät bekommt, je Sammlung in einer Zeile (Tags, Feiertage, Abhaken). */
export function deviceEventsSummary(t: ReturnType<typeof useTranslations>, connection: CalDavConnection): string {
  const parts = [connection.event_filter_tags.length > 0 ? t("meta.tags", { tags: connection.event_filter_tags.join(", ") }) : t("meta.allTags")];
  if (connection.include_holidays) parts.push(t("meta.withHolidays"));
  parts.push(t("meta.readOnly"));
  return parts.join(" · ");
}

export function deviceTodosSummary(t: ReturnType<typeof useTranslations>, connection: CalDavConnection): string {
  return [
    connection.todo_scope === "mine" ? t("options.scopeMine") : t("options.scopeAll"),
    connection.filter_tags.length > 0 ? t("meta.tags", { tags: connection.filter_tags.join(", ") }) : t("meta.allTags"),
    t(`writeState.short.${connection.write_state}`),
  ].join(" · ");
}

function ConnectionRow({
  connection,
  tagOptions,
  eventTagOptions,
  tenantName,
  mfaActive,
  onChange,
  onRemoved,
  onReset,
}: {
  connection: CalDavConnection;
  tagOptions: string[];
  eventTagOptions: string[];
  tenantName: string;
  mfaActive: boolean;
  onChange: (next: CalDavConnection) => void;
  onRemoved: () => void;
  onReset: (credentials: CalDavCredentials) => void;
}) {
  const t = useTranslations("connections.reminders");
  const locale = useLocale();
  const { busy, save, reset, remove } = useDeviceActions({ connection, tenantName, onChange, onRemoved, onReset });
  const [optionsOpen, setOptionsOpen] = useState(false);
  const optionsId = `reminders-options-${connection.id}`;
  const nameId = `reminders-name-${connection.id}`;

  const invalid = connection.status === "invalid";
  return (
    <li className="reminders-row">
      <div className="reminders-row-head">
        <div className="reminders-row-title">
          <span id={nameId} className="reminders-row-name">{connection.name}</span>
          <Badge variant={invalid ? "danger" : connection.last_accessed_at ? "success" : "neutral"} dot>
            {invalid ? t("status.invalid") : connection.last_accessed_at ? t("status.connected") : t("status.waiting")}
          </Badge>
        </div>
        {connection.include_events ? (
          <span className="connections-row-scope">
            <span className="connections-row-scope-label">{t("meta.eventsLabel")}</span> {deviceEventsSummary(t, connection)}
          </span>
        ) : null}
        {connection.include_todos ? (
          <span className="connections-row-scope">
            <span className="connections-row-scope-label">{t("meta.todosLabel")}</span> {deviceTodosSummary(t, connection)}
          </span>
        ) : null}
        <span className="connections-card-meta">
          {connection.last_accessed_at
            ? t("meta.lastAccess", { date: formatDateTime(connection.last_accessed_at, locale), client: t(`client.${connection.last_client ?? "other"}`) })
            : t("meta.neverAccessed")}
        </span>
      </div>
      <DeviceWarnings connection={connection} />

      <button type="button" className="button-ghost reminders-more-toggle" aria-describedby={nameId} aria-expanded={optionsOpen} aria-controls={optionsId} onClick={() => setOptionsOpen((value) => !value)}>
        {optionsOpen ? t("wizard.lessOptions") : t("wizard.moreOptions")}
      </button>
      <DeviceOptions
        id={optionsId}
        hidden={!optionsOpen}
        connection={connection}
        busy={busy}
        save={save}
        tagOptions={tagOptions}
        eventTagOptions={eventTagOptions}
        mfaActive={mfaActive}
      />

      <div className="connections-card-actions">
        <button type="button" className="button-ghost" disabled={busy} aria-describedby={nameId} onClick={() => void reset()}>
          {invalid ? t("actions.setupAgain") : t("actions.newPassword")}
        </button>
        <button type="button" className="button-danger" disabled={busy} aria-describedby={nameId} onClick={() => void remove()}>
          {t("actions.remove")}
        </button>
      </div>
    </li>
  );
}

/** Hinweise eines Geräts: Passwort ungültig, Abhaken gesperrt bzw. nicht erlaubt. */
export function DeviceWarnings({ connection }: { connection: CalDavConnection }) {
  const t = useTranslations("connections.reminders");
  return (
    <>
      {connection.status === "invalid" ? <StatusBanner tone="error" message={t("invalid")} /> : null}
      {connection.include_todos && connection.write_state === "blocked" && connection.allow_complete ? <StatusBanner tone="warning" message={t("writeState.blocked")} /> : null}
      {connection.include_todos && connection.write_state === "no_permission" && connection.allow_complete ? <StatusBanner tone="warning" message={t("writeState.no_permission")} /> : null}
    </>
  );
}

/** Optionen eines verbundenen Geräts; jede Änderung speichert sofort. */
export function DeviceOptions({
  id,
  hidden = false,
  connection,
  busy,
  save,
  tagOptions,
  eventTagOptions,
  mfaActive,
}: {
  id: string;
  hidden?: boolean;
  connection: CalDavConnection;
  busy: boolean;
  save: (patch: Partial<CalDavConnectionInput>) => Promise<void>;
  tagOptions: string[];
  eventTagOptions: string[];
  mfaActive: boolean;
}) {
  const t = useTranslations("connections.reminders");
  const preview = useCallback(
    (selected: string[]) => previewCalDav(connection.todo_scope, selected).then((result) => result.count),
    [connection.todo_scope],
  );
  const eventPreview = useCallback(
    (selected: string[]) => previewCalDavEvents(selected, connection.include_holidays).then((result) => result.count),
    [connection.include_holidays],
  );
  const locked = connection.write_state === "blocked" || connection.write_state === "no_permission";
  return (
    <fieldset id={id} className="share-metadata-fieldset connections-options" disabled={busy} hidden={hidden}>
      <legend className="field-label">{t("options.contentLabel")}</legend>
      <RowSwitch
        checked={connection.include_events}
        // Mindestens eine Sammlung: die letzte eingeschaltete lässt sich nicht ausschalten
        disabled={connection.include_events && !connection.include_todos}
        onChange={(value) => void save({ include_events: value })}
        label={t("wizard.content.events.title")}
        help={t("options.reloadHint")}
      />
      <RowSwitch
        checked={connection.include_todos}
        disabled={connection.include_todos && !connection.include_events}
        onChange={(value) => void save({ include_todos: value })}
        label={t("wizard.content.todos.title")}
      />
      {connection.include_events ? (
        <div className="section-stack reminders-options-group">
          <span className="field-label">{t("options.eventsTitle")}</span>
          <TagFilterField
            label={t("options.eventTags")}
            options={eventTagOptions}
            value={connection.event_filter_tags}
            onChange={(next) => void save({ event_filter_tags: next })}
            preview={eventPreview}
            previewKind="events"
            disabled={busy}
          />
          <RowSwitch
            checked={connection.include_holidays}
            onChange={(value) => void save({ include_holidays: value })}
            label={t("options.includeHolidays")}
            help={t("options.includeHolidaysHelp")}
          />
        </div>
      ) : null}
      {connection.include_todos ? (
        <div className="section-stack reminders-options-group">
          <span className="field-label">{t("options.todosTitle")}</span>
          <label className="field-stack">
            <span className="field-label">{t("options.scope")}</span>
            <Select value={connection.todo_scope} onChange={(event) => void save({ todo_scope: event.target.value as "mine" | "all" })}>
              <option value="mine">{t("options.scopeMine")}</option>
              <option value="all">{t("options.scopeAll")}</option>
            </Select>
          </label>
          <TagFilterField
            label={t("options.tags")}
            options={tagOptions}
            value={connection.filter_tags}
            onChange={(next) => void save({ filter_tags: next })}
            preview={preview}
            previewKind="todos"
            disabled={busy}
          />
          {locked && !connection.allow_complete ? (
            <LockedOption label={t("options.allowCompleteLocked")} reason={t(`wizard.locked.${connection.write_state}`)} badge={t("wizard.locked.badge")} />
          ) : (
            <RowSwitch
              checked={connection.allow_complete}
              onChange={(value) => void save({ allow_complete: value })}
              label={t("options.allowComplete")}
              help={t("options.allowCompleteHelp")}
            />
          )}
          {connection.allow_complete && mfaActive ? (
            <MfaWriteWarning scope={connection.todo_scope} disabled={busy} onRestrict={() => void save({ todo_scope: "mine" })} />
          ) : null}
        </div>
      ) : null}
    </fieldset>
  );
}

function RowSwitch({
  checked,
  onChange,
  label,
  help,
  disabled = false,
}: {
  checked: boolean;
  onChange: (value: boolean) => void;
  label: string;
  help?: string;
  disabled?: boolean;
}) {
  return (
    <label className="share-metadata-option">
      <input type="checkbox" role="switch" checked={checked} disabled={disabled} onChange={(event) => onChange(event.target.checked)} />
      <span className="album-picker-switch-track" aria-hidden="true" />
      <span className="share-metadata-text">
        <span>{label}</span>
        {help ? <span className="field-help">{help}</span> : null}
      </span>
    </label>
  );
}
