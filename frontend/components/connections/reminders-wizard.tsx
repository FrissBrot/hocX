"use client";

import { FormEvent, useCallback, useEffect, useId, useRef, useState } from "react";
import { useLocale, useTranslations } from "next-intl";

import { RemindersGuide } from "@/components/connections/setup-guides";
import { TagFilterField } from "@/components/connections/tag-filter-field";
import { ProfileIcon, type ProfileIconName } from "@/components/profile/profile-icons";
import { TotpQrCode } from "@/components/security/totp-qr-code";
import { CopyField } from "@/components/ui/copy-field";
import { Modal } from "@/components/ui/modal";
import { StatusBanner } from "@/components/ui/status-banner";
import { useToast } from "@/contexts/toast-context";
import {
  CALDAV_API,
  appleProfileUrl,
  createCalDavConnection,
  detectDevice,
  fetchCalDavConnection,
  fetchedSinceSecret,
  isAppleMobile,
  previewCalDav,
  previewCalDavEvents,
  resetCalDavPassword,
  type CalDavConnection,
  type CalDavCredentials,
  type CalDavDevice,
  type CalDavWritePolicy,
} from "@/lib/caldav";
import { formatDateTime } from "@/lib/utils/format";

const FORM_ID = "reminders-wizard-form";
const POLL_MS = 4000;
const DEVICES: CalDavDevice[] = ["iphone", "mac", "other"];
const DEVICE_ICONS: Record<CalDavDevice, ProfileIconName> = { iphone: "phone", mac: "laptop", other: "android" };
const NAME_MAX = 80;
const STEPS = ["device", "content", "options", "setup"] as const;
type Step = (typeof STEPS)[number] | "done";

function validName(value: string): boolean {
  const length = value.trim().length;
  return length !== 0 && length <= NAME_MAX;
}

/**
 * Assistent «Termine und Pendenzen auf dem Gerät» (1.10, Entscheid User 2026-11-30: ein Gerät = ein
 * Konto mit zwei Sammlungen; 1.11 nach dem Design «hocX Profil Mobile»):
 * 1. Gerät wählen (dieses Gerät vorgewählt, Name vorgeschlagen); «Weitere Möglichkeiten»: Abo-Link.
 * 2. Was erscheinen soll: Termine und/oder Pendenzen als Karten, mit der Anzahl, die zurzeit passt.
 * 3. Optionen mit guten Standards (Termine: Tags, Ferien & Feiertage; Pendenzen: Umfang, Tags,
 *    Abhaken - gesperrt mit Schloss, wenn der Verein es nicht erlaubt oder die Person nicht darf).
 * 4. Einrichten - Apple: Konfigurationsprofil (auf dem iPhone direkt, am Computer per QR-Code),
 *    «Andere» bzw. als Rückfall Server/Benutzer/Passwort zum Kopieren; bebilderte Anleitung je
 *    Gerät; «Verbindung erkannt», sobald das Gerät zum ersten Mal abruft.
 * 5. Fertig: was jetzt wo erscheint (nach dem ersten Abruf).
 */
export function RemindersWizard({
  open,
  tenantName,
  tagOptions,
  eventTagOptions = [],
  mfaActive = false,
  writePolicy = null,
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
  /** Abhaken erlaubt / vom Verein gesperrt / ohne Berechtigung (null = unbekannt, Schalter wie bisher) */
  writePolicy?: CalDavWritePolicy | null;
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
  const [thisDevice, setThisDevice] = useState<CalDavDevice | null>(null);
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
  const [counts, setCounts] = useState<{ events: number | null; todos: number | null }>({ events: null, todos: null });
  const [origin, setOrigin] = useState("");
  const headingRef = useRef<HTMLHeadingElement | null>(null);
  const stepChanged = useRef(false);
  const baseId = useId();
  const writeLocked = writePolicy === "blocked" || writePolicy === "no_permission";

  // Vorauswahl nach dem Gerät, auf dem die Seite läuft (erst im Browser bekannt)
  useEffect(() => {
    if (!open) return;
    const detected = detectDevice(navigator.userAgent, navigator.maxTouchPoints);
    setOrigin(window.location.origin);
    setOnAppleMobile(isAppleMobile(navigator.userAgent, navigator.maxTouchPoints));
    stepChanged.current = false;
    setStep("device");
    setDevice(detected);
    setThisDevice(detected);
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

  function goTo(next: Step) {
    stepChanged.current = true;
    setStep(next);
  }

  // Fokus beim Schrittwechsel auf die Überschrift des Schritts (Tastatur, Screenreader). Beim Öffnen
  // legt Modal den Fokus selbst in den Dialog.
  useEffect(() => {
    if (stepChanged.current) headingRef.current?.focus();
  }, [step]);

  // Schritt 2: wie viel mit den Standards zurzeit passt (nur Anzeige, ohne Antwort einfach ohne Zahl)
  useEffect(() => {
    if (!open || step !== "content") return;
    let cancelled = false;
    void Promise.all([
      previewCalDavEvents([], false).then((result) => result.count).catch(() => null),
      previewCalDav("mine", []).then((result) => result.count).catch(() => null),
    ]).then(([events, todos]) => {
      if (!cancelled) setCounts({ events, todos });
    });
    return () => {
      cancelled = true;
    };
  }, [open, step]);

  // «Verbindung erkannt»: nachsehen, bis das Gerät mit dem aktuellen Passwort abgerufen hat
  const connectionId = connection?.id ?? null;
  const detected = connection ? fetchedSinceSecret(connection) : false;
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
        allow_complete: includeTodos && allowComplete && !writeLocked,
        include_events: includeEvents,
        include_todos: includeTodos,
        event_list_name: t("eventListName", { tenant: tenantName }),
        event_filter_tags: includeEvents ? eventTags : [],
        include_holidays: includeEvents && includeHolidays,
      });
      setCredentials(created);
      setConnection(created.connection);
      onCreated(created.connection);
      goTo("setup");
    } catch (error) {
      showToast(error instanceof Error && error.message ? error.message : t("errors.failed"), "error");
    } finally {
      setBusy(false);
    }
  }

  function submit(event: FormEvent) {
    event.preventDefault();
    if (step === "device" && nameValid) goTo("content");
    else if (step === "content" && contentValid) goTo("options");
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
    <div className="modal-actions reminders-wizard-actions">
      {step === "device" ? (
        <button type="button" className="button-ghost" onClick={onClose}>
          {tWizard("cancel")}
        </button>
      ) : null}
      {back ? (
        <button type="button" className="button-ghost" onClick={() => goTo(back)}>
          {tWizard("back")}
        </button>
      ) : null}
      {step === "device" || step === "content" || step === "options" ? (
        <button type="submit" form={FORM_ID} className="button-primary" disabled={nextDisabled}>
          {step === "options" ? tWizard("setUp") : tWizard("create")}
        </button>
      ) : step === "setup" ? (
        detected ? (
          <button type="button" className="button-primary" onClick={() => goTo("done")}>
            {tWizard("create")}
          </button>
        ) : (
          <button type="button" className="button-secondary" onClick={onClose}>
            {tWizard("finishLater")}
          </button>
        )
      ) : (
        <button type="button" className="button-primary" onClick={onClose}>
          {tWizard("finish")}
        </button>
      )}
    </div>
  );

  const stepIndex = step === "done" ? STEPS.length - 1 : STEPS.indexOf(step);
  const deviceHeadingId = `${baseId}-device`;
  return (
    <Modal open={open} title={t("entry")} onClose={onClose} size="wide" className="reminders-wizard" footer={footer}>
      {step !== "done" ? <WizardProgress step={stepIndex + 1} total={STEPS.length} label={tWizard("stepOf", { step: stepIndex + 1, total: STEPS.length })} /> : null}
      {step === "device" || step === "content" || step === "options" ? (
        <form id={FORM_ID} className="reminders-wizard-body" onSubmit={submit} noValidate>
          {step === "device" ? (
            <div className="section-stack">
              <div className="reminders-step-head">
                <h3 id={deviceHeadingId} ref={headingRef} tabIndex={-1} className="reminders-wizard-heading">
                  {tWizard("deviceLabel")}
                </h3>
                <p className="muted">{tWizard("deviceIntro")}</p>
              </div>
              <fieldset className="reminders-device-choice" aria-labelledby={deviceHeadingId}>
                {DEVICES.map((item) => (
                  <label key={item} className={`reminders-choice-card${device === item ? " reminders-choice-card-selected" : ""}`}>
                    <input type="radio" className="visually-hidden" name="reminders-device" value={item} checked={device === item} onChange={() => chooseDevice(item)} />
                    <span className="reminders-choice-icon" aria-hidden="true">
                      <ProfileIcon name={DEVICE_ICONS[item]} size={20} />
                    </span>
                    <span className="reminders-choice-text">
                      <span className="reminders-choice-title">
                        {tWizard(`device.${item}.title`)}
                        {thisDevice === item ? <span className="reminders-choice-badge">{tWizard("thisDevice")}</span> : null}
                      </span>
                      <span className="field-help">{tWizard(`device.${item}.hint`)}</span>
                    </span>
                    <span className="reminders-choice-mark reminders-choice-mark-radio" aria-hidden="true" />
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
              <WizardCallout tone="info" icon="info">
                {tWizard("defaultsShort")}
              </WizardCallout>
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
              <div className="reminders-step-head">
                <h3 ref={headingRef} tabIndex={-1} className="reminders-wizard-heading">
                  {tWizard("contentTitle")}
                </h3>
                <p className="muted">{tWizard("contentText")}</p>
              </div>
              <fieldset className="reminders-content-choice">
                <legend className="visually-hidden">{tWizard("contentLabel")}</legend>
                <ChoiceCard checked={includeEvents} onChange={setIncludeEvents} icon="calendar" title={tWizard("content.events.title")} hint={tWizard("content.events.hint")} />
                <ChoiceCard checked={includeTodos} onChange={setIncludeTodos} icon="check" title={tWizard("content.todos.title")} hint={tWizard("content.todos.hint")} />
              </fieldset>
              <p className={contentValid ? "field-help reminders-count" : "field-help reminders-count reminders-count-warning"} role="status" aria-live="polite">
                {contentValid ? contentCount(tWizard, includeEvents ? counts.events : null, includeTodos ? counts.todos : null) : tWizard("contentRequired")}
              </p>
            </div>
          ) : null}

          {step === "options" ? (
            <div className="section-stack">
              <div className="reminders-step-head">
                <h3 ref={headingRef} tabIndex={-1} className="reminders-wizard-heading">
                  {tWizard("optionsTitle")}
                </h3>
                <p className="muted">{tWizard("optionsText")}</p>
              </div>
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
                  <fieldset className="reminders-radio-list">
                    <legend className="field-label">{t("options.scope")}</legend>
                    {(["mine", "all"] as const).map((value) => (
                      <label key={value} className={`reminders-radio-row${scope === value ? " reminders-radio-row-selected" : ""}`}>
                        <input type="radio" name="reminders-scope" value={value} checked={scope === value} onChange={() => setScope(value)} />
                        <span className="reminders-radio-text">
                          <span>{value === "mine" ? t("options.scopeMine") : t("options.scopeAll")}</span>
                          {value === "mine" ? <span className="field-help">{t("options.scopeMineHint")}</span> : null}
                        </span>
                      </label>
                    ))}
                  </fieldset>
                  <TagFilterField label={t("options.tags")} options={tagOptions} value={tags} onChange={setTags} preview={preview} previewKind="todos" />
                  {writeLocked ? (
                    <LockedOption label={t("options.allowCompleteLocked")} reason={tWizard(`locked.${writePolicy}`)} badge={tWizard("locked.badge")} />
                  ) : (
                    <WizardSwitch checked={allowComplete} onChange={setAllowComplete} label={t("options.allowComplete")} help={t("options.allowCompleteHelp")} />
                  )}
                  {allowComplete && !writeLocked && mfaActive ? <MfaWriteWarning scope={scope} onRestrict={() => setScope("mine")} /> : null}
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
          <DetectionStatus connection={connection} detected={detected} locale={locale} />
          {connection.write_state === "blocked" && connection.allow_complete && includeTodos ? <StatusBanner tone="warning" message={t("writeState.blocked")} /> : null}
          {device !== "other" ? (
            <AppleProfile token={credentials.profile_token} origin={origin} device={device} onAppleMobile={onAppleMobile} />
          ) : null}
          <div className="reminders-guide-block">
            <p className="field-label">{tWizard("guideTitle")}</p>
            <RemindersGuide device={device} />
          </div>
          <p className="field-help reminders-password-note">{tWizard("passwordNote")}</p>
          {device !== "other" ? (
            <button type="button" className="reminders-link-row" disabled={busy} onClick={() => void newLink()}>
              <span className="reminders-link-row-icon" aria-hidden="true">
                <ProfileIcon name="refresh" size={18} />
              </span>
              <span className="reminders-link-row-text">
                <span>{tWizard("newLink")}</span>
                <span className="field-help">{tWizard("newLinkHint")}</span>
              </span>
            </button>
          ) : null}
          <ManualSetup credentials={credentials} connection={connection} device={device} openByDefault={device === "other"} />
        </div>
      ) : null}

      {step === "done" && connection ? (
        <div className="reminders-wizard-body section-stack">
          <div className="reminders-step-head">
            <span className="reminders-kicker">{tWizard("doneKicker")}</span>
            <h3 ref={headingRef} tabIndex={-1} className="reminders-wizard-heading reminders-wizard-heading-large">
              {tWizard("doneTitle")}
            </h3>
            {connection.last_accessed_at ? (
              <p className="muted">{tWizard("doneText", { date: formatDateTime(connection.last_accessed_at, locale) })}</p>
            ) : null}
          </div>
          <div className="reminders-summary">
            <p className="field-label">{tWizard("doneListTitle")}</p>
            <ul className="reminders-summary-list">
              {connection.include_events ? (
                <li>
                  <ProfileIcon name="calendar" size={18} />
                  <span className="reminders-summary-text">
                    <strong>{tWizard("content.events.title")}</strong>
                    <span className="field-help">{connection.event_list_name ?? t("eventListName", { tenant: tenantName })}</span>
                  </span>
                </li>
              ) : null}
              {connection.include_todos ? (
                <li>
                  <ProfileIcon name="check" size={18} />
                  <span className="reminders-summary-text">
                    <strong>{tWizard("content.todos.title")}</strong>
                    <span className="field-help">{connection.list_name}</span>
                  </span>
                </li>
              ) : null}
            </ul>
          </div>
          <WizardCallout tone="neutral" icon="info">
            {connection.include_todos && connection.write_state === "on" ? tWizard("doneWrite") : tWizard("doneReadOnly")}
          </WizardCallout>
          <p className="field-help reminders-done-find">{tWizard("doneFind")}</p>
        </div>
      ) : null}
    </Modal>
  );
}

/** «Zurzeit passen 28 Termine und 12 Pendenzen.» - ohne Zahl (noch nicht geladen) nichts. */
function contentCount(t: ReturnType<typeof useTranslations>, events: number | null, todos: number | null): string {
  if (events !== null && todos !== null) return t("countBoth", { events, todos });
  if (events !== null) return t("countEvents", { events });
  if (todos !== null) return t("countTodos", { todos });
  return "";
}

export function WizardProgress({ step, total, label }: { step: number; total: number; label: string }) {
  return (
    <div className="reminders-progress">
      <span className="field-help reminders-wizard-step" aria-hidden="true">
        {label}
      </span>
      <span className="reminders-progress-bar" role="progressbar" aria-label={label} aria-valuemin={1} aria-valuemax={total} aria-valuenow={step}>
        <span className="reminders-progress-fill" style={{ width: `${Math.round((step / total) * 100)}%` }} />
      </span>
    </div>
  );
}

function WizardCallout({ tone, icon, children }: { tone: "info" | "neutral" | "success"; icon: ProfileIconName; children: React.ReactNode }) {
  return (
    <div className={`reminders-callout reminders-callout-${tone}`}>
      <ProfileIcon name={icon} size={18} className="reminders-callout-icon" />
      <span>{children}</span>
    </div>
  );
}

/** Karte mit Kästchen (Schritt 2): echte Checkbox, unsichtbar, die Karte zeigt den Zustand. */
function ChoiceCard({ checked, onChange, icon, title, hint }: { checked: boolean; onChange: (value: boolean) => void; icon: ProfileIconName; title: string; hint: string }) {
  return (
    <label className={`reminders-choice-card${checked ? " reminders-choice-card-selected" : ""}`}>
      <input type="checkbox" className="visually-hidden" checked={checked} onChange={(event) => onChange(event.target.checked)} />
      <span className="reminders-choice-icon" aria-hidden="true">
        <ProfileIcon name={icon} size={20} />
      </span>
      <span className="reminders-choice-text">
        <span className="reminders-choice-title">{title}</span>
        <span className="field-help">{hint}</span>
      </span>
      <span className="reminders-choice-mark" aria-hidden="true">
        {checked ? <ProfileIcon name="check" size={14} /> : null}
      </span>
    </label>
  );
}

/** Option, die nicht geändert werden kann (Vereinssperre, fehlende Berechtigung): mit Schloss und Grund. */
export function LockedOption({ label, reason, badge }: { label: string; reason: string; badge: string }) {
  return (
    <div className="reminders-locked">
      <span className="reminders-locked-text">
        <span>{label}</span>
        <span className="field-help">{reason}</span>
      </span>
      <span className="reminders-locked-badge">
        <ProfileIcon name="lock" size={13} />
        {badge}
      </span>
    </div>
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

function DetectionStatus({ connection, detected, locale }: { connection: CalDavConnection; detected: boolean; locale: string }) {
  const t = useTranslations("connections.reminders.wizard");
  if (detected && connection.last_accessed_at) {
    return (
      <div className="reminders-callout reminders-callout-success" role="status">
        <ProfileIcon name="ok" size={18} className="reminders-callout-icon" />
        <span>{t("detected", { date: formatDateTime(connection.last_accessed_at, locale) })}</span>
      </div>
    );
  }
  return (
    <p className="reminders-callout reminders-callout-info reminders-waiting" role="status" aria-live="polite">
      <span className="reminders-waiting-dot" aria-hidden="true" />
      <span>{t("waiting")}</span>
    </p>
  );
}

/**
 * Konfigurationsprofil: auf iPhone/iPad direkt laden (Safari bietet die Installation an), am
 * Computer den QR-Code mit der iPhone-Kamera scannen bzw. auf dem Mac herunterladen. Das Ticket
 * steht nur im Formular-Body (POST) bzw. im URL-Fragment des QR-Codes, nie in einer Query.
 */
function AppleProfile({ token, origin, device, onAppleMobile }: { token: string; origin: string; device: CalDavDevice; onAppleMobile: boolean }) {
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
      <p className="field-help reminders-profile-once">{t("profileOnce")}</p>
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
        <ProfileIcon name="download" size={18} />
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
