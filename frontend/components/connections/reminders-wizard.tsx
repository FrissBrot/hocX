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
  previewCalDavEvents,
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
const STEPS = ["device", "content", "options", "setup"] as const;
type Step = (typeof STEPS)[number];

function validName(value: string): boolean {
  const length = value.trim().length;
  return length !== 0 && length <= NAME_MAX;
}

/**
 * Assistent «Termine und Pendenzen auf dem Gerät» (1.10, Entscheid User 2026-11-30: ein Gerät = ein
 * Konto mit zwei Sammlungen):
 * 1. Gerät wählen (Name vorgeschlagen); «Weitere Möglichkeiten»: Abo-Link für Google/Outlook.
 * 2. Was erscheinen soll: Termine und/oder Pendenzen (beide vorausgewählt, mindestens eines).
 * 3. Optionen mit guten Standards (Termine: Tags, Ferien & Feiertage; Pendenzen: Umfang, Tags,
 *    Abhaken) - ohne Änderung einfach «Einrichten».
 * 4. Einrichten - Apple: Konfigurationsprofil (auf dem iPhone direkt, am Computer per QR-Code),
 *    «Andere» bzw. als Rückfall Server/Benutzer/Passwort zum Kopieren; bebilderte Anleitung je
 *    Gerät; «Verbindung erkannt», sobald das Gerät zum ersten Mal abruft.
 */
export function RemindersWizard({
  open,
  tenantName,
  tagOptions,
  eventTagOptions = [],
  mfaActive = false,
  resume = null,
  onClose,
  onCreated,
  onUseSubscription,
}: {
  open: boolean;
  tenantName: string;
  /** Tag-Vorschläge der Pendenzen */
  tagOptions: string[];
  /** Tag-Vorschläge der Termine */
  eventTagOptions?: string[];
  /** Konto nutzt einen zweiten Faktor bzw. der Verein verlangt ihn: Hinweis, wenn Abhaken an ist */
  mfaActive?: boolean;
  /** Neues Passwort einer bestehenden Verbindung: direkt beim Einrichten beginnen */
  resume?: CalDavCredentials | null;
  onClose: () => void;
  onCreated: (connection: CalDavConnection) => void;
  /** «Weitere Möglichkeiten»: zum Abo-Link (Google Kalender, Outlook) wechseln */
  onUseSubscription?: () => void;
}) {
  const t = useTranslations("connections.reminders");
  const tWizard = useTranslations("connections.reminders.wizard");
  const locale = useLocale();
  const showToast = useToast();
  const [step, setStep] = useState<Step>("device");
  const [device, setDevice] = useState<CalDavDevice>("iphone");
  const [onAppleMobile, setOnAppleMobile] = useState(false);
  const [name, setName] = useState("");
  const [nameTouched, setNameTouched] = useState(false);
  const [includeEvents, setIncludeEvents] = useState(true);
  const [includeTodos, setIncludeTodos] = useState(true);
  const [scope, setScope] = useState<"mine" | "all">("mine");
  const [tags, setTags] = useState<string[]>([]);
  const [eventTags, setEventTags] = useState<string[]>([]);
  const [includeHolidays, setIncludeHolidays] = useState(false);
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
    setIncludeEvents(true);
    setIncludeTodos(true);
    setScope("mine");
    setTags([]);
    setEventTags([]);
    setIncludeHolidays(false);
    setAllowComplete(false);
    setCredentials(resume);
    setConnection(resume?.connection ?? null);
    if (resume) {
      setName(resume.connection.name);
      setIncludeEvents(resume.connection.include_events);
      setIncludeTodos(resume.connection.include_todos);
      setStep("setup");
    }
    // eslint-disable-next-line react-hooks/exhaustive-deps -- nur beim Öffnen vorbelegen, nicht bei jeder neuen t-Funktion
  }, [open, resume]);

  function chooseDevice(next: CalDavDevice) {
    setDevice(next);
    if (!nameTouched) setName(tWizard(`defaultName.${next}`));
  }

  // Fokus beim Schrittwechsel auf die Überschrift des Schritts (Tastatur, Screenreader)
  useEffect(() => {
    if (step !== "device") headingRef.current?.focus();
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
  const eventPreview = useCallback(
    (selected: string[]) => previewCalDavEvents(selected, includeHolidays).then((result) => result.count),
    [includeHolidays],
  );

  const nameValid = validName(name);
  const contentValid = includeEvents || includeTodos;

  async function create() {
    if (!nameValid || !contentValid || busy) return;
    setBusy(true);
    try {
      const created = await createCalDavConnection({
        name: name.trim(),
        list_name: t("listName", { tenant: tenantName }),
        todo_scope: scope,
        filter_tags: includeTodos ? tags : [],
        allow_complete: includeTodos && allowComplete,
        include_events: includeEvents,
        include_todos: includeTodos,
        event_list_name: t("eventListName", { tenant: tenantName }),
        event_filter_tags: includeEvents ? eventTags : [],
        include_holidays: includeEvents && includeHolidays,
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

  function submit(event: FormEvent) {
    event.preventDefault();
    if (step === "device" && nameValid) setStep("content");
    else if (step === "content" && contentValid) setStep("options");
    else if (step === "options") void create();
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

  const back = step === "content" ? "device" : step === "options" ? "content" : null;
  const nextDisabled = busy || (step === "device" && !nameValid) || (step === "content" && !contentValid);
  const footer = (
    <div className="modal-actions">
      {step === "device" ? (
        <button type="button" className="button-ghost" onClick={onClose}>
          {tWizard("cancel")}
        </button>
      ) : null}
      {back ? (
        <button type="button" className="button-ghost" onClick={() => setStep(back)}>
          {tWizard("back")}
        </button>
      ) : null}
      {step !== "setup" ? (
        <button type="submit" form={FORM_ID} className="button-primary" disabled={nextDisabled}>
          {step === "options" ? tWizard("setUp") : tWizard("create")}
        </button>
      ) : (
        <button type="button" className="button-primary" onClick={onClose}>
          {tWizard("finish")}
        </button>
      )}
    </div>
  );

  const stepIndex = STEPS.indexOf(step);
  return (
    <Modal open={open} title={t("entry")} onClose={onClose} size="wide" className="reminders-wizard" footer={footer}>
      {step !== "setup" ? (
        <form id={FORM_ID} className="reminders-wizard-body" onSubmit={submit} noValidate>
          <p className="field-help reminders-wizard-step">{tWizard("stepOf", { step: stepIndex + 1, total: STEPS.length })}</p>
          {step === "device" ? (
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
              {onUseSubscription ? (
                <div className="reminders-more-ways">
                  <p className="field-label">{tWizard("moreWays.title")}</p>
                  <p className="field-help">{tWizard("moreWays.text")}</p>
                  <button type="button" className="button-secondary reminders-inline-action" onClick={onUseSubscription}>
                    {tWizard("moreWays.action")}
                  </button>
                </div>
              ) : null}
            </div>
          ) : null}

          {step === "content" ? (
            <div className="section-stack">
              <h3 ref={headingRef} tabIndex={-1} className="reminders-wizard-heading">
                {tWizard("contentTitle")}
              </h3>
              <fieldset className="share-metadata-fieldset reminders-content-choice">
                <legend className="field-label">{tWizard("contentLabel")}</legend>
                <WizardSwitch checked={includeEvents} onChange={setIncludeEvents} label={tWizard("content.events.title")} help={tWizard("content.events.hint")} />
                <WizardSwitch checked={includeTodos} onChange={setIncludeTodos} label={tWizard("content.todos.title")} help={tWizard("content.todos.hint")} />
              </fieldset>
              {!contentValid ? <StatusBanner tone="warning" message={tWizard("contentRequired")} /> : null}
            </div>
          ) : null}

          {step === "options" ? (
            <div className="section-stack">
              <h3 ref={headingRef} tabIndex={-1} className="reminders-wizard-heading">
                {tWizard("optionsTitle")}
              </h3>
              <p className="field-help">{tWizard("defaults")}</p>
              {includeEvents ? (
                <fieldset className="share-metadata-fieldset reminders-options-group">
                  <legend className="field-label">{t("options.eventsTitle")}</legend>
                  <TagFilterField label={t("options.eventTags")} options={eventTagOptions} value={eventTags} onChange={setEventTags} preview={eventPreview} previewKind="events" />
                  <WizardSwitch checked={includeHolidays} onChange={setIncludeHolidays} label={t("options.includeHolidays")} help={t("options.includeHolidaysHelp")} />
                  <p className="field-help">{t("options.eventsReadOnly")}</p>
                </fieldset>
              ) : null}
              {includeTodos ? (
                <fieldset className="share-metadata-fieldset reminders-options-group">
                  <legend className="field-label">{t("options.todosTitle")}</legend>
                  <label className="field-stack">
                    <span className="field-label">{t("options.scope")}</span>
                    <Select value={scope} onChange={(event) => setScope(event.target.value as "mine" | "all")}>
                      <option value="mine">{t("options.scopeMine")}</option>
                      <option value="all">{t("options.scopeAll")}</option>
                    </Select>
                  </label>
                  <TagFilterField label={t("options.tags")} options={tagOptions} value={tags} onChange={setTags} preview={preview} previewKind="todos" />
                  <WizardSwitch checked={allowComplete} onChange={setAllowComplete} label={t("options.allowComplete")} help={t("options.allowCompleteHelp")} />
                  {allowComplete && mfaActive ? <MfaWriteWarning scope={scope} onRestrict={() => setScope("mine")} /> : null}
                </fieldset>
              ) : null}
            </div>
          ) : null}
        </form>
      ) : null}

      {step === "setup" && credentials && connection ? (
        <div className="reminders-wizard-body section-stack">
          <h3 ref={headingRef} tabIndex={-1} className="reminders-wizard-heading">
            {tWizard(`setupTitle.${device}`)}
          </h3>
          <DetectionStatus connection={connection} locale={locale} />
          {connection.write_state === "blocked" && allowComplete && includeTodos ? <StatusBanner tone="warning" message={t("writeState.blocked")} /> : null}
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
          <p className="field-help reminders-password-note">{tWizard("passwordNote")}</p>
          <RemindersGuide device={device} />
          <ManualSetup credentials={credentials} connection={connection} device={device} openByDefault={device === "other"} />
        </div>
      ) : null}
    </Modal>
  );
}

function WizardSwitch({ checked, onChange, label, help }: { checked: boolean; onChange: (value: boolean) => void; label: string; help?: string }) {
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
        {device === "other" && connection.events_url ? (
          <div className="field-stack">
            <span className="field-label">{t("eventsUrl")}</span>
            <CopyField label={t("eventsUrl")} value={connection.events_url} />
          </div>
        ) : null}
        {device === "other" && connection.include_todos ? (
          <div className="field-stack">
            <span className="field-label">{t("listUrl")}</span>
            <CopyField label={t("listUrl")} value={connection.list_url} />
          </div>
        ) : null}
        {device === "other" ? <span className="field-help">{t("listUrlHelp")}</span> : null}
        <p className="field-help reminders-fineprint">{t("fineprint")}</p>
      </div>
    </div>
  );
}
