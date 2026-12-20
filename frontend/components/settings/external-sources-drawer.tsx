"use client";

import { useEffect, useState } from "react";
import { useLocale, useTranslations } from "next-intl";

import { Badge } from "@/components/ui/badge";
import { DataTable } from "@/components/ui/data-table";
import { Modal } from "@/components/ui/modal";
import { StatusBanner } from "@/components/ui/status-banner";
import { Switch } from "@/components/ui/switch";
import { ApiError, browserApiFetch } from "@/lib/api/client";
import { useConnectionSourceName } from "@/lib/integrations/hitobito-source";
import { formatDate, formatDateRange, formatDateTime } from "@/lib/utils/format";
import type { SyncRun } from "@/types/api";

import {
  connectionState, HOLIDAY_PROVIDER, needsPassword, SourceIcon, useConnectionErrorText, useProviderName,
  type ExternalConnection, type ExternalProvider, type ExternalSource, type UpcomingEntry,
} from "./external-sources-shared";
import { useHolidaySelectionText } from "./holiday-sources";
import { HITOBITO_PROVIDER, type HitobitoPersonLinkPage } from "./hitobito/hitobito-shared";

// Seitenleiste einer Verbindung (Design 2026-11-30): Kennzahlen, bei Feiertagen «Nächste Einträge»,
// bei eCamp «Lager in dieser Verbindung» mit Schalter, und der «Verlauf» der letzten Abgleiche.
// Als Modal rechts angedockt (Muster der Backup-Schublade), auf dem Smartphone bildschirmfüllend.

const HISTORY_LIMIT = 5;
const UPCOMING_LIMIT = 5;
// P6 (1.18): die vier Kontaktfeld-Schalter einer hitobito-Verbindung (für den Zähler im Drawer)
const FIELD_FLAGS = ["nickname", "address", "phone", "birthdate"] as const;
/** Fehlercodes im Verlauf mit eigener Kurzbezeichnung (`run.failed.<code>`), sonst «Fehlgeschlagen». */
const RUN_ERROR_LABELS = new Set(["auth_failed", "auth_failed_paused", "network", "server_error", "throttled", "access_denied", "not_found"]);

/** Lädt eine Liste der Verbindung; 404 (Endpunkt fehlt) und 403 (Recht fehlt) blenden den Block aus. */
function useConnectionList<T>(path: string | null, refreshKey: string) {
  const [state, setState] = useState<{ items: T[] | null; hidden: boolean; failed: boolean }>({ items: null, hidden: false, failed: false });
  useEffect(() => {
    if (!path) return;
    let cancelled = false;
    browserApiFetch<T[]>(path)
      .then((items) => { if (!cancelled) setState({ items: items ?? [], hidden: false, failed: false }); })
      .catch((caught) => {
        if (cancelled) return;
        const hidden = caught instanceof ApiError && (caught.status === 404 || caught.status === 403);
        setState({ items: null, hidden, failed: !hidden });
      });
    return () => { cancelled = true; };
  }, [path, refreshKey]);
  return state;
}

const MISSING_LIMIT = 20;

/** hitobito (1.13): Personen, die im letzten Abruf fehlten (Austritt noch nicht übernommen). */
function useMissingPeople(path: string | null, refreshKey: string) {
  const [state, setState] = useState<{ page: HitobitoPersonLinkPage | null; hidden: boolean; failed: boolean }>({ page: null, hidden: false, failed: false });
  useEffect(() => {
    if (!path) return;
    let cancelled = false;
    browserApiFetch<HitobitoPersonLinkPage>(path)
      .then((page) => { if (!cancelled) setState({ page: page ?? { items: [], total: 0 }, hidden: false, failed: false }); })
      .catch((caught) => {
        if (cancelled) return;
        const hidden = caught instanceof ApiError && (caught.status === 404 || caught.status === 403);
        setState({ page: null, hidden, failed: !hidden });
      });
    return () => { cancelled = true; };
  }, [path, refreshKey]);
  return state;
}

/** Ergebnis des letzten «Jetzt abgleichen» aus dieser Seitenleiste (Zähler wie im Verlauf). */
export type SyncSummary = { created: number; updated: number; deleted: number; kept?: number };

/** Platzhalter, solange eine Liste lädt oder wenn sie nicht geladen werden konnte. */
function ListPending({ failed }: { failed: boolean }) {
  const t = useTranslations("tenantSettings.externalSources");
  return <p className="muted" role={failed ? undefined : "status"}>{failed ? t("drawer.loadFailed") : t("drawer.loading")}</p>;
}

export function ConnectionDrawer({ connection, provider, busy, anyBusy, togglingId, lastResult, onClose, onSync, onEdit, onDelete, onToggle, onConflicts, onEvents, onPeople, onFields }: {
  connection: ExternalConnection; provider: ExternalProvider | null; busy: boolean; anyBusy: boolean; togglingId: string | null;
  /** Ergebnis des letzten manuellen Abgleichs dieser Verbindung (1.13) */
  lastResult?: SyncSummary | null;
  onClose: () => void; onSync: () => void; onEdit: () => void; onDelete: () => void; onToggle: (source: ExternalSource, enabled: boolean) => void;
  /** Nur hitobito: offene Entscheidungen öffnen */
  onConflicts?: () => void;
  /** Nur hitobito: Anlässe und Lager (1.12) öffnen */
  onEvents?: () => void;
  /** hitobito (1.12): verknüpfte bzw. nicht übernommene Personen */
  onPeople?: () => void;
  /** hitobito (1.18, P6): Übernahme einstellen (Kontaktfelder, Rollen → Funktion) */
  onFields?: () => void;
}) {
  const t = useTranslations("tenantSettings.externalSources");
  const tHolidays = useTranslations("tenantSettings.externalSources.holidays");
  const locale = useLocale();
  const providerName = useProviderName();
  const errorFor = useConnectionErrorText();
  // Name der Datenbank einer hitobito-Verbindung (MiData, jubla.db, cevi.db bzw. Verbindungsname)
  const sourceName = useConnectionSourceName()(connection);
  const selectionText = useHolidaySelectionText();
  const holiday = connection.provider === HOLIDAY_PROVIDER;
  const people = connection.provider === HITOBITO_PROVIDER ? connection.people ?? null : null;
  const tPeople = useTranslations("tenantSettings.externalSources.hitobito");
  const tokenMissing = people !== null && (connection.status === "needs_reauth" || !connection.has_stored_password);
  const off = !provider?.enabled;
  const state = connectionState(connection, !off, busy);
  const reenter = needsPassword(connection) || tokenMissing;
  const problem = !off && (connection.status !== "active" || connection.last_error_code !== null);
  const refreshKey = `${connection.last_attempt_at ?? ""}|${connection.last_success_at ?? ""}`;
  const runs = useConnectionList<SyncRun>(`/api/integrations/connections/${connection.id}/runs?limit=${HISTORY_LIMIT}`, refreshKey);
  const missingCount = people?.missing ?? 0;
  const missing = useMissingPeople(
    people && missingCount > 0 ? `/api/integrations/hitobito/connections/${connection.id}/people?state=missing&limit=${MISSING_LIMIT}` : null, refreshKey,
  );
  const upcoming = useConnectionList<UpcomingEntry>(holiday ? `/api/integrations/connections/${connection.id}/upcoming?limit=${UPCOMING_LIMIT}` : null, refreshKey);
  const markerCount = connection.sources.reduce((sum, source) => sum + source.marker_count, 0);
  const lastSync = connection.last_success_at ? formatDateTime(connection.last_success_at, locale) : t("facts.never");
  const nextSync = connection.auth_mode === "file" ? t("facts.fileOnly")
    : connection.auth_mode === "once" ? t("facts.manualOnly")
      : connection.status === "active" && connection.next_sync_at ? formatDateTime(connection.next_sync_at, locale) : t("facts.paused");
  const syncMode = connection.auth_mode === "token"
    ? `${tPeople("modeToken")} · ${t("form.intervalHours", { hours: Math.round(connection.sync_interval_minutes / 60) })}`
    : connection.auth_mode === "stored"
      ? `${t("mode.stored")} · ${t("form.intervalHours", { hours: Math.round(connection.sync_interval_minutes / 60) })}`
      : t(`mode.${connection.auth_mode}`);
  const primaryLabel = busy ? t("syncing") : tokenMissing ? tPeople("enterToken") : reenter ? t("enterPassword") : connection.auth_mode === "file" ? t("uploadAgain") : t("syncNow");

  function runResult(run: SyncRun) {
    if (run.outcome === "failed") {
      const code = run.error_code && RUN_ERROR_LABELS.has(run.error_code) ? run.error_code : "default";
      return <Badge variant="danger">{t(`run.failed.${code}`)}</Badge>;
    }
    const created = run.created ?? 0;
    const updated = run.updated ?? 0;
    const deleted = run.deleted ?? 0;
    if (created + updated + deleted === 0) return <Badge variant="neutral">{t("run.noChange")}</Badge>;
    return (
      <Badge variant="success">
        <span aria-hidden="true">{t("run.changesShort", { created, updated, deleted })}</span>
        <span className="visually-hidden">{t("run.changes", { created, updated, deleted })}</span>
      </Badge>
    );
  }

  return (
    <Modal
      open
      size="wide"
      className="external-sources-drawer"
      title={connection.display_name}
      description={`${connection.provider === HITOBITO_PROVIDER ? sourceName : providerName(connection.provider)} · ${connection.instance_host}`}
      onClose={onClose}
      footer={
        <div className="modal-actions">
          <button type="button" className="button-ghost external-sources-disconnect" disabled={anyBusy} onClick={onDelete}>{t("disconnect")}</button>
          <button type="button" className="button-secondary" disabled={anyBusy} onClick={onEdit}>{t("edit.open")}</button>
          {off ? null : (
            <button type="button" className="button-primary" disabled={anyBusy} onClick={reenter ? onEdit : onSync}>
              <SourceIcon name={reenter ? "key" : connection.auth_mode === "file" ? "upload" : "sync"} className={busy ? "is-spinning" : undefined} />
              {primaryLabel}
            </button>
          )}
        </div>
      }
    >
      <div className="external-sources-drawer-body">
        {off ? <StatusBanner tone="warning" message={t("providerDisabledCard", { provider: connection.provider === HITOBITO_PROVIDER ? sourceName : providerName(connection.provider) })} /> : null}
        {problem ? <StatusBanner tone="warning" message={errorFor(connection.provider, connection.last_error_code, sourceName)} /> : null}
        {/* Fortschritt und Ergebnis von «Jetzt abgleichen» für Screenreader und Sehende (1.13) */}
        <p className={busy || lastResult ? "external-sources-sync-status muted" : "visually-hidden"} role="status" aria-live="polite">
          {busy ? t("syncing") : lastResult ? people
            ? tPeople("syncResult", { created: lastResult.created, updated: lastResult.updated, deleted: lastResult.deleted, kept: lastResult.kept ?? 0 })
            : t("run.changes", { created: lastResult.created, updated: lastResult.updated, deleted: lastResult.deleted }) : null}
        </p>

        <dl className="external-sources-facts">
          <div><dt>{t("facts.state")}</dt><dd><Badge variant={state.variant} dot>{t(`status.${state.key}`)}</Badge></dd></div>
          {people ? (
            <>
              <div><dt>{tPeople("factInstance")}</dt><dd>{tPeople(`instances.${people.instance}.name`, { host: connection.instance_host })}</dd></div>
              <div><dt>{tPeople("factLayer")}</dt><dd>{people.layer_name ?? "–"}</dd></div>
              <div><dt>{t("facts.sync")}</dt><dd>{syncMode}</dd></div>
              <div><dt>{tPeople("factPeople")}</dt><dd>{people.exited ? tPeople("factPeopleExited", { count: people.linked, exited: people.exited }) : tPeople("factPeopleValue", { count: people.linked })}</dd></div>
              <div><dt>{tPeople("factOpen")}</dt><dd>{people.conflicts + people.pending ? <Badge variant="warning">{people.conflicts + people.pending}</Badge> : 0}</dd></div>
              {people.ignored ? <div><dt>{tPeople("factIgnored")}</dt><dd>{people.ignored}</dd></div> : null}
            </>
          ) : holiday ? (
            <>
              <div><dt>{tHolidays("factEvents")}</dt><dd>{tHolidays("factEventsValue", { count: connection.event_count ?? 0 })}</dd></div>
              <div>
                <dt>{tHolidays("factModified")}</dt>
                <dd>{connection.modified_event_count ? <Badge variant="warning">{connection.modified_event_count}</Badge> : 0}</dd>
              </div>
              <div><dt>{tHolidays("factSelection")}</dt><dd>{selectionText(connection.holiday_config)}</dd></div>
              <div><dt>{tHolidays("factMode")}</dt><dd>{connection.holiday_config?.mode === "events" ? tHolidays("modeEvents") : tHolidays("modeInfo")}</dd></div>
            </>
          ) : (
            <>
              <div><dt>{t("facts.sync")}</dt><dd>{syncMode}</dd></div>
              <div><dt>{t("facts.activities")}</dt><dd>{t("facts.activitiesValue", { count: markerCount })}</dd></div>
              {connection.photo_count !== null && connection.photo_count !== undefined ? (
                <div><dt>{t("facts.photos")}</dt><dd>{t("facts.photosValue", { count: connection.photo_count })}</dd></div>
              ) : null}
              <div><dt>{t("facts.account")}</dt><dd>{connection.auth_mode === "file" ? t("mode.file") : connection.account_label ?? "–"}</dd></div>
            </>
          )}
          <div><dt>{t("facts.lastSuccess")}</dt><dd>{lastSync}</dd></div>
          <div>
            <dt>{t("facts.nextSync")}</dt>
            <dd className={connection.auth_mode === "stored" && connection.status !== "active" ? "external-sources-fact-warning" : undefined}>{nextSync}</dd>
          </div>
          <div><dt>{t("facts.createdBy")}</dt><dd className={connection.created_by_name ? undefined : "muted"}>{connection.created_by_name ?? t("facts.creatorGone")}</dd></div>
        </dl>

        {people ? (
          <section className="external-sources-block" aria-labelledby={`es-people-${connection.id}`}>
            <h3 className="external-sources-block-title" id={`es-people-${connection.id}`}>{tPeople("openTitle")}</h3>
            <p className="muted">{people.conflicts + people.pending ? tPeople("openText", { count: people.conflicts + people.pending }) : tPeople("openNone")}</p>
            {onConflicts || onPeople ? (
              <span className="hitobito-row-actions">
                {onConflicts ? (
                  <button type="button" className="button-secondary" aria-haspopup="dialog" disabled={anyBusy} onClick={onConflicts}>{tPeople("openButton")}</button>
                ) : null}
                {onPeople ? (
                  <button type="button" className="button-secondary" aria-haspopup="dialog" disabled={anyBusy} onClick={onPeople}>{tPeople("peopleButton")}</button>
                ) : null}
              </span>
            ) : null}
            <p className="field-help">{tPeople("drawerNote")}</p>
          </section>
        ) : null}

        {people && onFields ? (
          <section className="external-sources-block" aria-labelledby={`es-fields-${connection.id}`}>
            <h3 className="external-sources-block-title" id={`es-fields-${connection.id}`}>{tPeople("fieldsDialog.drawerTitle", { source: sourceName })}</h3>
            <p className="muted">{tPeople("fieldsDialog.drawerText", {
              fields: FIELD_FLAGS.filter((key) => people.person_fields?.[key]).length,
              roles: people.roles_to_function?.enabled ? tPeople("fieldsDialog.rolesOn") : tPeople("fieldsDialog.rolesOff"),
            })}</p>
            <button type="button" className="button-secondary" aria-haspopup="dialog" disabled={anyBusy} onClick={onFields}
              data-help-id="hitobito_people_fields">{tPeople("fieldsDialog.drawerButton")}</button>
          </section>
        ) : null}

        {people && missingCount > 0 && !missing.hidden ? (
          <section className="external-sources-block" aria-labelledby={`es-missing-${connection.id}`}>
            <h3 className="external-sources-block-title" id={`es-missing-${connection.id}`}>{tPeople("missing.title")}</h3>
            <p className="muted">{tPeople("missing.text", { count: missingCount, source: sourceName })}</p>
            {missing.page === null ? <ListPending failed={missing.failed} /> : (
              <DataTable
                columns={[tPeople("missing.columns.person"), tPeople("missing.columns.exit")]}
                emptyMessage={tPeople("missing.empty")}
                className="external-sources-mini-table"
              >
                {missing.page.items.map((item) => (
                  <tr key={item.id}>
                    <td>
                      <span className="external-sources-source-text">
                        <strong>{item.person?.display_name ?? tPeople("missing.unknown", { id: item.external_id })}</strong>
                        {item.last_seen_on ? <span className="muted">{tPeople("missing.lastSeenOn", { date: formatDate(item.last_seen_on) })}</span> : null}
                      </span>
                    </td>
                    <td>
                      {item.exit_status === "confirmation" ? <Badge variant="warning">{tPeople("missing.confirmation")}</Badge>
                        : item.exit_status === "next_sync" && item.exit_expected_at
                          ? tPeople("missing.exitAt", { date: formatDateTime(item.exit_expected_at, locale) })
                          : <Badge variant="neutral">{tPeople("missing.paused")}</Badge>}
                    </td>
                  </tr>
                ))}
              </DataTable>
            )}
            {missing.page && missing.page.total > missing.page.items.length ? (
              <p className="field-help">{tPeople("missing.more", { count: missing.page.total - missing.page.items.length })}</p>
            ) : null}
            <p className="field-help">{tPeople("missing.note", { source: sourceName })}</p>
          </section>
        ) : null}

        {people && onEvents ? (
          <section className="external-sources-block" aria-labelledby={`es-events-${connection.id}`}>
            <h3 className="external-sources-block-title" id={`es-events-${connection.id}`}>{tPeople("events.drawerTitle")}</h3>
            <p className="muted">{tPeople("events.drawerText", { source: sourceName })}</p>
            <button type="button" className="button-secondary" aria-haspopup="dialog" disabled={anyBusy} onClick={onEvents}>{tPeople("events.drawerButton")}</button>
          </section>
        ) : null}

        {holiday && !upcoming.hidden ? (
          <section className="external-sources-block" aria-labelledby={`es-upcoming-${connection.id}`}>
            <h3 className="external-sources-block-title" id={`es-upcoming-${connection.id}`}>{t("drawer.upcoming")}</h3>
            {upcoming.items === null ? <ListPending failed={upcoming.failed} /> : (
              <DataTable columns={[t("drawer.columns.date"), t("drawer.columns.entry")]} emptyMessage={t("drawer.upcomingEmpty")} className="external-sources-mini-table">
                {upcoming.items.map((entry) => (
                  <tr key={`${entry.starts_on}-${entry.title}`}>
                    <td className="muted external-sources-nowrap">{formatDateRange(entry.starts_on, entry.ends_on)}</td>
                    <td>
                      <span className="external-sources-entry">
                        {entry.title}
                        {entry.modified ? <Badge variant="warning">{t("drawer.modified")}</Badge> : null}
                      </span>
                    </td>
                  </tr>
                ))}
              </DataTable>
            )}
            <p className="field-help">{t("drawer.holidayNote")} {tHolidays("license")}</p>
          </section>
        ) : null}

        {!holiday && !people && connection.sources.length > 0 ? (
          <section className="external-sources-block" aria-labelledby={`es-sources-${connection.id}`}>
            <h3 className="external-sources-block-title" id={`es-sources-${connection.id}`}>{t("providers.ecamp3.sourcesHead")}</h3>
            <DataTable columns={[t("form.campSelect"), t("inSync")]} className="external-sources-mini-table">
              {connection.sources.map((source) => {
                const range = formatDateRange(source.first_starts_at ?? null, source.last_ends_at ?? null);
                const meta = source.enabled
                  ? [t("facts.activitiesValue", { count: source.marker_count }), range].filter(Boolean).join(" · ")
                  : t("sourceOff");
                return (
                  <tr key={source.id}>
                    <td>
                      <span className="external-sources-source-text">
                        {source.url ? (
                          <a href={source.url} target="_blank" rel="noopener noreferrer">
                            {source.title}
                            <SourceIcon name="external" />
                            <span className="visually-hidden"> {t("opensInNewTab")}</span>
                          </a>
                        ) : <strong>{source.title}</strong>}
                        <span className="muted">{meta}</span>
                      </span>
                    </td>
                    <td className="external-sources-cell-switch">
                      <Switch
                        checked={source.enabled}
                        disabled={togglingId !== null || anyBusy}
                        onChange={(enabled) => onToggle(source, enabled)}
                        label={<span className="visually-hidden">{t("sourceInSync", { title: source.title })}</span>}
                      />
                    </td>
                  </tr>
                );
              })}
            </DataTable>
          </section>
        ) : null}

        {!runs.hidden ? (
          <section className="external-sources-block" aria-labelledby={`es-history-${connection.id}`}>
            <h3 className="external-sources-block-title" id={`es-history-${connection.id}`}>{t("drawer.history")}</h3>
            {runs.items === null ? <ListPending failed={runs.failed} /> : (
              <DataTable columns={[{ key: "time", label: t("drawer.columns.time") }, t("drawer.columns.trigger"), t("drawer.columns.result")]} emptyMessage={t("drawer.historyEmpty")} className="external-sources-mini-table">
                {runs.items.map((run) => (
                  <tr key={run.id}>
                    <td className="muted external-sources-nowrap num">{formatDateTime(run.finished_at, locale)}</td>
                    <td>{t(`run.trigger.${run.trigger}`)}</td>
                    <td>{runResult(run)}</td>
                  </tr>
                ))}
              </DataTable>
            )}
          </section>
        ) : null}
      </div>
    </Modal>
  );
}
