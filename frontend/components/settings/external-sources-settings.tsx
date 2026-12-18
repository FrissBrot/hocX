"use client";

import dynamic from "next/dynamic";
import Link from "next/link";
import { useRouter, useSearchParams } from "next/navigation";
import { useEffect, useState } from "react";
import { useLocale, useTranslations } from "next-intl";

import { ActionIcon } from "@/components/ui/action-icons";
import { Badge } from "@/components/ui/badge";
import { DataTable } from "@/components/ui/data-table";
import { StatusBanner } from "@/components/ui/status-banner";
import { useToast } from "@/contexts/toast-context";
import { ApiError, browserApiFetch } from "@/lib/api/client";
import { useConnectionSourceName } from "@/lib/integrations/hitobito-source";
import { formatDateTime } from "@/lib/utils/format";

import { ConnectWizard } from "./external-sources-connect";
import { DeleteDialog, EditDialog, SyncDialog, UploadDialog } from "./external-sources-dialogs";
import { ConnectionDrawer, type SyncSummary } from "./external-sources-drawer";
import {
  connectionState, errorCodeOf, HOLIDAY_ERRORS, HOLIDAY_PROVIDER, kindOf, KNOWN_ERRORS, KNOWN_PROVIDERS, needsPassword, PROVIDER_KINDS, ProviderMark,
  SourceIcon, SYNC_TIMEOUT_MS, useProviderName,
  type ExternalConnection, type ExternalProvider, type ExternalSource, type ProviderKind, type SyncResult,
} from "./external-sources-shared";
import { HolidayDeleteDialog, HolidayEditDialog } from "./holiday-sources";
import { HitobitoConnectDialog } from "./hitobito/hitobito-connect-dialog";
import { HitobitoConflictsDialog, HitobitoDeleteDialog, HitobitoEditDialog } from "./hitobito/hitobito-dialogs";
import { HitobitoEventsDialog } from "./hitobito/hitobito-events-dialog";
import { HitobitoPeopleDialog } from "./hitobito/hitobito-people-dialog";
import { HITOBITO_ERRORS, HITOBITO_PROVIDER } from "./hitobito/hitobito-shared";

export type { ExternalConnection, ExternalProvider } from "./external-sources-shared";

// Nur beim Öffnen geladen (P6): hält den «Übernahme einstellen»-Dialog aus dem First-Load-Bundle der
// Route /tenant-settings/external-sources (Bundle-Budget). Kein Kleinteil, sondern ein ganzer Dialog.
const HitobitoPeopleFieldsDialog = dynamic(
  () => import("./hitobito/hitobito-people-fields-dialog").then((module) => module.HitobitoPeopleFieldsDialog),
);

// Vereinseinstellungen › «Externe Quellen» (hocX 1.7, Design 2026-11-30; backend
// routes/external_sources.py, routes/holiday_sources.py). Verbindungen stehen je nach dem, was sie
// bringen, in eigenen Tabellen: «Aktivitäten für Fotos» (eCamp) und «Termine» (Feiertage &
// Schulferien). Ein Klick auf eine Verbindung öffnet die Seitenleiste (external-sources-drawer.tsx)
// mit Kennzahlen, nächsten Einträgen bzw. Lagern und dem Verlauf. Die Seite listet nur Anbieter,
// die /api/integrations/providers meldet und die die Oberfläche kennt (PROVIDER_UI).

type Dialog =
  | { kind: "add"; provider: string | null }
  | { kind: "hitobito" }
  | { kind: "conflicts"; id: string }
  | { kind: "events"; id: string }
  | { kind: "people"; id: string }
  | { kind: "fields"; id: string }
  | { kind: "detail"; id: string }
  | { kind: "sync"; connection: ExternalConnection }
  | { kind: "upload"; connection: ExternalConnection }
  | { kind: "edit"; connection: ExternalConnection }
  | { kind: "delete"; connection: ExternalConnection }
  | null;

export function ExternalSourcesSettings({ initialConnections, providers }: { initialConnections: ExternalConnection[]; providers: ExternalProvider[] }) {
  const t = useTranslations("tenantSettings.externalSources");
  const showToast = useToast();
  const providerName = useProviderName();
  const connectionSourceName = useConnectionSourceName();
  const router = useRouter();
  const [connections, setConnections] = useState(initialConnections);
  // Nach jeder Änderung lädt router.refresh() die Serverdaten neu: mountet die Seite neu (Wechsel
  // Desktop/Mobil in ResponsiveView), startet sie mit dem aktuellen Stand statt dem vom Seitenaufruf.
  useEffect(() => { setConnections(initialConnections); }, [initialConnections]);
  // ?connect=hitobito öffnet direkt «Mitglieder aus hitobito verbinden» (Einstieg aus dem
  // Einrichtungs-Assistenten, Schritt «Mitglieder»)
  const searchParams = useSearchParams();
  // ?hitobito_events=<Verbindung> öffnet die Anlässe (Meldung «Neue Anlässe» in der Glocke)
  const [dialog, setDialog] = useState<Dialog>(() => {
    if (searchParams?.get("connect") === HITOBITO_PROVIDER) return { kind: "hitobito" };
    const eventsFor = searchParams?.get("hitobito_events");
    return eventsFor ? { kind: "events", id: eventsFor } : null;
  });
  const [busyId, setBusyId] = useState<string | null>(null);
  // Ergebnis des letzten «Jetzt abgleichen» je Verbindung für die Seitenleiste (1.13)
  const [lastResult, setLastResult] = useState<(SyncSummary & { id: string }) | null>(null);
  const [togglingId, setTogglingId] = useState<string | null>(null);
  const known = providers.filter((entry) => KNOWN_PROVIDERS.has(entry.key));
  const providerOf = (key: string) => providers.find((entry) => entry.key === key) ?? null;
  const usable = known.filter((entry) => entry.enabled);
  const disabledProviders = known.filter((entry) => !entry.enabled);

  // connection: Verbindung, zu der der Fehler gehört (Name der Datenbank für {source}); ohne sie neutral
  function errorText(error: unknown, fallback: string, holiday = false, connection?: ExternalConnection): string {
    const code = errorCodeOf(error);
    if (code && holiday && HOLIDAY_ERRORS.has(code)) return t(`holidays.errors.${code}`);
    if (code && HITOBITO_ERRORS.has(code) && !KNOWN_ERRORS.has(code)) {
      return t(`hitobito.errors.${code}`, { source: connectionSourceName(connection?.provider === HITOBITO_PROVIDER ? connection : null) });
    }
    if (code && KNOWN_ERRORS.has(code)) return t(`errors.${code}`);
    if (error instanceof ApiError && error.kind !== "validation" && error.kind !== "conflict" && error.message) return error.message;
    return fallback;
  }
  const holidayErrorText = (error: unknown, fallback: string) => errorText(error, fallback, true);

  function upsert(connection: ExternalConnection) {
    setConnections((current) => (current.some((entry) => entry.id === connection.id)
      ? current.map((entry) => (entry.id === connection.id ? connection : entry))
      : [...current, connection]));
    router.refresh();
  }

  function remove(id: string) {
    setDialog(null);
    setConnections((current) => current.filter((entry) => entry.id !== id));
    router.refresh();
    showToast(t("disconnectedToast"), "success");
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
    setLastResult({ id: result.connection.id, created: result.created, updated: result.updated, deleted: result.deleted, kept: result.kept });
    // Mitglieder: «deleted» sind Austritte (1.12.2)
    const counts = { created: result.created, updated: result.updated, deleted: result.deleted };
    showToast(result.connection.provider === HITOBITO_PROVIDER ? t("hitobito.syncedToast", counts) : t("syncedToast", counts), "success");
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
      showToast(errorText(error, t("syncError"), connection.provider === HOLIDAY_PROVIDER, connection), "error");
      await reload();
    } finally {
      setBusyId(null);
    }
  }

  /** «Jetzt abgleichen»: direkt (Feiertage, gespeichertes Passwort) oder über einen Dialog. Aus der
   * Seitenleiste bleibt die Seitenleiste beim direkten Abgleich offen. */
  function startSync(connection: ExternalConnection) {
    if (connection.provider === HITOBITO_PROVIDER) {
      if (connection.status === "needs_reauth" || !connection.has_stored_password) setDialog({ kind: "edit", connection });
      else void syncStored(connection);
    } else if (connection.provider === HOLIDAY_PROVIDER) void syncStored(connection);
    else if (connection.auth_mode === "file") setDialog({ kind: "upload", connection });
    else if (needsPassword(connection)) setDialog({ kind: "edit", connection });
    else if (connection.auth_mode === "stored") void syncStored(connection);
    else setDialog({ kind: "sync", connection });
  }

  async function toggleSource(source: ExternalSource, enabled: boolean) {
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

  const detail = dialog?.kind === "detail" ? connections.find((entry) => entry.id === dialog.id) ?? null : null;
  const groups = PROVIDER_KINDS.map((kind) => ({ kind, rows: connections.filter((entry) => kindOf(entry.provider) === kind) })).filter((group) => group.rows.length);

  return (
    <div className="section-stack external-sources-page">
      <div className="page-header external-sources-header">
        <div>
          <h1 className="page-title">{t("title")}</h1>
          <p className="muted">{t("intro")}</p>
        </div>
        <div className="table-actions">
          <button type="button" className="button-primary" disabled={usable.length === 0} onClick={() => setDialog({ kind: "add", provider: null })}>
            <ActionIcon name="add" />
            {t("add")}
          </button>
        </div>
      </div>

      {disabledProviders.map((entry) => (
        <StatusBanner key={entry.key} tone="warning" message={t("providerDisabledLong", { provider: providerName(entry.key) })} />
      ))}

      {connections.length === 0 ? (
        <section className="card external-sources-empty" aria-labelledby="external-sources-empty-title">
          <div className="external-sources-empty-head">
            <h2 className="external-sources-section-title" id="external-sources-empty-title">{t("emptyTitle")}</h2>
            <p className="muted">{t("emptyText")}</p>
          </div>
          <ul className="external-sources-provider-list">
            {known.map((entry) => (
              <li key={entry.key} className="external-sources-provider-item">
                <ProviderMark provider={entry.key} />
                <span className="external-sources-provider-text">
                  <strong>{providerName(entry.key)}</strong>
                  <span className="muted">{t(`providers.${entry.key}.brings`)}</span>
                  <span className="field-help">{t(`providers.${entry.key}.auth`)}</span>
                </span>
                {entry.enabled ? (
                  <button
                    type="button" className="button-secondary"
                    aria-label={t("catalog.connectProvider", { provider: providerName(entry.key) })}
                    onClick={() => setDialog(entry.key === HITOBITO_PROVIDER ? { kind: "hitobito" } : { kind: "add", provider: entry.key })}
                  >
                    {t("catalog.connect")}
                  </button>
                ) : <Badge variant="neutral">{t("status.disabled")}</Badge>}
              </li>
            ))}
          </ul>
        </section>
      ) : null}

      {groups.map((group) => (
        <ConnectionTable
          key={group.kind}
          kind={group.kind}
          connections={group.rows}
          providerOf={providerOf}
          busyId={busyId}
          onOpen={(connection) => setDialog({ kind: "detail", id: connection.id })}
          onSync={startSync}
          onPassword={(connection) => setDialog({ kind: "edit", connection })}
        />
      ))}

      <p className="muted external-sources-privacy">
        <SourceIcon name="lock" />
        <span>{t("privacyNote")}</span>
      </p>

      {dialog?.kind === "add" ? (
        <ConnectWizard
          providers={known}
          initialProvider={dialog.provider}
          errorText={errorText}
          holidayErrorText={holidayErrorText}
          onClose={() => setDialog(null)}
          onHitobito={() => setDialog({ kind: "hitobito" })}
          onCreated={(result, provider) => {
            upsert(result.connection);
            showToast(provider === HOLIDAY_PROVIDER ? t("holidays.createdToast", { count: result.created }) : t("connectedToast"), "success");
          }}
        />
      ) : null}
      {dialog?.kind === "hitobito" ? (
        <HitobitoConnectDialog
          onClose={() => setDialog(null)}
          onConnected={(result) => { upsert(result.connection); showToast(t("hitobito.connectedToast", { count: result.created + result.linked, source: connectionSourceName(result.connection) }), "success"); }}
        />
      ) : null}
      {dialog?.kind === "events" ? (() => {
        const target = connections.find((entry) => entry.id === dialog.id && entry.provider === HITOBITO_PROVIDER);
        return target ? <HitobitoEventsDialog connection={target} onClose={() => setDialog({ kind: "detail", id: target.id })} /> : null;
      })() : null}
      {dialog?.kind === "conflicts" ? (() => {
        const target = connections.find((entry) => entry.id === dialog.id);
        return target ? <HitobitoConflictsDialog connection={target} onClose={() => setDialog({ kind: "detail", id: target.id })} onChanged={upsert} /> : null;
      })() : null}
      {dialog?.kind === "people" ? (() => {
        const target = connections.find((entry) => entry.id === dialog.id);
        return target ? <HitobitoPeopleDialog connection={target} onClose={() => setDialog({ kind: "detail", id: target.id })} onChanged={upsert} /> : null;
      })() : null}
      {dialog?.kind === "fields" ? (() => {
        const target = connections.find((entry) => entry.id === dialog.id && entry.provider === HITOBITO_PROVIDER);
        return target ? <HitobitoPeopleFieldsDialog connection={target} onClose={() => setDialog({ kind: "detail", id: target.id })} onChanged={upsert} /> : null;
      })() : null}
      {detail ? (
        <ConnectionDrawer
          connection={detail}
          provider={providerOf(detail.provider)}
          busy={busyId === detail.id}
          anyBusy={busyId !== null}
          togglingId={togglingId}
          lastResult={lastResult?.id === detail.id ? lastResult : null}
          onClose={() => setDialog(null)}
          onSync={() => startSync(detail)}
          onEdit={() => setDialog({ kind: "edit", connection: detail })}
          onDelete={() => setDialog({ kind: "delete", connection: detail })}
          onConflicts={() => setDialog({ kind: "conflicts", id: detail.id })}
          onEvents={detail.provider === HITOBITO_PROVIDER ? () => setDialog({ kind: "events", id: detail.id }) : undefined}
          onPeople={detail.provider === HITOBITO_PROVIDER ? () => setDialog({ kind: "people", id: detail.id }) : undefined}
          onFields={detail.provider === HITOBITO_PROVIDER ? () => setDialog({ kind: "fields", id: detail.id }) : undefined}
          onToggle={(source, enabled) => void toggleSource(source, enabled)}
        />
      ) : null}
      {dialog?.kind === "sync" ? (
        <SyncDialog connection={dialog.connection} errorText={errorText} onClose={() => setDialog(null)} onDone={(result) => { setDialog(null); showResult(result); }} />
      ) : null}
      {dialog?.kind === "upload" ? (
        <UploadDialog connection={dialog.connection} errorText={errorText} onClose={() => setDialog(null)} onDone={(result) => { setDialog(null); showResult(result); }} />
      ) : null}
      {dialog?.kind === "edit" && dialog.connection.provider === HOLIDAY_PROVIDER ? (
        <HolidayEditDialog
          connection={dialog.connection}
          errorText={holidayErrorText}
          onClose={() => setDialog(null)}
          onSaved={(result) => { setDialog(null); showResult(result); }}
        />
      ) : null}
      {dialog?.kind === "edit" && dialog.connection.provider === HITOBITO_PROVIDER ? (
        <HitobitoEditDialog
          connection={dialog.connection}
          onClose={() => setDialog(null)}
          onSaved={(connection) => { setDialog(null); upsert(connection); showToast(t("savedToast"), "success"); }}
        />
      ) : null}
      {dialog?.kind === "edit" && dialog.connection.provider !== HOLIDAY_PROVIDER && dialog.connection.provider !== HITOBITO_PROVIDER && providerOf(dialog.connection.provider) ? (
        <EditDialog
          connection={dialog.connection}
          provider={providerOf(dialog.connection.provider)!}
          errorText={errorText}
          onClose={() => setDialog(null)}
          onDone={(connection) => { setDialog(null); upsert(connection); showToast(t("savedToast"), "success"); }}
        />
      ) : null}
      {dialog?.kind === "delete" && dialog.connection.provider === HOLIDAY_PROVIDER ? (
        <HolidayDeleteDialog connection={dialog.connection} errorText={holidayErrorText} onClose={() => setDialog(null)} onDone={() => remove(dialog.connection.id)} />
      ) : null}
      {dialog?.kind === "delete" && dialog.connection.provider === HITOBITO_PROVIDER ? (
        <HitobitoDeleteDialog connection={dialog.connection} onClose={() => setDialog(null)} onDone={() => remove(dialog.connection.id)} />
      ) : null}
      {dialog?.kind === "delete" && dialog.connection.provider !== HOLIDAY_PROVIDER && dialog.connection.provider !== HITOBITO_PROVIDER ? (
        <DeleteDialog connection={dialog.connection} errorText={errorText} onClose={() => setDialog(null)} onDone={() => remove(dialog.connection.id)} />
      ) : null}
    </div>
  );
}

/** Tabelle «Aktivitäten für Fotos» bzw. «Termine»: Verbindung, Zustand, letzter Abgleich, Aktionen. */
function ConnectionTable({ kind, connections, providerOf, busyId, onOpen, onSync, onPassword }: {
  kind: ProviderKind; connections: ExternalConnection[]; providerOf: (key: string) => ExternalProvider | null; busyId: string | null;
  onOpen: (connection: ExternalConnection) => void; onSync: (connection: ExternalConnection) => void; onPassword: (connection: ExternalConnection) => void;
}) {
  const t = useTranslations("tenantSettings.externalSources");
  const locale = useLocale();
  const providerName = useProviderName();
  // hitobito-Verbindung: Name der Datenbank (MiData, jubla.db, cevi.db) statt der Anbieter-Kategorie
  const connectionSourceName = useConnectionSourceName();
  const titleId = `external-sources-table-${kind}`;
  return (
    <section className="external-sources-section" aria-labelledby={titleId}>
      <div className="external-sources-section-head">
        <h2 className="external-sources-section-title" id={titleId}>
          {t(`sections.${kind}`)}
          <Badge variant="neutral">{connections.length}</Badge>
        </h2>
        {kind === "activities" ? <Link className="button-secondary button-ghost" href="/events/activities">{t("openActivities")}</Link> : null}
      </div>
      <DataTable
        className="external-sources-table"
        columns={[
          { key: "name", label: t("table.connection") },
          { key: "state", label: t("table.state") },
          { key: "last", label: t("table.lastSync") },
          { key: "actions", label: t("table.actions"), header: <span className="visually-hidden">{t("table.actions")}</span> },
        ]}
      >
        {connections.map((connection) => {
          const provider = providerOf(connection.provider);
          const off = !provider?.enabled;
          const busy = busyId === connection.id;
          const state = connectionState(connection, !off, busy);
          const content = kind === "events"
            ? t("holidays.factEventsValue", { count: connection.event_count ?? 0 })
            : kind === "members"
              ? connection.people?.exited
                ? t("hitobito.factPeopleExited", { count: connection.people.linked, exited: connection.people.exited })
                : t("hitobito.factPeopleValue", { count: connection.people?.linked ?? 0 })
              : t("facts.activitiesValue", { count: connection.sources.reduce((sum, source) => sum + source.marker_count, 0) });
          const last = connection.last_success_at ? formatDateTime(connection.last_success_at, locale) : t("facts.never");
          return (
            <tr key={connection.id}>
              <td>
                <span className="external-sources-cell-main">
                  <ProviderMark provider={connection.provider} size="sm" />
                  <span className="external-sources-cell-text">
                    <button type="button" className="table-row-link" aria-haspopup="dialog" onClick={() => onOpen(connection)}>{connection.display_name}</button>
                    <span className="muted">{connection.provider === HITOBITO_PROVIDER ? connectionSourceName(connection) : providerName(connection.provider)} · {content}</span>
                    <span className="muted external-sources-cell-mobile">{t("table.lastSyncShort", { time: last })}</span>
                  </span>
                </span>
              </td>
              <td><Badge variant={state.variant} dot>{t(`status.${state.key}`)}</Badge></td>
              <td className="muted external-sources-col-last">{last}</td>
              <td>
                <span className="external-sources-row-actions">
                  {off ? null : needsPassword(connection) ? (
                    <button type="button" className="button-secondary" disabled={busyId !== null} onClick={() => onPassword(connection)}>{t("enterPassword")}</button>
                  ) : (
                    <button
                      type="button" className="button-icon-soft" disabled={busyId !== null} onClick={() => onSync(connection)}
                      aria-label={busy ? t("syncing") : connection.auth_mode === "file" ? t("uploadAgainFor", { name: connection.display_name }) : t("syncNowFor", { name: connection.display_name })}
                    >
                      <SourceIcon name={connection.auth_mode === "file" ? "upload" : "sync"} className={busy ? "is-spinning" : undefined} />
                    </button>
                  )}
                  <button type="button" className="button-icon-soft" aria-haspopup="dialog" aria-label={t("table.details", { name: connection.display_name })} onClick={() => onOpen(connection)}>
                    <SourceIcon name="chevron" />
                  </button>
                </span>
              </td>
            </tr>
          );
        })}
      </DataTable>
    </section>
  );
}
