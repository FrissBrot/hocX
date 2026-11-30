"use client";

import Link from "next/link";
import { useState } from "react";
import { useLocale, useTranslations } from "next-intl";

import { Badge, type BadgeVariant } from "@/components/ui/badge";
import { FilterTabs } from "@/components/ui/filter-tabs";
import { StatusBanner } from "@/components/ui/status-banner";
import { Switch } from "@/components/ui/switch";
import { ActionIcon } from "@/components/ui/action-icons";
import { useToast } from "@/contexts/toast-context";
import { ApiError, browserApiFetch } from "@/lib/api/client";
import { formatDateRange, formatDateTime } from "@/lib/utils/format";

import { ConnectWizard } from "./external-sources-connect";
import { DeleteDialog, EditDialog, SyncDialog, UploadDialog } from "./external-sources-dialogs";
import { SyncHistoryDialog } from "./external-sources-history";
import {
  errorCodeOf, HOLIDAY_ERRORS, HOLIDAY_PROVIDER, KNOWN_ERRORS, KNOWN_PROVIDERS, ProviderMark, SourceIcon, SYNC_TIMEOUT_MS, useProviderName,
  type ExternalConnection, type ExternalProvider, type ExternalSource, type SyncResult,
} from "./external-sources-shared";

import { HolidayDeleteDialog, HolidayDialog } from "./holiday-sources";

export type { ExternalConnection, ExternalProvider } from "./external-sources-shared";

// Vereinseinstellungen › «Externe Quellen» (hocX 1.7, Design 2026-11-29; backend
// routes/external_sources.py). Eine Verbindung holt das Programm eines eCamp-Lagers als
// Aktivitäten (Zeitmarker) für die Fotos. Seit 1.9 kommt OpenHolidays dazu (Feiertage und
// Schulferien als Termine, holiday-sources.tsx). Die Seite listet nur, was
// /api/integrations/providers meldet, und filtert erst ab zwei Anbietern.

const STATUS_VARIANT: Record<string, BadgeVariant> = {
  active: "success", needs_reauth: "warning", paused: "warning", error: "danger", disabled: "neutral",
};

type Dialog =
  | { kind: "add"; provider: ExternalProvider }
  | { kind: "sync"; connection: ExternalConnection }
  | { kind: "upload"; connection: ExternalConnection }
  | { kind: "edit"; connection: ExternalConnection }
  | { kind: "delete"; connection: ExternalConnection }
  | { kind: "history"; connection: ExternalConnection }
  | { kind: "holiday"; connection: ExternalConnection | null }
  | null;

/** Gespeichertes Passwort fehlt oder wurde nach einer Ablehnung gelöscht: erst neu eingeben. */
function needsPassword(connection: ExternalConnection): boolean {
  return connection.auth_mode === "stored" && (!connection.has_stored_password || connection.status !== "active");
}

export function ExternalSourcesSettings({ initialConnections, providers }: { initialConnections: ExternalConnection[]; providers: ExternalProvider[] }) {
  const t = useTranslations("tenantSettings.externalSources");
  const locale = useLocale();
  const showToast = useToast();
  const providerName = useProviderName();
  const [connections, setConnections] = useState(initialConnections);
  const [dialog, setDialog] = useState<Dialog>(null);
  const [busyId, setBusyId] = useState<string | null>(null);
  const [togglingId, setTogglingId] = useState<string | null>(null);
  const [filter, setFilter] = useState("all");
  const known = providers.filter((entry) => KNOWN_PROVIDERS.has(entry.key));
  const providerOf = (key: string) => providers.find((entry) => entry.key === key) ?? null;
  const usable = known.filter((entry) => entry.enabled);
  const disabledProviders = known.filter((entry) => !entry.enabled);

  function errorText(error: unknown, fallback: string, holiday = false): string {
    const code = errorCodeOf(error);
    if (code && holiday && HOLIDAY_ERRORS.has(code)) return t(`holidays.errors.${code}`);
    if (code && KNOWN_ERRORS.has(code)) return t(`errors.${code}`);
    if (error instanceof ApiError && error.kind !== "validation" && error.kind !== "conflict" && error.message) return error.message;
    return fallback;
  }

  function upsert(connection: ExternalConnection) {
    setConnections((current) => (current.some((entry) => entry.id === connection.id)
      ? current.map((entry) => (entry.id === connection.id ? connection : entry))
      : [connection, ...current]));
  }

  async function reload() {
    try {
      setConnections((await browserApiFetch<ExternalConnection[]>("/api/integrations/connections")) ?? []);
    } catch {
      // Die Liste bleibt, wie sie ist; die auslösende Aktion hat ihren Fehler schon gemeldet.
    }
  }

  function showResult(result: SyncResult) {
    upsert(result.connection);
    showToast(t("syncedToast", { created: result.created, updated: result.updated, deleted: result.deleted }), "success");
    if (result.kept) showToast(t("holidays.keptToast", { count: result.kept }), "info");
  }

  async function syncStored(connection: ExternalConnection) {
    if (busyId) return;
    setBusyId(connection.id);
    try {
      showResult(await browserApiFetch<SyncResult>(`/api/integrations/connections/${connection.id}/sync`, {
        method: "POST", body: JSON.stringify({}), timeoutMs: SYNC_TIMEOUT_MS,
      }));
    } catch (error) {
      showToast(errorText(error, t("syncError"), connection.provider === HOLIDAY_PROVIDER), "error");
      await reload();
    } finally {
      setBusyId(null);
    }
  }

  function startSync(connection: ExternalConnection) {
    if (connection.provider === HOLIDAY_PROVIDER) void syncStored(connection);
    else if (connection.auth_mode === "file") setDialog({ kind: "upload", connection });
    else if (needsPassword(connection)) setDialog({ kind: "edit", connection });
    else if (connection.auth_mode === "stored") void syncStored(connection);
    else setDialog({ kind: "sync", connection });
  }

  async function toggleSource(connection: ExternalConnection, source: ExternalSource, enabled: boolean) {
    if (togglingId) return;
    setTogglingId(source.id);
    try {
      upsert(await browserApiFetch<ExternalConnection>(`/api/integrations/sources/${source.id}`, { method: "PATCH", body: JSON.stringify({ enabled }) }));
    } catch (error) {
      showToast(errorText(error, t("saveError")), "error");
    } finally {
      setTogglingId(null);
    }
  }

  const providersInUse = [...new Set(connections.map((connection) => connection.provider))];
  const activeFilter = providersInUse.includes(filter) ? filter : "all";
  const shown = connections.filter((connection) => activeFilter === "all" || connection.provider === activeFilter);
  const primaryProvider = usable[0] ?? null;

  function openAdd(provider: ExternalProvider) {
    setDialog(provider.key === HOLIDAY_PROVIDER ? { kind: "holiday", connection: null } : { kind: "add", provider });
  }

  return (
    <div className="section-stack external-sources-page">
      <div className="page-header external-sources-header">
        <div>
          <div className="eyebrow">{t("eyebrow")}</div>
          <h1 className="page-title">{t("title")}</h1>
          <p className="muted">{t("intro")}</p>
        </div>
        <div className="table-actions">
          <Link className="button-secondary" href="/photos/activities">{t("openActivities")}</Link>
          <button type="button" className="button-primary" disabled={!primaryProvider} onClick={() => primaryProvider && openAdd(primaryProvider)}>
            <ActionIcon name="add" />
            {t("add")}
          </button>
        </div>
      </div>

      {disabledProviders.map((entry) => (
        <StatusBanner key={entry.key} tone="warning" message={t("providerDisabledLong", { provider: providerName(entry.key) })} />
      ))}

      <ol className="external-sources-how" aria-label={t("how.label")}>
        {(["connect", "fetch", "find"] as const).map((step, index) => (
          <li key={step} className="external-sources-how-step">
            <span className="external-sources-how-number" aria-hidden="true">{index + 1}</span>
            <span className="external-sources-how-text">
              <strong>{t(`how.${step}.title`)}</strong>
              <span>{t(`how.${step}.text`)}</span>
            </span>
          </li>
        ))}
      </ol>

      <div className="external-sources-section-head">
        <h2 className="external-sources-section-title">
          {t("connectedTitle")}
          <Badge variant="neutral">{connections.length}</Badge>
        </h2>
        {providersInUse.length > 1 ? (
          <FilterTabs
            variant="chips"
            value={activeFilter}
            onChange={setFilter}
            options={[
              { value: "all", label: t("filterAll"), count: connections.length },
              ...providersInUse.map((key) => ({ value: key, label: providerName(key), count: connections.filter((entry) => entry.provider === key).length })),
            ]}
          />
        ) : null}
      </div>

      {connections.length === 0 ? (
        <section className="external-sources-empty">
          <span className="external-sources-empty-icon" aria-hidden="true"><SourceIcon name="link" /></span>
          <h3 className="external-sources-empty-title">{t("emptyTitle")}</h3>
          <p className="muted">{t("emptyText")}</p>
        </section>
      ) : null}

      {shown.map((connection) => (
        <ConnectionCard
          key={connection.id}
          connection={connection}
          provider={providerOf(connection.provider)}
          locale={locale}
          busy={busyId === connection.id}
          anyBusy={busyId !== null}
          togglingId={togglingId}
          onSync={() => startSync(connection)}
          onEdit={() => setDialog(connection.provider === HOLIDAY_PROVIDER ? { kind: "holiday", connection } : { kind: "edit", connection })}
          onDelete={() => setDialog({ kind: "delete", connection })}
          onHistory={() => setDialog({ kind: "history", connection })}
          onToggle={(source, enabled) => void toggleSource(connection, source, enabled)}
        />
      ))}

      {known.length > 0 ? (
        <section className="external-sources-catalog" aria-labelledby="external-sources-catalog-title">
          <div className="external-sources-catalog-head">
            <h2 className="external-sources-section-title" id="external-sources-catalog-title">{t("catalog.title")}</h2>
            <p className="muted">{t("catalog.intro")}</p>
          </div>
          <div className="external-sources-catalog-grid">
            {known.map((entry) => {
              const count = connections.filter((connection) => connection.provider === entry.key).length;
              return (
                <article key={entry.key} className="external-sources-provider" aria-labelledby={`external-sources-provider-${entry.key}`}>
                  <div className="external-sources-provider-head">
                    <ProviderMark provider={entry.key} />
                    <span className="external-sources-provider-name">
                      <strong id={`external-sources-provider-${entry.key}`}>{providerName(entry.key)}</strong>
                      <span className="muted">{entry.host}</span>
                    </span>
                    <Badge variant={entry.enabled ? "success" : "warning"}>{t(entry.enabled ? "catalog.available" : "catalog.disabled")}</Badge>
                  </div>
                  <p className="external-sources-provider-text">{t(`providers.${entry.key}.brings`)}</p>
                  <ul className="external-sources-provider-auth" aria-label={t("catalog.authLabel")}>
                    {entry.key === HOLIDAY_PROVIDER ? (
                      <>
                        <li><SourceIcon name="globe" />{t("holidays.authPublic")}</li>
                        <li><SourceIcon name="calendar" />{t("holidays.authEvents")}</li>
                      </>
                    ) : (
                      <>
                        <li><SourceIcon name="key" />{t("catalog.authLogin")}</li>
                        <li><SourceIcon name="upload" />{t("catalog.authFile")}</li>
                      </>
                    )}
                  </ul>
                  {entry.key === HOLIDAY_PROVIDER ? <p className="field-help">{t("holidays.license")}</p> : null}
                  <div className="external-sources-provider-foot">
                    <span className="muted">{count > 0 ? t("catalog.connections", { count }) : t("catalog.notConnected")}</span>
                    <button
                      type="button" className="button-secondary" disabled={!entry.enabled}
                      aria-label={t("catalog.connectProvider", { provider: providerName(entry.key) })}
                      onClick={() => openAdd(entry)}
                    >
                      {t("catalog.connect")}
                    </button>
                  </div>
                </article>
              );
            })}
          </div>
        </section>
      ) : null}

      <p className="muted external-sources-privacy">
        <SourceIcon name="lock" />
        <span>{t("privacyNote")}</span>
      </p>

      {dialog?.kind === "add" ? (
        <ConnectWizard
          provider={dialog.provider}
          errorText={errorText}
          onClose={() => setDialog(null)}
          onCreated={(result) => { upsert(result.connection); showToast(t("connectedToast"), "success"); }}
        />
      ) : null}
      {dialog?.kind === "history" ? <SyncHistoryDialog connection={dialog.connection} onClose={() => setDialog(null)} /> : null}
      {dialog?.kind === "sync" ? (
        <SyncDialog connection={dialog.connection} errorText={errorText} onClose={() => setDialog(null)} onDone={(result) => { setDialog(null); showResult(result); }} />
      ) : null}
      {dialog?.kind === "upload" ? (
        <UploadDialog connection={dialog.connection} errorText={errorText} onClose={() => setDialog(null)} onDone={(result) => { setDialog(null); showResult(result); }} />
      ) : null}
      {dialog?.kind === "edit" && providerOf(dialog.connection.provider) ? (
        <EditDialog
          connection={dialog.connection}
          provider={providerOf(dialog.connection.provider)!}
          errorText={errorText}
          onClose={() => setDialog(null)}
          onDone={(connection) => { setDialog(null); upsert(connection); showToast(t("savedToast"), "success"); }}
        />
      ) : null}
      {dialog?.kind === "holiday" ? (
        <HolidayDialog
          connection={dialog.connection}
          errorText={(error, fallback) => errorText(error, fallback, true)}
          onClose={() => setDialog(null)}
          onSaved={(result, created) => {
            setDialog(null);
            if (created) {
              upsert(result.connection);
              showToast(t("holidays.createdToast", { count: result.created }), "success");
            } else {
              showResult(result);
            }
          }}
        />
      ) : null}
      {dialog?.kind === "delete" && dialog.connection.provider === HOLIDAY_PROVIDER ? (
        <HolidayDeleteDialog
          connection={dialog.connection}
          errorText={(error, fallback) => errorText(error, fallback, true)}
          onClose={() => setDialog(null)}
          onDone={() => {
            const removed = dialog.connection.id;
            setDialog(null);
            setConnections((current) => current.filter((entry) => entry.id !== removed));
            showToast(t("disconnectedToast"), "success");
          }}
        />
      ) : null}
      {dialog?.kind === "delete" && dialog.connection.provider !== HOLIDAY_PROVIDER ? (
        <DeleteDialog
          connection={dialog.connection}
          errorText={errorText}
          onClose={() => setDialog(null)}
          onDone={() => {
            const removed = dialog.connection.id;
            setDialog(null);
            setConnections((current) => current.filter((entry) => entry.id !== removed));
            showToast(t("disconnectedToast"), "success");
          }}
        />
      ) : null}
    </div>
  );
}

function ConnectionCard({ connection, provider, locale, busy, anyBusy, togglingId, onSync, onEdit, onDelete, onHistory, onToggle }: {
  connection: ExternalConnection; provider: ExternalProvider | null; locale: string; busy: boolean; anyBusy: boolean; togglingId: string | null;
  onSync: () => void; onEdit: () => void; onDelete: () => void; onHistory: () => void; onToggle: (source: ExternalSource, enabled: boolean) => void;
}) {
  const t = useTranslations("tenantSettings.externalSources");
  const providerName = useProviderName();
  const off = !provider?.enabled;
  const holiday = connection.provider === HOLIDAY_PROVIDER;
  const markerCount = connection.sources.reduce((sum, source) => sum + source.marker_count, 0);
  const errorCode = connection.last_error_code;
  const problem = !off && (connection.status !== "active" || errorCode !== null);
  const reenter = needsPassword(connection);
  const tone = off ? "is-off" : problem ? "is-warning" : connection.auth_mode === "stored" || holiday ? "is-auto" : "is-manual";
  const statusKey = STATUS_VARIANT[connection.status] ? connection.status : "unknown";
  const nextSync = connection.auth_mode === "file"
    ? t("facts.fileOnly")
    : connection.auth_mode === "once"
      ? t("facts.manualOnly")
      : connection.status === "active" && connection.next_sync_at ? formatDateTime(connection.next_sync_at, locale) : t("facts.paused");
  const primaryLabel = busy ? t("syncing") : connection.auth_mode === "file" ? t("uploadAgain") : reenter ? t("enterPassword") : t("syncNow");
  const primaryIcon = connection.auth_mode === "file" ? "upload" : reenter ? "key" : "sync";
  const sourceHead = KNOWN_PROVIDERS.has(connection.provider) ? t(`providers.${connection.provider}.sourcesHead`) : t("sourcesHead");

  return (
    <section className={`card external-sources-card ${tone}`} aria-labelledby={`external-sources-card-${connection.id}`}>
      <div className="external-sources-head">
        <ProviderMark provider={connection.provider} />
        <div className="external-sources-head-text">
          <h3 className="external-sources-title" id={`external-sources-card-${connection.id}`}>{connection.display_name}</h3>
          <p className="muted">
            {t("providerLine", { provider: providerName(connection.provider), host: connection.instance_host })}
            {connection.account_label ? ` · ${connection.account_label}` : ""}
          </p>
        </div>
        <div className="external-sources-badges">
          {busy ? <Badge variant="info" dot>{t("status.syncing")}</Badge>
            : off ? <Badge variant="neutral" dot>{t("status.disabled")}</Badge>
              : <Badge variant={STATUS_VARIANT[connection.status] ?? "neutral"} dot>{t(`status.${statusKey}`)}</Badge>}
          <Badge variant={connection.auth_mode === "stored" || holiday ? "info" : "neutral"}>
            <SourceIcon name={connection.auth_mode === "file" ? "upload" : "sync"} />
            {t(`mode.${connection.auth_mode}`)}
          </Badge>
        </div>
      </div>

      {off ? <StatusBanner tone="neutral" message={t("providerDisabledCard", { provider: providerName(connection.provider) })} /> : null}
      {problem ? (
        <div className="external-sources-problem">
          <StatusBanner
            tone="warning"
            message={errorCode && holiday && HOLIDAY_ERRORS.has(errorCode) ? t(`holidays.errors.${errorCode}`)
              : errorCode && KNOWN_ERRORS.has(errorCode) ? t(`errors.${errorCode}`) : t("errors.unknown")}
          />
          {reenter ? <button type="button" className="button-secondary" onClick={onEdit} disabled={anyBusy}>{t("enterPassword")}</button> : null}
        </div>
      ) : null}

      {holiday ? <HolidayFacts connection={connection} /> : null}

      <dl className="external-sources-facts">
        {holiday ? null : (
          <div>
            <dt>{t("facts.activities")}</dt>
            <dd>{t("facts.activitiesValue", { count: markerCount })}</dd>
          </div>
        )}
        {!holiday && connection.photo_count !== null && connection.photo_count !== undefined ? (
          <div>
            <dt>{t("facts.photos")}</dt>
            <dd>{t("facts.photosValue", { count: connection.photo_count })}</dd>
          </div>
        ) : null}
        <div>
          <dt>{t("facts.lastSuccess")}</dt>
          <dd>{connection.last_success_at ? formatDateTime(connection.last_success_at, locale) : t("facts.never")}</dd>
        </div>
        <div>
          <dt>{t("facts.nextSync")}</dt>
          <dd className={connection.auth_mode === "stored" && connection.status !== "active" ? "external-sources-fact-warning" : undefined}>{nextSync}</dd>
        </div>
        <div>
          <dt>{t("facts.createdBy")}</dt>
          <dd className={connection.created_by_name ? undefined : "muted"}>{connection.created_by_name ?? t("facts.creatorGone")}</dd>
        </div>
      </dl>

      {connection.sources.length > 0 && !holiday ? (
        <div className="external-sources-sources">
          <div className="external-sources-sources-head" aria-hidden="true">
            <span>{sourceHead}</span>
            <span>{t("inSync")}</span>
          </div>
          <ul aria-label={sourceHead}>
            {connection.sources.map((source) => {
              const range = formatDateRange(source.first_starts_at ?? null, source.last_ends_at ?? null);
              const meta = source.enabled
                ? [t("facts.activitiesValue", { count: source.marker_count }), range, source.last_success_at ? t("lastAt", { time: formatDateTime(source.last_success_at, locale) }) : null]
                  .filter(Boolean).join(" · ")
                : t("sourceOff");
              return (
                <li key={source.id} className="external-sources-source">
                  <span className="external-sources-source-icon" aria-hidden="true"><SourceIcon name="camp" /></span>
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
                  <Switch
                    className="external-sources-source-switch"
                    checked={source.enabled}
                    disabled={togglingId !== null || anyBusy}
                    onChange={(enabled) => onToggle(source, enabled)}
                    label={<span className="visually-hidden">{t("sourceInSync", { title: source.title })}</span>}
                  />
                </li>
              );
            })}
          </ul>
        </div>
      ) : null}

      <div className="external-sources-actions">
        <button type="button" className="button-secondary" disabled={anyBusy || off} onClick={onSync}>
          <SourceIcon name={primaryIcon} className={busy ? "is-spinning" : undefined} />
          {primaryLabel}
        </button>
        <button type="button" className="button-ghost" disabled={anyBusy} onClick={onEdit}>{t("settings")}</button>
        <button
          type="button" className="button-ghost" onClick={onHistory}
          aria-label={t("history.openFor", { name: connection.display_name })}
        >
          {t("history.open")}
        </button>
        <button type="button" className="button-ghost external-sources-disconnect" disabled={anyBusy} onClick={onDelete}>{t("disconnect")}</button>
      </div>
    </section>
  );
}

/** Kennzahlen einer Feiertags-Verbindung: Termine, davon von Hand geändert, Regionen, Modus. */
function HolidayFacts({ connection }: { connection: ExternalConnection }) {
  const t = useTranslations("tenantSettings.externalSources.holidays");
  const config = connection.holiday_config;
  const regions = config?.regions.length ? config.regions.map((code) => code.split("-").slice(1).join("-")).join(", ") : t("regionsCountry");
  const kinds = config ? (["public", "school", "optional", "bank"] as const).filter((kind) => config[kind]).map((kind) => t(`kind.${kind}`)).join(", ") : "";
  return (
    <dl className="external-sources-facts">
      <div>
        <dt>{t("factEvents")}</dt>
        <dd>{t("factEventsValue", { count: connection.event_count ?? 0 })}</dd>
      </div>
      {connection.modified_event_count ? (
        <div>
          <dt>{t("factModified")}</dt>
          <dd>{t("factEventsValue", { count: connection.modified_event_count })}</dd>
        </div>
      ) : null}
      <div>
        <dt>{t("factRegions")}</dt>
        <dd>{config ? `${config.country} · ${regions}` : "–"}</dd>
      </div>
      <div>
        <dt>{t("factKinds")}</dt>
        <dd>{kinds || "–"}</dd>
      </div>
      <div>
        <dt>{t("mode")}</dt>
        <dd>{config?.mode === "events" ? t("modeEvents") : t("modeInfo")}</dd>
      </div>
    </dl>
  );
}
