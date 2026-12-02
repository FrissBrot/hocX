"use client";

import { type RefObject, useEffect, useRef, useState } from "react";
import { useTranslations } from "next-intl";

import { WizardProgress } from "@/components/connections/reminders-wizard";
import { PmCallout, PmCustomRow, PmGroup, PmHeader } from "@/components/profile/profile-mobile-ui";
import { CopyField } from "@/components/ui/copy-field";
import { SegmentedControl } from "@/components/ui/segmented-control";
import { useToast } from "@/contexts/toast-context";
import { browserApiFetch } from "@/lib/api/client";
import { detectDevice } from "@/lib/caldav";
import { appleSubscribeUrl, calendarFeedUrl, googleSubscribeUrl, outlookSubscribeUrl } from "@/lib/calendar-feeds";
import type { CalendarFeed, CalendarFeedKind } from "@/types/api";

type Service = "apple" | "google" | "outlook";
const SERVICES: Service[] = ["apple", "google", "outlook"];

type Options = { todo_scope: "mine" | "all"; include_completed: boolean; hide_details: boolean; include_holidays: boolean };

/**
 * Kalender-Abo auf dem Smartphone als Assistent in zwei Schritten (Design «hocX Profil Mobile»,
 * Bildschirme 16/17): 1. Inhalt (Termine/Pendenzen) und Optionen mit Datenschutz-Standard «nur Titel
 * und Datum», «Abo erstellen»; 2. Kalender-App wählen, ein Knopf öffnet sie direkt, die drei Schritte
 * des Dienstes und die geheime Abo-Adresse zum Kopieren. Gleiche Endpunkte wie am Computer
 * (PUT /api/calendar-feeds/<art>); eine bestehende Art wird mit den neuen Optionen ersetzt.
 */
export function CalendarSubscribeMobile({
  kinds,
  feeds,
  tenantName,
  headingRef,
  onBack,
  onFeedsChange,
  onDone,
}: {
  kinds: CalendarFeedKind[];
  feeds: CalendarFeed[];
  tenantName: string;
  headingRef: RefObject<HTMLHeadingElement | null>;
  onBack: () => void;
  onFeedsChange: (feeds: CalendarFeed[]) => void;
  onDone: () => void;
}) {
  const t = useTranslations("connections");
  const tm = useTranslations("connections.mobile");
  const showToast = useToast();
  const [step, setStep] = useState<1 | 2>(1);
  const [selected, setSelected] = useState<Record<CalendarFeedKind, boolean>>({ events: kinds.includes("events"), todos: kinds.includes("todos") });
  const [options, setOptions] = useState<Options>({ todo_scope: "mine", include_completed: false, hide_details: true, include_holidays: false });
  const [created, setCreated] = useState<CalendarFeed[]>([]);
  const [service, setService] = useState<Service>("google");
  const [origin, setOrigin] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);
  const stepChanged = useRef(false);

  useEffect(() => {
    setOrigin(window.location.origin);
    // Apple-Geräte abonnieren am einfachsten in Apple Kalender, alle anderen über Google
    setService(detectDevice(navigator.userAgent, navigator.maxTouchPoints) === "other" ? "google" : "apple");
  }, []);

  useEffect(() => {
    if (stepChanged.current) {
      window.scrollTo({ top: 0 });
      headingRef.current?.focus();
    }
  }, [step, headingRef]);

  const chosen = kinds.filter((kind) => selected[kind]);
  const patch = (next: Partial<Options>) => setOptions((current) => ({ ...current, ...next }));

  async function create() {
    if (chosen.length === 0 || busy) return;
    setBusy(true);
    try {
      const saved: CalendarFeed[] = [];
      for (const kind of chosen) {
        const existing = feeds.find((feed) => feed.kind === kind);
        saved.push(
          await browserApiFetch<CalendarFeed>(`/api/calendar-feeds/${kind}`, {
            method: "PUT",
            body: JSON.stringify({ calendar_name: t(`${kind}.calendarName`, { tenant: tenantName }), filter_tags: existing?.filter_tags ?? [], ...options }),
          }),
        );
      }
      onFeedsChange([...feeds.filter((feed) => !chosen.includes(feed.kind)), ...saved]);
      setCreated(saved);
      showToast(t("toasts.enabled"), "success");
      stepChanged.current = true;
      setStep(2);
    } catch (error) {
      showToast(error instanceof Error && error.message ? error.message : t("toasts.failed"), "error");
    } finally {
      setBusy(false);
    }
  }

  function openUrl(feed: CalendarFeed): string {
    if (!origin) return "#";
    if (service === "apple") return appleSubscribeUrl(feed.path, origin);
    if (service === "google") return googleSubscribeUrl(feed.path, origin);
    return outlookSubscribeUrl(feed.path, origin, feed.calendar_name);
  }

  if (step === 1) {
    return (
      <>
        <PmHeader backLabel={tm("back")} onBack={onBack} title={tm("calendarTitle")} text={tm("calStep1Text")} headingRef={headingRef} />
        <div className="pm-body">
          <WizardProgress step={1} total={2} label={t("reminders.wizard.stepOf", { step: 1, total: 2 })} />
          <PmGroup label={tm("calContent")} className="pm-switch-group" foot={chosen.length === 0 ? t("reminders.wizard.contentRequired") : undefined}>
            {kinds.map((kind) => (
              <PmCustomRow key={kind}>
                <Switch
                  checked={selected[kind]}
                  onChange={(value) => setSelected((current) => ({ ...current, [kind]: value }))}
                  label={t(`${kind}.title`)}
                  help={kind === "events" ? tm("calEventsSub", { tenant: tenantName }) : tm("calTodosSub")}
                />
              </PmCustomRow>
            ))}
          </PmGroup>
          <PmGroup label={tm("calOptions")} className="pm-switch-group">
            {selected.todos ? (
              <PmCustomRow>
                <fieldset className="pm-radio-group">
                  <legend className="visually-hidden">{t("options.scope")}</legend>
                  {(["mine", "all"] as const).map((value) => (
                    <label key={value} className="pm-radio-row">
                      <input type="radio" name="pm-calendar-scope" checked={options.todo_scope === value} onChange={() => patch({ todo_scope: value })} />
                      <span>{value === "mine" ? t("options.scopeMine") : t("options.scopeAll")}</span>
                    </label>
                  ))}
                </fieldset>
              </PmCustomRow>
            ) : null}
            {selected.todos ? (
              <PmCustomRow>
                <Switch checked={options.include_completed} onChange={(value) => patch({ include_completed: value })} label={t("options.includeCompleted")} />
              </PmCustomRow>
            ) : null}
            <PmCustomRow>
              <Switch checked={options.hide_details} onChange={(value) => patch({ hide_details: value })} label={t("options.hideDetails")} help={t("options.hideDetailsHelp")} />
            </PmCustomRow>
            {selected.events ? (
              <PmCustomRow>
                <Switch checked={options.include_holidays} onChange={(value) => patch({ include_holidays: value })} label={t("options.includeHolidays")} />
              </PmCustomRow>
            ) : null}
          </PmGroup>
          <button type="button" className="button-primary pm-block-button" disabled={chosen.length === 0 || busy} onClick={() => void create()}>
            {t("actions.enable")}
          </button>
        </div>
      </>
    );
  }

  const appName = t(`actions.${service}`);
  return (
    <>
      <PmHeader backLabel={tm("back")} onBack={onBack} title={tm("calStep2Title")} text={tm("calStep2Text")} headingRef={headingRef} />
      <div className="pm-body">
        <WizardProgress step={2} total={2} label={t("reminders.wizard.stepOf", { step: 2, total: 2 })} />
        <div className="pm-group">
          <h2 className="pm-group-label" id="pm-calendar-app">
            {tm("calApp")}
          </h2>
          <SegmentedControl
            aria-labelledby="pm-calendar-app"
            className="pm-segmented"
            options={SERVICES.map((value) => ({ value, label: t(`guides.calendar.${value}.label`) }))}
            value={service}
            onChange={setService}
          />
        </div>
        {created.map((feed, index) => (
          <a
            key={feed.kind}
            className={`${index === 0 ? "button-primary" : "button-secondary"} pm-block-button`}
            href={openUrl(feed)}
            {...(service === "apple" ? {} : { target: "_blank", rel: "noopener noreferrer" })}
          >
            {tm("calOpen", { kind: t(`${feed.kind}.title`), app: appName })}
          </a>
        ))}
        <ol className="pm-steps">
          {[1, 2, 3].map((number) => (
            <li key={number} className="pm-step">
              <span className="pm-step-number" aria-hidden="true">
                {number}
              </span>
              <span>{t(`guides.calendar.${service}.step${number}`)}</span>
            </li>
          ))}
        </ol>
        <div className="pm-group">
          <h2 className="pm-group-label">{tm("calUrlTitle")}</h2>
          <div className="pm-card">
            {origin
              ? created.map((feed) => (
                  <div key={feed.kind} className="field-stack">
                    <span className="field-label">{t(`${feed.kind}.title`)}</span>
                    <CopyField label={tm("calUrlLabel", { kind: t(`${feed.kind}.title`) })} value={calendarFeedUrl(feed.path, origin)} />
                  </div>
                ))
              : null}
          </div>
          <p className="pm-foot">{t("url.help")}</p>
        </div>
        <PmCallout icon="info">{t("guides.calendar.readOnly")}</PmCallout>
        <button type="button" className="button-secondary pm-block-button" onClick={onDone}>
          {tm("optionsDone")}
        </button>
      </div>
    </>
  );
}

function Switch({ checked, onChange, label, help }: { checked: boolean; onChange: (value: boolean) => void; label: string; help?: string }) {
  return (
    <label className="profile-toggle profile-notification-row">
      <span className="profile-toggle-text">
        <span>{label}</span>
        {help ? <span className="field-help">{help}</span> : null}
      </span>
      <input type="checkbox" role="switch" checked={checked} onChange={(event) => onChange(event.target.checked)} />
      <span className="album-picker-switch-track" aria-hidden="true" />
    </label>
  );
}
