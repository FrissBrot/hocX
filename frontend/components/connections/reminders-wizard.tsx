"use client";

import { FormEvent, useCallback, useEffect, useRef, useState } from "react";
import { useLocale, useTranslations } from "next-intl";

import { RemindersGuide } from "@/components/connections/setup-guides";
import { TagFilterField } from "@/components/connections/tag-filter-field";
import { TotpQrCode } from "@/components/security/totp-qr-code";
import { CopyField } from "@/components/ui/copy-field";
import { Modal } from "@/components/ui/modal";
import { Select } from "@/components/ui/select";
import { StatusBanner } from "@/components/ui/status-banner";
import { useToast } from "@/contexts/toast-context";
import {
  CALDAV_API,
  appleProfileUrl,
  createCalDavConnection,
  detectDevice,
  fetchCalDavConnection,
  isAppleMobile,
  previewCalDav,
  resetCalDavPassword,
  type CalDavConnection,
  type CalDavCredentials,
  type CalDavDevice,
} from "@/lib/caldav";
import { formatDateTime } from "@/lib/utils/format";

const FORM_ID = "reminders-wizard-form";
const POLL_MS = 4000;
const DEVICES: CalDavDevice[] = ["iphone", "mac", "other"];
const NAME_MAX = 80;

function validName(value: string): boolean {
  const length = value.trim().length;
  return length !== 0 && length <= NAME_MAX;
}

/**
 * Assistent «Pendenzen in Apple Erinnerungen anzeigen» (Plan «Bedienbarkeit», verbindlich):
 * 1. Gerät wählen - mit guten Standards (meine Pendenzen, keine Tag-Einschränkung, nur lesend,
 *    Gerätename vorgeschlagen); alles Weitere unter «Mehr Optionen».
 * 2. Einrichten - Apple: Konfigurationsprofil (auf dem iPhone direkt, am Computer per QR-Code),
 *    sonst bzw. als Rückfall Server/Benutzer/Passwort zum Kopieren; bebilderte Anleitung je Gerät;
 *    «Verbindung erkannt», sobald das Gerät zum ersten Mal abruft.
 */
export function RemindersWizard({
  open,
  tenantName,
  tagOptions,
  mfaActive = false,
  resume = null,
  onClose,
  onCreated,
}: {
  open: boolean;
  tenantName: string;
  tagOptions: string[];
  /** Konto nutzt einen zweiten Faktor bzw. der Verein verlangt ihn: Hinweis, wenn Abhaken an ist */
  mfaActive?: boolean;
  /** Neues Passwort einer bestehenden Verbindung: direkt beim Einrichten beginnen */
  resume?: CalDavCredentials | null;
  onClose: () => void;
  onCreated: (connection: CalDavConnection) => void;
}) {
  const t = useTranslations("connections.reminders");
  const tWizard = useTranslations("connections.reminders.wizard");
  const locale = useLocale();
  const showToast = useToast();
  const [step, setStep] = useState<"device" | "setup">("device");
  const [device, setDevice] = useState<CalDavDevice>("iphone");
  const [onAppleMobile, setOnAppleMobile] = useState(false);
  const [name, setName] = useState("");
  const [nameTouched, setNameTouched] = useState(false);
  const [moreOpen, setMoreOpen] = useState(false);
  const [scope, setScope] = useState<"mine" | "all">("mine");
  const [tags, setTags] = useState<string[]>([]);
  const [allowComplete, setAllowComplete] = useState(false);
  const [busy, setBusy] = useState(false);
  const [credentials, setCredentials] = useState<CalDavCredentials | null>(null);
  const [connection, setConnection] = useState<CalDavConnection | null>(null);
  const [origin, setOrigin] = useState("");
  const headingRef = useRef<HTMLHeadingElement | null>(null);

  // Vorauswahl nach dem Gerät, auf dem die Seite läuft (erst im Browser bekannt)
  useEffect(() => {
    if (!open) return;
    const detected = detectDevice(navigator.userAgent, navigator.maxTouchPoints);
    setOrigin(window.location.origin);
    setOnAppleMobile(isAppleMobile(navigator.userAgent, navigator.maxTouchPoints));
    setStep("device");
    setDevice(detected);
    setName(tWizard(`defaultName.${detected}`));
    setNameTouched(false);
    setMoreOpen(false);
    setScope("mine");
    setTags([]);
    setAllowComplete(false);
    setCredentials(resume);
    setConnection(resume?.connection ?? null);
    if (resume) {
      setName(resume.connection.name);
      setStep("setup");
    }
    // eslint-disable-next-line react-hooks/exhaustive-deps -- nur beim Öffnen vorbelegen, nicht bei jeder neuen t-Funktion
  }, [open, resume]);

  function chooseDevice(next: CalDavDevice) {
    setDevice(next);
    if (!nameTouched) setName(tWizard(`defaultName.${next}`));
  }

  useEffect(() => {
    if (step === "setup") headingRef.current?.focus();
  }, [step]);

  // «Verbindung erkannt»: nachsehen, bis das Gerät zum ersten Mal abgerufen hat
  const connectionId = connection?.id ?? null;
  const detected = Boolean(connection?.last_accessed_at);
  useEffect(() => {
    if (!open || step !== "setup" || !connectionId || detected) return;
    const timer = setInterval(() => {
      fetchCalDavConnection(connectionId)
        .then((next) => {
          setConnection(next);
          onCreated(next);
        })
        .catch(() => {});
    }, POLL_MS);
    return () => clearInterval(timer);
  }, [open, step, connectionId, detected, onCreated]);

  const preview = useCallback((selected: string[]) => previewCalDav(scope, selected).then((result) => result.count), [scope]);

  const nameValid = validName(name);

  async function create(event?: FormEvent) {
    event?.preventDefault();
    if (!nameValid || busy) return;
    setBusy(true);
    try {
      const created = await createCalDavConnection({
        name: name.trim(),
        list_name: t("listName", { tenant: tenantName }),
        todo_scope: scope,
        filter_tags: tags,
        allow_complete: allowComplete,
      });
      setCredentials(created);
      setConnection(created.connection);
      onCreated(created.connection);
      setStep("setup");
    } catch (error) {
      showToast(error instanceof Error && error.message ? error.message : t("errors.failed"), "error");
    } finally {
      setBusy(false);
    }
  }

  async function newLink() {
    if (!connection) return;
    setBusy(true);
    try {
      const fresh = await resetCalDavPassword(connection.id);
      setCredentials(fresh);
      setConnection(fresh.connection);
      onCreated(fresh.connection);
      showToast(tWizard("newLinkDone"), "success");
    } catch (error) {
      showToast(error instanceof Error && error.message ? error.message : t("errors.failed"), "error");
    } finally {
      setBusy(false);
    }
  }

  const footer = (
    <div className="modal-actions">
      {step === "device" ? (
        <button type="button" className="button-ghost" onClick={onClose}>
          {tWizard("cancel")}
        </button>
      ) : null}
      {step === "device" ? (
        <button type="submit" form={FORM_ID} className="button-primary" disabled={!nameValid || busy}>
          {tWizard("create")}
        </button>
      ) : (
        <button type="button" className="button-primary" onClick={onClose}>
          {tWizard("finish")}
        </button>
      )}
    </div>
  );

  return (
    <Modal open={open} title={t("entry")} onClose={onClose} size="wide" className="reminders-wizard" footer={footer}>
      {step === "device" ? (
        <form id={FORM_ID} className="reminders-wizard-body" onSubmit={create} noValidate>
          <div className="section-stack">
            <p className="muted">{tWizard("intro")}</p>
            <fieldset className="reminders-device-choice">
              <legend className="field-label">{tWizard("deviceLabel")}</legend>
              {DEVICES.map((item) => (
                <label key={item} className={`reminders-device${device === item ? " reminders-device-selected" : ""}`}>
                  <input type="radio" name="reminders-device" value={item} checked={device === item} onChange={() => chooseDevice(item)} />
                  <span className="reminders-device-text">
                    <span className="reminders-device-title">{tWizard(`device.${item}.title`)}</span>
                    <span className="field-help">{tWizard(`device.${item}.hint`)}</span>
                  </span>
                </label>
              ))}
            </fieldset>
            <label className="field-stack">
              <span className="field-label">{tWizard("nameLabel")}</span>
              <input
                value={name}
                maxLength={80}
                onChange={(event) => {
                  setName(event.target.value);
                  setNameTouched(true);
                }}
              />
              <span className="field-help">{tWizard("nameHelp")}</span>
            </label>
            <p className="field-help">{tWizard("defaults")}</p>
            <button
              type="button"
              className="button-ghost reminders-more-toggle"
              aria-expanded={moreOpen}
              aria-controls="reminders-more-options"
              onClick={() => setMoreOpen((value) => !value)}
            >
              {moreOpen ? tWizard("lessOptions") : tWizard("moreOptions")}
            </button>
            <div id="reminders-more-options" className="section-stack reminders-more" hidden={!moreOpen}>
              <label className="field-stack">
                <span className="field-label">{t("options.scope")}</span>
                <Select value={scope} onChange={(event) => setScope(event.target.value as "mine" | "all")}>
                  <option value="mine">{t("options.scopeMine")}</option>
                  <option value="all">{t("options.scopeAll")}</option>
                </Select>
              </label>
              <TagFilterField label={t("options.tags")} options={tagOptions} value={tags} onChange={setTags} preview={preview} previewKind="todos" />
              <label className="share-metadata-option">
                <input type="checkbox" role="switch" checked={allowComplete} onChange={(event) => setAllowComplete(event.target.checked)} />
                <span className="album-picker-switch-track" aria-hidden="true" />
                <span className="share-metadata-text">
                  <span>{t("options.allowComplete")}</span>
                  <span className="field-help">{t("options.allowCompleteHelp")}</span>
                </span>
              </label>
              {allowComplete && mfaActive ? <MfaWriteWarning scope={scope} onRestrict={() => setScope("mine")} /> : null}
            </div>
          </div>
        </form>
      ) : null}

      {step === "setup" && credentials && connection ? (
        <div className="reminders-wizard-body section-stack">
            <h3 ref={headingRef} tabIndex={-1} className="reminders-wizard-heading">
              {tWizard(`setupTitle.${device}`)}
            </h3>
            <DetectionStatus connection={connection} locale={locale} />
            {connection.write_state === "blocked" && allowComplete ? <StatusBanner tone="warning" message={t("writeState.blocked")} /> : null}
            {device !== "other" ? (
              <AppleProfile
                token={credentials.profile_token}
                origin={origin}
                device={device}
                onAppleMobile={onAppleMobile}
                busy={busy}
                onNewLink={() => void newLink()}
              />
            ) : null}
            <RemindersGuide device={device} />
            <ManualSetup credentials={credentials} connection={connection} device={device} openByDefault={device === "other"} />
        </div>
      ) : null}
    </Modal>
  );
}

/**
 * Hinweis (User-Entscheid 2026-11-29): Abhaken bleibt auch mit zweitem Faktor möglich, aber das
 * Gerätepasswort ersetzt dabei die Anmeldung mit zweitem Faktor. Empfehlung: Verbindung auf das
 * Nötige einschränken; «Empfohlene Einschränkung übernehmen» setzt «meine Pendenzen».
 */
export function MfaWriteWarning({ scope, onRestrict, disabled = false }: { scope: "mine" | "all"; onRestrict: () => void; disabled?: boolean }) {
  const t = useTranslations("connections.reminders.mfaWarning");
  return (
    <div className="reminders-mfa-warning">
      <StatusBanner tone="warning" message={t("message")} />
      {scope === "all" ? (
        <button type="button" className="button-secondary reminders-inline-action" disabled={disabled} onClick={onRestrict}>
          {t("restrict")}
        </button>
      ) : null}
    </div>
  );
}

function DetectionStatus({ connection, locale }: { connection: CalDavConnection; locale: string }) {
  const t = useTranslations("connections.reminders.wizard");
  if (connection.last_accessed_at) {
    return <StatusBanner tone="success" message={t("detected", { date: formatDateTime(connection.last_accessed_at, locale) })} />;
  }
  return (
    <p className="reminders-waiting" role="status" aria-live="polite">
      <span className="reminders-waiting-dot" aria-hidden="true" />
      {t("waiting")}
    </p>
  );
}

/**
 * Konfigurationsprofil: auf iPhone/iPad direkt laden (Safari bietet die Installation an), am
 * Computer den QR-Code mit der iPhone-Kamera scannen bzw. auf dem Mac herunterladen. Das Ticket
 * steht nur im Formular-Body (POST) bzw. im URL-Fragment des QR-Codes, nie in einer Query.
 */
function AppleProfile({
  token,
  origin,
  device,
  onAppleMobile,
  busy,
  onNewLink,
}: {
  token: string;
  origin: string;
  device: CalDavDevice;
  onAppleMobile: boolean;
  busy: boolean;
  onNewLink: () => void;
}) {
  const t = useTranslations("connections.reminders.wizard");
  const showQr = device === "iphone" && !onAppleMobile;
  return (
    <div className="reminders-profile">
      {showQr ? (
        <div className="reminders-qr">
          <TotpQrCode value={appleProfileUrl(origin, token)} size={168} alt={t("qrAlt")} />
          <div className="reminders-qr-text">
            <p className="reminders-qr-title">{t("qrTitle")}</p>
            <p className="field-help">{t("qrHelp")}</p>
          </div>
        </div>
      ) : (
        <ProfileButton token={token} label={device === "mac" ? t("downloadMac") : t("loadProfile")} />
      )}
      <p className="field-help">
        {t("profileOnce")}{" "}
        <button type="button" className="button-secondary button-ghost reminders-inline-action" disabled={busy} onClick={onNewLink}>
          {t("newLink")}
        </button>
      </p>
    </div>
  );
}

/** Echter Formular-POST (keine fetch-Anfrage): nur so installiert Safari das Profil. Das Backend
 * löst das Ticket ein und leitet per 303 auf einen kurzlebigen GET-Download um (Safari auf iOS lädt
 * Dateien aus POST-Antworten per GET nach). `onSubmit` läuft vor dem Absenden. */
export function ProfileButton({ token, label, onSubmit }: { token: string; label: string; onSubmit?: () => void }) {
  return (
    <form method="post" action={CALDAV_API.profile} className="reminders-profile-form" onSubmit={onSubmit}>
      <input type="hidden" name="token" value={token} />
      <button type="submit" className="button-primary">
        {label}
      </button>
    </form>
  );
}

function ManualSetup({
  credentials,
  connection,
  device,
  openByDefault,
}: {
  credentials: CalDavCredentials;
  connection: CalDavConnection;
  device: CalDavDevice;
  openByDefault: boolean;
}) {
  const t = useTranslations("connections.reminders.manual");
  const [open, setOpen] = useState(openByDefault);
  return (
    <div className="reminders-manual">
      <button type="button" className="button-ghost reminders-more-toggle" aria-expanded={open} aria-controls="reminders-manual-fields" onClick={() => setOpen((value) => !value)}>
        {open ? t("hide") : t("show")}
      </button>
      <div id="reminders-manual-fields" className="section-stack" hidden={!open}>
        <p className="field-help">{t(`intro.${device}`)}</p>
        <div className="field-stack">
          <span className="field-label">{t("server")}</span>
          <CopyField label={t("server")} value={device === "other" ? connection.server_url : connection.principal_url} />
        </div>
        <div className="field-stack">
          <span className="field-label">{t("username")}</span>
          <CopyField label={t("username")} value={connection.username} />
        </div>
        <div className="field-stack">
          <span className="field-label">{t("password")}</span>
          <CopyField label={t("password")} value={credentials.password} />
          <span className="field-help">{t("passwordHelp")}</span>
        </div>
        {device === "other" ? (
          <div className="field-stack">
            <span className="field-label">{t("listUrl")}</span>
            <CopyField label={t("listUrl")} value={connection.list_url} />
            <span className="field-help">{t("listUrlHelp")}</span>
          </div>
        ) : null}
        <p className="field-help reminders-fineprint">{t("fineprint")}</p>
      </div>
    </div>
  );
}
