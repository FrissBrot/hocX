"use client";

import Link from "next/link";
import { FormEvent, useRef, useState } from "react";
import { useLocale, useTranslations } from "next-intl";

import { Badge, type BadgeVariant } from "@/components/ui/badge";
import { Modal } from "@/components/ui/modal";
import { Select } from "@/components/ui/select";
import { StatusBanner } from "@/components/ui/status-banner";
import { useToast } from "@/contexts/toast-context";
import { ApiError, browserApiFetch } from "@/lib/api/client";
import { formatDateTime } from "@/lib/utils/format";

// Vereinseinstellungen › «Externe Quellen» (hocX 1.7, backend routes/external_sources.py).
// Eine Verbindung holt das Programm eines eCamp-Lagers als Aktivitäten (Zeitmarker) für die Fotos.
// Das eCamp-Passwort verlässt dieses Formular nur im Body der Anfrage, wird hier nach dem Absenden
// geleert und vom Server nur bei «Passwort in hocX merken» (mit Zustimmung) verschlüsselt gespeichert.

export type ExternalProvider = {
  key: string;
  enabled: boolean;
  host: string;
  stored_available: boolean;
  default_interval_minutes: number;
  min_interval_minutes: number;
  max_interval_minutes: number;
};

type AuthMode = "once" | "stored" | "file";

export type ExternalSource = {
  id: string;
  external_id: string;
  title: string;
  url: string | null;
  enabled: boolean;
  marker_count: number;
  last_success_at: string | null;
  last_error_code: string | null;
};

export type ExternalConnection = {
  id: string;
  provider: string;
  display_name: string;
  status: string;
  auth_mode: AuthMode;
  instance_host: string;
  account_label: string | null;
  has_stored_password: boolean;
  consent_at: string | null;
  sync_interval_minutes: number;
  next_sync_at: string | null;
  last_attempt_at: string | null;
  last_success_at: string | null;
  last_error_code: string | null;
  paused_at: string | null;
  created_at: string;
  created_by_name: string | null;
  is_own: boolean;
  sources: ExternalSource[];
};

type SyncResult = { connection: ExternalConnection; created: number; updated: number; deleted: number; unchanged: number };
type CampOption = { external_id: string; title: string; url: string | null };

// Anmeldung und Abgleich bei eCamp können länger dauern als der Standard von 15 s.
const SYNC_TIMEOUT_MS = 90_000;
const INTERVALS = [60, 180, 360, 720, 1440];
const MAX_UPLOAD_FILES = 3;

// Fehlercodes des Backends (detail.code), für die es einen eigenen Text gibt (errors.<code>).
const KNOWN_ERRORS = new Set([
  "access_denied", "auth_failed", "auth_failed_paused", "bad_request", "bad_response", "consent_required", "creator_no_permission",
  "creator_removed", "credentials_incomplete", "credentials_required", "file_count", "file_missing_activities", "file_not_json",
  "file_other_camp", "file_too_large", "file_unknown", "file_unknown_camp", "instance_changed", "invalid_auth_mode", "invalid_camp_url",
  "login_rejected", "name_required", "network", "not_found", "paused_reenter_password", "provider_disabled", "rejected_after_login",
  "secret_storage_unavailable", "server_error", "sync_running", "too_many_markers", "upload_required",
]);

const STATUS_VARIANT: Record<string, BadgeVariant> = {
  active: "success", needs_reauth: "warning", paused: "warning", error: "danger", disabled: "neutral",
};

function errorCodeOf(error: unknown): string | null {
  if (!(error instanceof ApiError)) return null;
  const detail = error.detail as { code?: unknown } | undefined;
  return detail && typeof detail.code === "string" ? detail.code : null;
}

type Dialog =
  | { kind: "add" }
  | { kind: "sync"; connection: ExternalConnection }
  | { kind: "upload"; connection: ExternalConnection }
  | { kind: "edit"; connection: ExternalConnection }
  | { kind: "delete"; connection: ExternalConnection }
  | null;

export function ExternalSourcesSettings({ initialConnections, providers }: { initialConnections: ExternalConnection[]; providers: ExternalProvider[] }) {
  const t = useTranslations("tenantSettings.externalSources");
  const locale = useLocale();
  const showToast = useToast();
  const [connections, setConnections] = useState(initialConnections);
  const [dialog, setDialog] = useState<Dialog>(null);
  const [busyId, setBusyId] = useState<string | null>(null);
  const provider = providers.find((entry) => entry.key === "ecamp3") ?? null;

  function errorText(error: unknown, fallback: string): string {
    const code = errorCodeOf(error);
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
  }

  async function syncStored(connection: ExternalConnection) {
    if (busyId) return;
    setBusyId(connection.id);
    try {
      showResult(await browserApiFetch<SyncResult>(`/api/integrations/connections/${connection.id}/sync`, {
        method: "POST", body: JSON.stringify({}), timeoutMs: SYNC_TIMEOUT_MS,
      }));
    } catch (error) {
      showToast(errorText(error, t("syncError")), "error");
      await reload();
    } finally {
      setBusyId(null);
    }
  }

  function startSync(connection: ExternalConnection) {
    if (connection.auth_mode === "file") setDialog({ kind: "upload", connection });
    else if (connection.auth_mode === "stored" && connection.has_stored_password && connection.status === "active") void syncStored(connection);
    else if (connection.auth_mode === "stored") setDialog({ kind: "edit", connection });
    else setDialog({ kind: "sync", connection });
  }

  return (
    <div className="section-stack external-sources">
      {provider && !provider.enabled ? <StatusBanner tone="warning" message={t("providerDisabled")} /> : null}
      <div className="table-actions table-actions-start">
        <button type="button" className="button-primary" disabled={!provider?.enabled} onClick={() => setDialog({ kind: "add" })}>
          {t("add")}
        </button>
        <Link className="button-secondary" href="/photos/activities">{t("openActivities")}</Link>
      </div>

      {connections.length === 0 ? (
        <section className="card external-sources-empty">
          <h2 className="external-sources-title">{t("emptyTitle")}</h2>
          <p className="muted">{t("emptyText")}</p>
        </section>
      ) : null}

      {connections.map((connection) => {
        const markerCount = connection.sources.reduce((sum, source) => sum + source.marker_count, 0);
        const problem = connection.status !== "active" || connection.last_error_code !== null;
        const errorCode = connection.last_error_code;
        return (
          <section key={connection.id} className="card external-sources-card" aria-label={connection.display_name}>
            <div className="external-sources-head">
              <div>
                <h2 className="external-sources-title">{connection.display_name}</h2>
                <p className="muted">
                  {t("providerLine", { host: connection.instance_host })}
                  {connection.account_label ? ` · ${connection.account_label}` : ""}
                </p>
              </div>
              <div className="external-sources-badges">
                <Badge variant={STATUS_VARIANT[connection.status] ?? "neutral"} dot>{t(`status.${STATUS_VARIANT[connection.status] ? connection.status : "unknown"}`)}</Badge>
                <Badge variant={connection.auth_mode === "stored" ? "info" : "neutral"}>{t(`mode.${connection.auth_mode}`)}</Badge>
              </div>
            </div>

            {problem && errorCode ? (
              <StatusBanner tone="warning" message={KNOWN_ERRORS.has(errorCode) ? t(`errors.${errorCode}`) : t("errors.unknown")} />
            ) : null}

            <dl className="external-sources-facts">
              <div>
                <dt>{t("facts.activities")}</dt>
                <dd>{t("facts.activitiesValue", { count: markerCount })}</dd>
              </div>
              <div>
                <dt>{t("facts.lastSuccess")}</dt>
                <dd>{connection.last_success_at ? formatDateTime(connection.last_success_at, locale) : t("facts.never")}</dd>
              </div>
              <div>
                <dt>{t("facts.nextSync")}</dt>
                <dd>
                  {connection.auth_mode === "stored" && connection.next_sync_at
                    ? formatDateTime(connection.next_sync_at, locale)
                    : t(connection.auth_mode === "stored" ? "facts.paused" : "facts.manualOnly")}
                </dd>
              </div>
              <div>
                <dt>{t("facts.createdBy")}</dt>
                <dd>{connection.created_by_name ?? t("facts.creatorGone")}</dd>
              </div>
            </dl>

            {connection.sources.map((source) => (
              <p key={source.id} className="muted external-sources-source">
                {source.url ? <a href={source.url} target="_blank" rel="noopener noreferrer">{source.title}</a> : source.title}
                {" · "}
                {t("facts.activitiesValue", { count: source.marker_count })}
              </p>
            ))}

            <div className="table-actions table-actions-start">
              <button type="button" className="button-secondary" disabled={busyId !== null || !provider?.enabled} onClick={() => startSync(connection)}>
                {busyId === connection.id ? t("syncing") : t(connection.auth_mode === "file" ? "uploadAgain" : "syncNow")}
              </button>
              <button type="button" className="button-ghost" disabled={busyId !== null} onClick={() => setDialog({ kind: "edit", connection })}>
                {t("settings")}
              </button>
              <button type="button" className="button-ghost" disabled={busyId !== null} onClick={() => setDialog({ kind: "delete", connection })}>
                {t("disconnect")}
              </button>
            </div>
          </section>
        );
      })}

      {dialog?.kind === "add" && provider ? (
        <AddDialog provider={provider} errorText={errorText} onClose={() => setDialog(null)} onDone={(result) => { setDialog(null); showResult(result); }} />
      ) : null}
      {dialog?.kind === "sync" ? (
        <SyncDialog connection={dialog.connection} errorText={errorText} onClose={() => setDialog(null)} onDone={(result) => { setDialog(null); showResult(result); }} />
      ) : null}
      {dialog?.kind === "upload" ? (
        <UploadDialog connection={dialog.connection} errorText={errorText} onClose={() => setDialog(null)} onDone={(result) => { setDialog(null); showResult(result); }} />
      ) : null}
      {dialog?.kind === "edit" && provider ? (
        <EditDialog
          connection={dialog.connection}
          provider={provider}
          errorText={errorText}
          onClose={() => setDialog(null)}
          onDone={(connection) => { setDialog(null); upsert(connection); showToast(t("savedToast"), "success"); }}
        />
      ) : null}
      {dialog?.kind === "delete" ? (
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

type ErrorText = (error: unknown, fallback: string) => string;

/** E-Mail und Passwort des eCamp-Kontos. Kein Autofill mit dem hocX-Passwort (autoComplete aus). */
function LoginFields({ identifier, password, onIdentifier, onPassword, disabled }: {
  identifier: string; password: string; onIdentifier: (value: string) => void; onPassword: (value: string) => void; disabled: boolean;
}) {
  const t = useTranslations("tenantSettings.externalSources");
  return (
    <>
      <label className="field-stack">
        <span className="field-label">{t("form.identifier")}</span>
        <input type="email" value={identifier} onChange={(event) => onIdentifier(event.target.value)} autoComplete="off" maxLength={254} required disabled={disabled} />
      </label>
      <label className="field-stack">
        <span className="field-label">{t("form.password")}</span>
        <input type="password" value={password} onChange={(event) => onPassword(event.target.value)} autoComplete="off" maxLength={512} required disabled={disabled} />
        <span className="field-help">{t("form.passwordHint")}</span>
      </label>
    </>
  );
}

function ModeFields({ mode, consent, interval, storedAvailable, onMode, onConsent, onInterval, disabled }: {
  mode: "once" | "stored"; consent: boolean; interval: number; storedAvailable: boolean;
  onMode: (mode: "once" | "stored") => void; onConsent: (value: boolean) => void; onInterval: (value: number) => void; disabled: boolean;
}) {
  const t = useTranslations("tenantSettings.externalSources");
  return (
    <fieldset className="field-stack external-sources-modes" disabled={disabled}>
      <legend className="field-label">{t("form.modeLegend")}</legend>
      <label className="checkbox-row">
        <input type="radio" name="external-source-mode" checked={mode === "once"} onChange={() => onMode("once")} />
        <span>{t("form.modeOnce")}</span>
      </label>
      <p className="field-help">{t("form.modeOnceHint")}</p>
      <label className="checkbox-row">
        <input type="radio" name="external-source-mode" checked={mode === "stored"} onChange={() => onMode("stored")} disabled={!storedAvailable} />
        <span>{t("form.modeStored")}</span>
      </label>
      <p className="field-help">{storedAvailable ? t("form.modeStoredHint") : t("form.modeStoredUnavailable")}</p>
      {mode === "stored" ? (
        <>
          <label className="field-stack">
            <span className="field-label">{t("form.interval")}</span>
            <Select value={String(interval)} onChange={(event) => onInterval(Number(event.target.value))}>
              {INTERVALS.map((minutes) => <option key={minutes} value={minutes}>{t("form.intervalHours", { hours: minutes / 60 })}</option>)}
            </Select>
          </label>
          <label className="checkbox-row">
            <input type="checkbox" checked={consent} onChange={(event) => onConsent(event.target.checked)} />
            <span>{t("form.consent")}</span>
          </label>
        </>
      ) : null}
    </fieldset>
  );
}

function FileField({ onFiles, disabled }: { onFiles: (files: File[]) => void; disabled: boolean }) {
  const t = useTranslations("tenantSettings.externalSources");
  return (
    <label className="field-stack">
      <span className="field-label">{t("form.files")}</span>
      <input
        type="file"
        accept="application/json,.json"
        multiple
        required
        disabled={disabled}
        onChange={(event) => onFiles(Array.from(event.target.files ?? []).slice(0, MAX_UPLOAD_FILES))}
      />
      <span className="field-help">{t("form.filesHint")}</span>
    </label>
  );
}

function closestInterval(minutes: number): number {
  return INTERVALS.reduce((best, value) => (Math.abs(value - minutes) < Math.abs(best - minutes) ? value : best), INTERVALS[0]);
}

function AddDialog({ provider, errorText, onClose, onDone }: { provider: ExternalProvider; errorText: ErrorText; onClose: () => void; onDone: (result: SyncResult) => void }) {
  const t = useTranslations("tenantSettings.externalSources");
  const [way, setWay] = useState<"login" | "file">("login");
  const [campUrl, setCampUrl] = useState("");
  const [identifier, setIdentifier] = useState("");
  const [password, setPassword] = useState("");
  const [mode, setMode] = useState<"once" | "stored">("once");
  const [consent, setConsent] = useState(false);
  const [interval, setInterval] = useState(closestInterval(provider.default_interval_minutes));
  const [files, setFiles] = useState<File[]>([]);
  const [camps, setCamps] = useState<CampOption[] | null>(null);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);

  async function loadCamps() {
    if (busy || !identifier.trim() || !password) return;
    setBusy(true);
    setError(null);
    try {
      const result = await browserApiFetch<CampOption[]>("/api/integrations/ecamp3/camps", {
        method: "POST", body: JSON.stringify({ identifier: identifier.trim(), password }), timeoutMs: SYNC_TIMEOUT_MS,
      });
      setCamps(result ?? []);
    } catch (caught) {
      setError(errorText(caught, t("addError")));
    } finally {
      setBusy(false);
    }
  }

  async function submit(event: FormEvent) {
    event.preventDefault();
    if (busy) return;
    setBusy(true);
    setError(null);
    try {
      let result: SyncResult;
      if (way === "file") {
        const body = new FormData();
        files.forEach((file) => body.append("files", file));
        if (campUrl.trim()) body.append("camp_url", campUrl.trim());
        result = await browserApiFetch<SyncResult>("/api/integrations/connections/upload", { method: "POST", body, timeoutMs: SYNC_TIMEOUT_MS });
      } else {
        result = await browserApiFetch<SyncResult>("/api/integrations/connections", {
          method: "POST",
          timeoutMs: SYNC_TIMEOUT_MS,
          body: JSON.stringify({
            provider: "ecamp3", camp_url: campUrl.trim(), identifier: identifier.trim(), password, auth_mode: mode,
            consent: mode === "stored" && consent, sync_interval_minutes: mode === "stored" ? interval : null,
          }),
        });
      }
      setPassword("");
      onDone(result);
    } catch (caught) {
      setError(errorText(caught, t("addError")));
      setBusy(false);
    }
  }

  const loginReady = campUrl.trim().length >= 12 && identifier.trim().length >= 3 && password.length > 0 && (mode === "once" || consent);
  const ready = way === "file" ? files.length > 0 : loginReady;
  return (
    <Modal open title={t("addTitle")} description={t("addDescription", { host: provider.host })} onClose={onClose}>
      <form className="section-stack" onSubmit={(event) => void submit(event)}>
        <div className="external-sources-ways" role="radiogroup" aria-label={t("form.wayLegend")}>
          <label className="checkbox-row">
            <input type="radio" name="external-source-way" checked={way === "login"} onChange={() => setWay("login")} disabled={busy} />
            <span>{t("form.wayLogin")}</span>
          </label>
          <label className="checkbox-row">
            <input type="radio" name="external-source-way" checked={way === "file"} onChange={() => setWay("file")} disabled={busy} />
            <span>{t("form.wayFile")}</span>
          </label>
        </div>

        {way === "login" ? (
          <>
            <LoginFields identifier={identifier} password={password} onIdentifier={setIdentifier} onPassword={setPassword} disabled={busy} />
            <p className="field-help">{t("form.noPasswordHint")}</p>
            <label className="field-stack">
              <span className="field-label">{t("form.campUrl")}</span>
              <input
                type="text"
                value={campUrl}
                onChange={(event) => setCampUrl(event.target.value)}
                placeholder={`https://${provider.host}/camps/…`}
                maxLength={500}
                required
                disabled={busy}
              />
              <span className="field-help">{t("form.campUrlHint")}</span>
            </label>
            <div className="table-actions table-actions-start">
              <button type="button" className="button-ghost" disabled={busy || !identifier.trim() || !password} onClick={() => void loadCamps()}>
                {t("form.loadCamps")}
              </button>
            </div>
            {camps !== null && camps.length === 0 ? <p className="muted">{t("form.noCamps")}</p> : null}
            {camps && camps.length > 0 ? (
              <label className="field-stack">
                <span className="field-label">{t("form.campSelect")}</span>
                <Select value={camps.some((camp) => camp.external_id === campUrl) ? campUrl : ""} onChange={(event) => setCampUrl(event.target.value)} disabled={busy}>
                  <option value="">{t("form.campSelectPlaceholder")}</option>
                  {camps.map((camp) => <option key={camp.external_id} value={camp.external_id}>{camp.title}</option>)}
                </Select>
              </label>
            ) : null}
            <ModeFields
              mode={mode} consent={consent} interval={interval} storedAvailable={provider.stored_available}
              onMode={setMode} onConsent={setConsent} onInterval={setInterval} disabled={busy}
            />
          </>
        ) : (
          <>
            <p className="muted">{t("form.fileIntro", { host: provider.host })}</p>
            <FileField onFiles={setFiles} disabled={busy} />
            <label className="field-stack">
              <span className="field-label">{t("form.campUrlOptional")}</span>
              <input type="text" value={campUrl} onChange={(event) => setCampUrl(event.target.value)} maxLength={500} disabled={busy} />
            </label>
          </>
        )}

        {error ? <StatusBanner tone="error" message={error} /> : null}
        <div className="modal-actions">
          <button type="button" className="button-ghost" onClick={onClose} disabled={busy}>{t("cancel")}</button>
          <button type="submit" className="button-primary" disabled={busy || !ready}>{busy ? t("working") : t("connect")}</button>
        </div>
      </form>
    </Modal>
  );
}

function SyncDialog({ connection, errorText, onClose, onDone }: { connection: ExternalConnection; errorText: ErrorText; onClose: () => void; onDone: (result: SyncResult) => void }) {
  const t = useTranslations("tenantSettings.externalSources");
  const [identifier, setIdentifier] = useState(connection.account_label ?? "");
  const [password, setPassword] = useState("");
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);

  async function submit(event: FormEvent) {
    event.preventDefault();
    if (busy) return;
    setBusy(true);
    setError(null);
    try {
      const result = await browserApiFetch<SyncResult>(`/api/integrations/connections/${connection.id}/sync`, {
        method: "POST", body: JSON.stringify({ identifier: identifier.trim(), password }), timeoutMs: SYNC_TIMEOUT_MS,
      });
      setPassword("");
      onDone(result);
    } catch (caught) {
      setError(errorText(caught, t("syncError")));
      setBusy(false);
    }
  }

  return (
    <Modal open title={t("syncTitle")} description={t("syncDescription", { name: connection.display_name })} onClose={onClose}>
      <form className="section-stack" onSubmit={(event) => void submit(event)}>
        <LoginFields identifier={identifier} password={password} onIdentifier={setIdentifier} onPassword={setPassword} disabled={busy} />
        {error ? <StatusBanner tone="error" message={error} /> : null}
        <div className="modal-actions">
          <button type="button" className="button-ghost" onClick={onClose} disabled={busy}>{t("cancel")}</button>
          <button type="submit" className="button-primary" disabled={busy || identifier.trim().length < 3 || !password}>{busy ? t("working") : t("syncNow")}</button>
        </div>
      </form>
    </Modal>
  );
}

function UploadDialog({ connection, errorText, onClose, onDone }: { connection: ExternalConnection; errorText: ErrorText; onClose: () => void; onDone: (result: SyncResult) => void }) {
  const t = useTranslations("tenantSettings.externalSources");
  const [files, setFiles] = useState<File[]>([]);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);

  async function submit(event: FormEvent) {
    event.preventDefault();
    if (busy || files.length === 0) return;
    setBusy(true);
    setError(null);
    try {
      const body = new FormData();
      files.forEach((file) => body.append("files", file));
      onDone(await browserApiFetch<SyncResult>(`/api/integrations/connections/${connection.id}/upload`, { method: "POST", body, timeoutMs: SYNC_TIMEOUT_MS }));
    } catch (caught) {
      setError(errorText(caught, t("syncError")));
      setBusy(false);
    }
  }

  return (
    <Modal open title={t("uploadTitle")} description={t("form.fileIntro", { host: connection.instance_host })} onClose={onClose}>
      <form className="section-stack" onSubmit={(event) => void submit(event)}>
        <FileField onFiles={setFiles} disabled={busy} />
        {error ? <StatusBanner tone="error" message={error} /> : null}
        <div className="modal-actions">
          <button type="button" className="button-ghost" onClick={onClose} disabled={busy}>{t("cancel")}</button>
          <button type="submit" className="button-primary" disabled={busy || files.length === 0}>{busy ? t("working") : t("uploadAgain")}</button>
        </div>
      </form>
    </Modal>
  );
}

function EditDialog({ connection, provider, errorText, onClose, onDone }: {
  connection: ExternalConnection; provider: ExternalProvider; errorText: ErrorText; onClose: () => void; onDone: (connection: ExternalConnection) => void;
}) {
  const t = useTranslations("tenantSettings.externalSources");
  const isFile = connection.auth_mode === "file";
  const [name, setName] = useState(connection.display_name);
  const [mode, setMode] = useState<"once" | "stored">(connection.auth_mode === "stored" ? "stored" : "once");
  const [interval, setInterval] = useState(closestInterval(connection.sync_interval_minutes));
  const [identifier, setIdentifier] = useState(connection.account_label ?? "");
  const [password, setPassword] = useState("");
  const [consent, setConsent] = useState(false);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);
  // Passwort nötig: neu auf «merken» gestellt, oder die Verbindung wartet auf ein neues Passwort.
  const needsPassword = !isFile && mode === "stored" && (!connection.has_stored_password || connection.status !== "active");

  async function submit(event: FormEvent) {
    event.preventDefault();
    if (busy) return;
    setBusy(true);
    setError(null);
    const withLogin = !isFile && mode === "stored" && password.length > 0;
    try {
      const result = await browserApiFetch<ExternalConnection>(`/api/integrations/connections/${connection.id}`, {
        method: "PATCH",
        timeoutMs: SYNC_TIMEOUT_MS,
        body: JSON.stringify({
          display_name: name.trim() || null,
          ...(isFile ? {} : { auth_mode: mode }),
          ...(mode === "stored" && !isFile ? { sync_interval_minutes: interval } : {}),
          ...(withLogin ? { identifier: identifier.trim(), password, consent } : {}),
        }),
      });
      setPassword("");
      onDone(result);
    } catch (caught) {
      setError(errorText(caught, t("saveError")));
      setBusy(false);
    }
  }

  const ready = name.trim().length > 0 && (!needsPassword || (identifier.trim().length >= 3 && password.length > 0 && consent))
    && (password.length === 0 || mode !== "stored" || consent);
  return (
    <Modal open title={t("editTitle")} description={connection.display_name} onClose={onClose}>
      <form className="section-stack" onSubmit={(event) => void submit(event)}>
        <label className="field-stack">
          <span className="field-label">{t("form.name")}</span>
          <input type="text" value={name} onChange={(event) => setName(event.target.value)} maxLength={200} required disabled={busy} />
        </label>
        {isFile ? null : (
          <>
            <ModeFields
              mode={mode} consent={consent} interval={interval} storedAvailable={provider.stored_available}
              onMode={setMode} onConsent={setConsent} onInterval={setInterval} disabled={busy}
            />
            {mode === "stored" ? (
              <>
                <p className="field-help">{needsPassword ? t("form.passwordNeeded") : t("form.passwordOptional")}</p>
                <LoginFieldsOptional
                  identifier={identifier} password={password} onIdentifier={setIdentifier} onPassword={setPassword} disabled={busy} required={needsPassword}
                />
              </>
            ) : connection.has_stored_password ? (
              <p className="field-help">{t("form.switchToOnceHint")}</p>
            ) : null}
          </>
        )}
        {error ? <StatusBanner tone="error" message={error} /> : null}
        <div className="modal-actions">
          <button type="button" className="button-ghost" onClick={onClose} disabled={busy}>{t("cancel")}</button>
          <button type="submit" className="button-primary" disabled={busy || !ready}>{busy ? t("working") : t("save")}</button>
        </div>
      </form>
    </Modal>
  );
}

function LoginFieldsOptional({ identifier, password, onIdentifier, onPassword, disabled, required }: {
  identifier: string; password: string; onIdentifier: (value: string) => void; onPassword: (value: string) => void; disabled: boolean; required: boolean;
}) {
  const t = useTranslations("tenantSettings.externalSources");
  return (
    <>
      <label className="field-stack">
        <span className="field-label">{t("form.identifier")}</span>
        <input type="email" value={identifier} onChange={(event) => onIdentifier(event.target.value)} autoComplete="off" maxLength={254} required={required} disabled={disabled} />
      </label>
      <label className="field-stack">
        <span className="field-label">{t("form.password")}</span>
        <input type="password" value={password} onChange={(event) => onPassword(event.target.value)} autoComplete="off" maxLength={512} required={required} disabled={disabled} />
      </label>
    </>
  );
}

function DeleteDialog({ connection, errorText, onClose, onDone }: { connection: ExternalConnection; errorText: ErrorText; onClose: () => void; onDone: () => void }) {
  const t = useTranslations("tenantSettings.externalSources");
  const [keep, setKeep] = useState(true);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const submitted = useRef(false);

  async function submit() {
    if (submitted.current) return;
    submitted.current = true;
    setBusy(true);
    setError(null);
    try {
      await browserApiFetch<null>(`/api/integrations/connections/${connection.id}?keep_markers=${keep ? "true" : "false"}`, { method: "DELETE" });
      onDone();
    } catch (caught) {
      submitted.current = false;
      setError(errorText(caught, t("disconnectError")));
      setBusy(false);
    }
  }

  return (
    <Modal open title={t("disconnectTitle")} description={t("disconnectDescription", { name: connection.display_name })} onClose={onClose}>
      <div className="section-stack">
        <label className="checkbox-row">
          <input type="checkbox" checked={keep} onChange={(event) => setKeep(event.target.checked)} disabled={busy} />
          <span>{t("disconnectKeep")}</span>
        </label>
        <p className="field-help">{t(keep ? "disconnectKeepHint" : "disconnectDeleteHint")}</p>
        {error ? <StatusBanner tone="error" message={error} /> : null}
        <div className="modal-actions">
          <button type="button" className="button-ghost" onClick={onClose} disabled={busy}>{t("cancel")}</button>
          <button type="button" className="button-danger" onClick={() => void submit()} disabled={busy}>{busy ? t("working") : t("disconnect")}</button>
        </div>
      </div>
    </Modal>
  );
}
