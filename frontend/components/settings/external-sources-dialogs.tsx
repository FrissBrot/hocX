"use client";

import { FormEvent, useId, useRef, useState } from "react";
import { useLocale, useTranslations } from "next-intl";

import { CopyField } from "@/components/ui/copy-field";
import { Modal } from "@/components/ui/modal";
import { SegmentedControl } from "@/components/ui/segmented-control";
import { StatusBanner } from "@/components/ui/status-banner";
import { Switch } from "@/components/ui/switch";
import { browserApiFetch } from "@/lib/api/client";
import { campExportLinks, parseCampId } from "@/lib/integrations/ecamp";
import { useShortcutLabel } from "@/lib/search/shortcuts";
import { formatDateTime } from "@/lib/utils/format";

import {
  ChoiceCard, closestInterval, useProviderName, INTERVALS, MAX_UPLOAD_FILES, SourceIcon, SYNC_TIMEOUT_MS,
  type ErrorText, type ExternalConnection, type ExternalProvider, type SyncResult,
} from "./external-sources-shared";

// Dialoge einer bestehenden Verbindung (Abgleich mit Anmeldung, Programmdatei, Einstellungen,
// Trennen) und Formularteile, die auch der Verbinden-Ablauf nutzt (external-sources-connect.tsx).
// Das eCamp-Passwort verlässt die Formulare nur im Body der Anfrage und wird nach dem Absenden geleert.

/** E-Mail und Passwort des eCamp-Kontos. Kein Autofill mit dem hocX-Passwort (autoComplete aus). */
export function LoginFields({ identifier, password, onIdentifier, onPassword, disabled, required = true, autoFocus }: {
  identifier: string; password: string; onIdentifier: (value: string) => void; onPassword: (value: string) => void; disabled: boolean;
  required?: boolean; autoFocus?: "identifier" | "password";
}) {
  const t = useTranslations("tenantSettings.externalSources");
  return (
    <>
      <label className="field-stack">
        <span className="field-label">{t("form.identifier")}</span>
        <input
          type="email" value={identifier} onChange={(event) => onIdentifier(event.target.value)} autoComplete="off" maxLength={254}
          required={required} disabled={disabled} autoFocus={autoFocus === "identifier"}
        />
      </label>
      <label className="field-stack">
        <span className="field-label">{t("form.password")}</span>
        <input
          type="password" value={password} onChange={(event) => onPassword(event.target.value)} autoComplete="off" maxLength={512}
          required={required} disabled={disabled} autoFocus={autoFocus === "password"}
        />
        <span className="field-help">{t("form.passwordHint")}</span>
      </label>
    </>
  );
}

/** «Nur einmalig» oder «Passwort merken» als Auswahlkarten; bei «merken» Takt und Zustimmung. */
export function ModeFields({ mode, consent, interval, storedAvailable, onMode, onConsent, onInterval, disabled, showConsent = true }: {
  mode: "once" | "stored"; consent: boolean; interval: number; storedAvailable: boolean;
  onMode: (mode: "once" | "stored") => void; onConsent: (value: boolean) => void; onInterval: (value: number) => void; disabled: boolean;
  showConsent?: boolean;
}) {
  const t = useTranslations("tenantSettings.externalSources");
  const name = useId();
  const intervalLabel = useId();
  return (
    <>
      <fieldset className="external-sources-fieldset" disabled={disabled}>
        <legend className="field-label">{t("form.modeLegend")}</legend>
        <div className="external-sources-choices">
          <ChoiceCard
            name={name} checked={mode === "once"} onSelect={() => onMode("once")}
            title={t("form.modeOnce")} description={t("form.modeOnceHint")} meta={t("mode.once")}
          />
          <ChoiceCard
            name={name} checked={mode === "stored"} onSelect={() => onMode("stored")} disabled={!storedAvailable}
            title={t("form.modeStored")} description={storedAvailable ? t("form.modeStoredHint") : t("form.modeStoredUnavailable")} meta={t("form.modeStoredMeta")}
          />
        </div>
      </fieldset>
      {mode === "stored" ? (
        <div className="field-stack">
          <span className="field-label" id={intervalLabel}>{t("form.interval")}</span>
          <SegmentedControl
            aria-labelledby={intervalLabel}
            className="external-sources-interval"
            value={String(interval)}
            onChange={(value) => onInterval(Number(value))}
            options={INTERVALS.map((minutes) => ({ value: String(minutes), label: t("form.intervalHours", { hours: minutes / 60 }), disabled }))}
          />
        </div>
      ) : null}
      {mode === "stored" && showConsent ? <ConsentField consent={consent} onConsent={onConsent} disabled={disabled} /> : null}
    </>
  );
}

/** Ausdrückliche Zustimmung zum Speichern des Passworts (Pflicht für «merken»). */
export function ConsentField({ consent, onConsent, disabled }: { consent: boolean; onConsent: (value: boolean) => void; disabled: boolean }) {
  const t = useTranslations("tenantSettings.externalSources");
  return (
    <fieldset className="external-sources-fieldset" disabled={disabled}>
      <legend className="field-label">{t("form.consentLegend")}</legend>
      <label className={`external-sources-choice${consent ? " is-checked" : ""}`}>
        <input type="checkbox" checked={consent} onChange={(event) => onConsent(event.target.checked)} />
        <span className="external-sources-choice-text">
          <span className="external-sources-choice-title">{t("form.consent")}</span>
          <span className="external-sources-choice-description">{t("form.consentHint")}</span>
        </span>
      </label>
    </fieldset>
  );
}

export function FileField({ onFiles, disabled, autoFocus }: { onFiles: (files: File[]) => void; disabled: boolean; autoFocus?: boolean }) {
  const t = useTranslations("tenantSettings.externalSources");
  return (
    <label className="field-stack">
      <span className="field-label">{t("form.files")}</span>
      <input
        type="file"
        accept="application/json,.json,.jsonhal"
        multiple
        required
        disabled={disabled}
        autoFocus={autoFocus}
        onChange={(event) => onFiles(Array.from(event.target.files ?? []).slice(0, MAX_UPLOAD_FILES))}
      />
      <span className="field-help">{t("form.filesHint")}</span>
    </label>
  );
}

/** Ein Export-Link: kopierbar und als Link-Knopf (neuer Tab, nur der konfigurierte eCamp-Host). */
function ExportLink({ label, href }: { label: string; href: string }) {
  const t = useTranslations("tenantSettings.externalSources");
  return (
    <div className="external-sources-export-link">
      <span className="field-label">{label}</span>
      <div className="external-sources-export-row">
        <CopyField label={label} value={href} />
        <a className="button-secondary" href={href} target="_blank" rel="noopener noreferrer">
          {t("guide.open")}
          <SourceIcon name="external" />
        </a>
      </div>
    </div>
  );
}

/** Anleitung «Programmdatei aus eCamp speichern» mit fertigen Export-Links, sobald die Lager-ID
 * bekannt ist (aus einer eingefügten Lager-Adresse oder aus der bestehenden Verbindung). */
export function ExportGuide({ host, campUrl, onCampUrl, campId: knownCampId, disabled }: {
  host: string; campUrl?: string; onCampUrl?: (value: string) => void; campId?: string | null; disabled?: boolean;
}) {
  const t = useTranslations("tenantSettings.externalSources");
  const shortcut = useShortcutLabel();
  const helpId = useId();
  const parsed = knownCampId ?? (campUrl ? parseCampId(campUrl, host) : null);
  const links = parsed ? campExportLinks(host, parsed) : null;
  const invalid = !knownCampId && Boolean(campUrl?.trim()) && !parsed;
  return (
    <section className="external-sources-guide" aria-labelledby={`${helpId}-title`}>
      <h3 className="external-sources-guide-title" id={`${helpId}-title`}>{t("guide.title")}</h3>
      <ol className="external-sources-guide-steps">
        <li>{t("guide.step1", { host })}</li>
        <li>
          <span>{t("guide.step2")}</span>
          {onCampUrl ? (
            <label className="field-stack external-sources-guide-field">
              <span className="field-label">{t("form.campUrlOptional")}</span>
              <input
                type="text" inputMode="url" value={campUrl ?? ""} onChange={(event) => onCampUrl(event.target.value)} maxLength={500}
                placeholder={`https://${host}/camps/…`} disabled={disabled} aria-invalid={invalid || undefined} aria-describedby={helpId}
              />
              <span className="field-help" id={helpId}>{invalid ? t("guide.invalidUrl", { host }) : t("guide.campUrlHint")}</span>
            </label>
          ) : null}
        </li>
        <li>
          <span>{t("guide.step3")}</span>
          {links ? (
            <ExportLink label={t("guide.activitiesLink")} href={links.activities} />
          ) : (
            <code className="external-sources-guide-code">{`https://${host}/api/camps/<${t("guide.campIdPlaceholder")}>/activities.jsonhal`}</code>
          )}
        </li>
        <li>{t("guide.step4", { shortcut: shortcut("S") })}</li>
        <li>{t("guide.step5")}</li>
      </ol>
      <div className="external-sources-guide-extra">
        <p className="muted">{t("guide.optional")}</p>
        {links ? <ExportLink label={t("guide.campLink")} href={links.camp} /> : null}
        <p className="muted">{t("guide.again")}</p>
      </div>
    </section>
  );
}

export function SyncDialog({ connection, errorText, onClose, onDone }: { connection: ExternalConnection; errorText: ErrorText; onClose: () => void; onDone: (result: SyncResult) => void }) {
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
        <LoginFields
          identifier={identifier} password={password} onIdentifier={setIdentifier} onPassword={setPassword} disabled={busy}
          autoFocus={identifier ? "password" : "identifier"}
        />
        {error ? <StatusBanner tone="error" message={error} /> : null}
        <div className="modal-actions">
          <button type="button" className="button-ghost" onClick={onClose} disabled={busy}>{t("cancel")}</button>
          <button type="submit" className="button-primary" disabled={busy || identifier.trim().length < 3 || !password}>{busy ? t("working") : t("syncWithLogin")}</button>
        </div>
      </form>
    </Modal>
  );
}

export function UploadDialog({ connection, errorText, onClose, onDone }: { connection: ExternalConnection; errorText: ErrorText; onClose: () => void; onDone: (result: SyncResult) => void }) {
  const t = useTranslations("tenantSettings.externalSources");
  const [files, setFiles] = useState<File[]>([]);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const campId = connection.sources[0]?.external_id ?? null;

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
    <Modal open size="wide" title={t("uploadTitle")} description={t("uploadDescription", { name: connection.display_name })} onClose={onClose}>
      <form className="section-stack" onSubmit={(event) => void submit(event)}>
        <ExportGuide host={connection.instance_host} campId={campId && /^[0-9a-f]{12}$/.test(campId) ? campId : null} />
        <FileField onFiles={setFiles} disabled={busy} />
        {error ? <StatusBanner tone="error" message={error} /> : null}
        <div className="modal-actions">
          <button type="button" className="button-ghost" onClick={onClose} disabled={busy}>{t("cancel")}</button>
          <button type="submit" className="button-primary" disabled={busy || files.length === 0}>{busy ? t("working") : t("uploadSubmit")}</button>
        </div>
      </form>
    </Modal>
  );
}

/** «Verbindung bearbeiten» (eCamp): Zugang · Auswahl · Abgleich wie im Verbinden-Ablauf, daneben
 * «Aktuell». Lager-Schalter werden erst mit «Speichern» übernommen. */
export function EditDialog({ connection, provider, errorText, onClose, onDone }: {
  connection: ExternalConnection; provider: ExternalProvider; errorText: ErrorText; onClose: () => void; onDone: (connection: ExternalConnection) => void;
}) {
  const t = useTranslations("tenantSettings.externalSources");
  const providerName = useProviderName();
  const locale = useLocale();
  const formId = useId();
  const isFile = connection.auth_mode === "file";
  const paused = connection.status !== "active";
  const [name, setName] = useState(connection.display_name);
  const [mode, setMode] = useState<"once" | "stored">(connection.auth_mode === "stored" ? "stored" : "once");
  const [interval, setInterval] = useState(closestInterval(connection.sync_interval_minutes));
  const [identifier, setIdentifier] = useState(connection.account_label ?? "");
  const [password, setPassword] = useState("");
  const [consent, setConsent] = useState(false);
  const [enabled, setEnabled] = useState<Record<string, boolean>>(() => Object.fromEntries(connection.sources.map((source) => [source.id, source.enabled])));
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);
  // Passwort nötig: neu auf «merken» gestellt, oder die Verbindung wartet auf ein neues Passwort.
  const needsPassword = !isFile && mode === "stored" && (!connection.has_stored_password || paused);
  const withLogin = !isFile && mode === "stored" && password.length > 0;
  const markerCount = connection.sources.reduce((sum, source) => sum + source.marker_count, 0);

  async function submit(event: FormEvent) {
    event.preventDefault();
    if (busy) return;
    setBusy(true);
    setError(null);
    try {
      let latest: ExternalConnection | null = null;
      for (const source of connection.sources) {
        if (enabled[source.id] !== source.enabled) {
          latest = await browserApiFetch<ExternalConnection>(`/api/integrations/sources/${source.id}`, { method: "PATCH", body: JSON.stringify({ enabled: enabled[source.id] }) });
        }
      }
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
      onDone(result ?? latest ?? connection);
    } catch (caught) {
      setError(errorText(caught, t("saveError")));
      setBusy(false);
    }
  }

  const ready = name.trim().length > 0 && (!needsPassword || (identifier.trim().length >= 3 && password.length > 0 && consent))
    && (password.length === 0 || mode !== "stored" || consent);
  return (
    <Modal
      open
      size="wide"
      className="external-sources-edit"
      title={t("editTitle")}
      description={t("editDescription", { provider: providerName(connection.provider), name: connection.display_name })}
      onClose={onClose}
      footer={
        <div className="modal-actions">
          <button type="button" className="button-ghost" onClick={onClose} disabled={busy}>{t("cancel")}</button>
          <button type="submit" form={formId} className="button-primary" disabled={busy || !ready}>{busy ? t("working") : t(withLogin ? "saveAndSync" : "save")}</button>
        </div>
      }
    >
      <form id={formId} className="external-sources-split" onSubmit={(event) => void submit(event)}>
        <div className="section-stack">
          {paused && connection.auth_mode === "stored" ? <StatusBanner tone="warning" message={t("form.pausedNotice")} /> : null}
          <h3 className="external-sources-sep">{t("edit.access")}</h3>
          {isFile ? <StatusBanner tone="neutral" message={t("form.fileModeNotice")} />
            : mode === "stored" ? (
              <fieldset className="external-sources-fieldset external-sources-login" disabled={busy}>
                <legend className="visually-hidden">{t("form.loginLegend")}</legend>
                <p className="field-help">{needsPassword ? t("form.passwordNeeded") : t("form.passwordOptional")}</p>
                <LoginFields identifier={identifier} password={password} onIdentifier={setIdentifier} onPassword={setPassword} disabled={busy} required={needsPassword} />
              </fieldset>
            ) : <p className="external-sources-static">{t("edit.onceAccess")}</p>}

          <h3 className="external-sources-sep">{t("edit.selection")}</h3>
          {connection.sources.length ? (
            <div className="external-sources-switches">
              {connection.sources.map((source) => (
                <Switch
                  key={source.id}
                  checked={enabled[source.id] ?? source.enabled}
                  onChange={(value) => setEnabled((current) => ({ ...current, [source.id]: value }))}
                  disabled={busy}
                  label={source.title}
                  help={(enabled[source.id] ?? source.enabled) ? t("edit.sourceOn") : t("sourceOff")}
                />
              ))}
            </div>
          ) : <p className="muted">{t("edit.noSources")}</p>}

          <h3 className="external-sources-sep">{t("edit.sync")}</h3>
          {isFile ? <p className="external-sources-static">{t("wizard.fileRhythm")}</p> : (
            <ModeFields
              mode={mode} consent={consent} interval={interval} storedAvailable={provider.stored_available}
              onMode={setMode} onConsent={setConsent} onInterval={setInterval} disabled={busy}
              showConsent={false}
            />
          )}
          {!isFile && mode === "stored" && (needsPassword || password.length > 0) ? (
            <ConsentField consent={consent} onConsent={setConsent} disabled={busy} />
          ) : !isFile && mode === "once" && connection.has_stored_password ? (
            <StatusBanner tone="warning" message={t("form.switchToOnceHint")} />
          ) : null}
          <label className="field-stack">
            <span className="field-label">{t("wizard.nameInHocx")}</span>
            <input type="text" value={name} onChange={(event) => setName(event.target.value)} maxLength={200} required disabled={busy} />
          </label>
          {error ? <StatusBanner tone="error" message={error} /> : null}
        </div>
        <aside className="external-sources-summary" aria-labelledby={`${formId}-current`}>
          <h3 className="external-sources-block-title" id={`${formId}-current`}>{t("edit.current")}</h3>
          <dl className="external-sources-summary-list">
            <div><dt>{t("facts.activities")}</dt><dd>{t("facts.activitiesValue", { count: markerCount })}</dd></div>
            {connection.photo_count !== null && connection.photo_count !== undefined ? (
              <div><dt>{t("facts.photos")}</dt><dd>{t("facts.photosValue", { count: connection.photo_count })}</dd></div>
            ) : null}
            <div><dt>{t("facts.lastSuccess")}</dt><dd>{connection.last_success_at ? formatDateTime(connection.last_success_at, locale) : t("facts.never")}</dd></div>
          </dl>
        </aside>
      </form>
    </Modal>
  );
}

export function DeleteDialog({ connection, errorText, onClose, onDone }: { connection: ExternalConnection; errorText: ErrorText; onClose: () => void; onDone: () => void }) {
  const t = useTranslations("tenantSettings.externalSources");
  const name = useId();
  const [keep, setKeep] = useState(true);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const submitted = useRef(false);
  const markerCount = connection.sources.reduce((sum, source) => sum + source.marker_count, 0);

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
    <Modal open title={t("disconnectTitle", { name: connection.display_name })} description={t("disconnectDescription")} onClose={onClose}>
      <div className="section-stack">
        <fieldset className="external-sources-fieldset" disabled={busy}>
          <legend className="field-label">{t("disconnectLegend", { count: markerCount })}</legend>
          <div className="external-sources-choices">
            <ChoiceCard name={name} checked={keep} onSelect={() => setKeep(true)} title={t("disconnectKeep")} description={t("disconnectKeepHint")} meta={t("recommended")} />
            <ChoiceCard name={name} checked={!keep} onSelect={() => setKeep(false)} title={t("disconnectDelete")} description={t("disconnectDeleteHint")} />
          </div>
        </fieldset>
        {error ? <StatusBanner tone="error" message={error} /> : null}
        <div className="modal-actions">
          <button type="button" className="button-ghost" onClick={onClose} disabled={busy}>{t("cancel")}</button>
          <button type="button" className="button-danger" onClick={() => void submit()} disabled={busy}>
            {busy ? t("working") : t(keep ? "disconnectAndKeep" : "disconnectAndDelete")}
          </button>
        </div>
      </div>
    </Modal>
  );
}
