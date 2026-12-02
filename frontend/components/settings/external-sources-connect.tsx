"use client";

import Link from "next/link";
import { FormEvent, ReactNode, useEffect, useId, useState } from "react";
import { useLocale, useTranslations } from "next-intl";

import { DataTable } from "@/components/ui/data-table";
import { Modal } from "@/components/ui/modal";
import { SegmentedControl } from "@/components/ui/segmented-control";
import { StatTile } from "@/components/ui/stat-tile";
import { StatusBanner } from "@/components/ui/status-banner";
import { browserApiFetch } from "@/lib/api/client";
import { formatDateTime } from "@/lib/utils/format";

import { ExportGuide, FileField, LoginFields, ModeFields } from "./external-sources-dialogs";
import {
  ChoiceCard, closestInterval, HOLIDAY_PROVIDER, kindOf, SYNC_TIMEOUT_MS, useProviderName,
  type CampOption, type ErrorText, type ExternalProvider, type SyncResult,
} from "./external-sources-shared";
import { HITOBITO_PROVIDER } from "./hitobito/hitobito-shared";
import { HolidayAccessFields, HolidayPreview, HolidaySelectionFields, HolidaySyncFields, useHolidayForm, useHolidaySelectionText } from "./holiday-sources";

// «Quelle verbinden» (Design 2026-11-30): für jeden Anbieter dieselben fünf Schritte
//   Quelle › Zugang › Auswahl › Abgleich › Vorschau
// mit einer Zusammenfassung daneben, die sich Schritt für Schritt füllt. Jeder Anbieter bringt
// seine Felder je Schritt mit (useEcampFlow, useHolidayForm); ein weiterer Anbieter kommt als
// eigener Fluss in `flowFor` dazu.
//   eCamp:    Zugang = Anmeldung oder Programmdatei, Auswahl = Lager, Abgleich = Passwort/Takt/Name.
//             Eine Vorschau vor dem Verbinden gibt es nicht (sie bräuchte eine weitere Anmeldung bei
//             eCamp); «Verbinden und holen» richtet ein, Schritt 5 zeigt das Ergebnis mit den ersten
//             Einträgen.
//   Feiertage: Zugang = Land (öffentlich), Auswahl = Kantone/Arten, Abgleich = Darstellung/Name,
//             Schritt 5 = Vorschau aus der OpenHolidays API, danach «Verbinden und importieren».

type Way = "login" | "file";
type StepKey = "source" | "access" | "selection" | "sync" | "preview";
const STEP_KEYS: StepKey[] = ["source", "access", "selection", "sync", "preview"];
const MANUAL = "__manual__";
const FIRST_ENTRIES = 4;

type MarkerItem = { id: string; title: string; starts_at: string };

/** Zustand des eCamp-Ablaufs (Anmeldung oder Programmdatei). */
function useEcampFlow(provider: ExternalProvider | null) {
  const [way, setWay] = useState<Way>("login");
  const [identifier, setIdentifier] = useState("");
  const [password, setPassword] = useState("");
  const [camps, setCamps] = useState<CampOption[] | null>(null);
  const [campChoice, setCampChoice] = useState<string>(MANUAL);
  const [campUrl, setCampUrl] = useState("");
  const [name, setName] = useState("");
  const [nameTouched, setNameTouched] = useState(false);
  const [mode, setMode] = useState<"once" | "stored">("once");
  const [consent, setConsent] = useState(false);
  const [interval, setInterval] = useState(closestInterval(provider?.default_interval_minutes ?? 360));
  const [files, setFiles] = useState<File[]>([]);
  const [result, setResult] = useState<SyncResult | null>(null);
  const [markers, setMarkers] = useState<MarkerItem[] | null>(null);

  function pickCamp(choice: string) {
    setCampChoice(choice);
    const camp = camps?.find((entry) => entry.external_id === choice);
    if (camp && !nameTouched) setName(camp.title);
  }

  async function loadCamps() {
    const list = (await browserApiFetch<CampOption[]>("/api/integrations/ecamp3/camps", {
      method: "POST", body: JSON.stringify({ identifier: identifier.trim(), password }), timeoutMs: SYNC_TIMEOUT_MS,
    })) ?? [];
    setCamps(list);
    const first = list[0];
    setCampChoice(first ? first.external_id : MANUAL);
    if (first && !nameTouched) setName(first.title);
  }

  async function connect(): Promise<SyncResult> {
    let created: SyncResult;
    if (way === "file") {
      const body = new FormData();
      files.forEach((file) => body.append("files", file));
      if (campUrl.trim()) body.append("camp_url", campUrl.trim());
      if (name.trim()) body.append("display_name", name.trim());
      created = await browserApiFetch<SyncResult>("/api/integrations/connections/upload", { method: "POST", body, timeoutMs: SYNC_TIMEOUT_MS });
    } else {
      created = await browserApiFetch<SyncResult>("/api/integrations/connections", {
        method: "POST",
        timeoutMs: SYNC_TIMEOUT_MS,
        body: JSON.stringify({
          provider: provider?.key, camp_url: campChoice === MANUAL ? campUrl.trim() : campChoice, identifier: identifier.trim(), password,
          auth_mode: mode, consent: mode === "stored" && consent, sync_interval_minutes: mode === "stored" ? interval : null,
          display_name: name.trim() || null,
        }),
      });
    }
    setPassword("");
    setResult(created);
    // Erste Einträge des Ergebnisses (braucht «Fotos ansehen»; ohne das Recht bleibt die Liste weg)
    const source = created.connection.sources[0];
    if (source) {
      browserApiFetch<{ items: MarkerItem[] }>(`/api/time-markers?source_id=${encodeURIComponent(source.id)}&limit=${FIRST_ENTRIES}`)
        .then((page) => setMarkers(page?.items ?? []))
        .catch(() => setMarkers(null));
    }
    return created;
  }

  const selectedCamp = camps?.find((entry) => entry.external_id === campChoice) ?? null;
  return {
    way, setWay, identifier, setIdentifier, password, setPassword, camps, campChoice, pickCamp, campUrl, setCampUrl, selectedCamp,
    name, setName: (value: string) => { setName(value); setNameTouched(true); }, mode, setMode, consent, setConsent, interval, setInterval,
    files, setFiles, result, markers, loadCamps, connect,
  };
}

/** Lagertage aus der ersten und letzten Aktivität der Quellen (Wanduhrzeit «JJJJ-MM-TTTHH:MM»). */
function campDays(result: SyncResult | null): number | null {
  const sources = result?.connection.sources ?? [];
  const firsts = sources.map((source) => source.first_starts_at).filter(Boolean) as string[];
  const lasts = sources.map((source) => source.last_ends_at).filter(Boolean) as string[];
  if (!firsts.length || !lasts.length) return null;
  const start = Date.parse(`${firsts.sort()[0].slice(0, 10)}T00:00:00Z`);
  const end = Date.parse(`${lasts.sort().reverse()[0].slice(0, 10)}T00:00:00Z`);
  return Number.isFinite(start) && Number.isFinite(end) ? Math.round((end - start) / 86_400_000) + 1 : null;
}

export function ConnectWizard({ providers, initialProvider, errorText, holidayErrorText, onClose, onCreated, onHitobito }: {
  /** Anbieter, die das Backend meldet und die Oberfläche kennt (ausgeschaltete erscheinen gesperrt) */
  providers: ExternalProvider[];
  /** Vorgewählt (aus dem leeren Zustand): beginnt bei «Zugang» */
  initialProvider?: string | null;
  errorText: ErrorText;
  holidayErrorText: ErrorText;
  onClose: () => void;
  onCreated: (result: SyncResult, provider: string) => void;
  /** hitobito hat einen eigenen Ablauf (hitobito/hitobito-connect-dialog.tsx): Auswahl übergibt dorthin */
  onHitobito?: () => void;
}) {
  const t = useTranslations("tenantSettings.externalSources");
  const tHolidays = useTranslations("tenantSettings.externalSources.holidays");
  const providerName = useProviderName();
  const locale = useLocale();
  const formId = useId();
  const sourceName = useId();
  const campName = useId();
  const wayLabel = useId();
  const usable = providers.filter((entry) => entry.enabled);
  const [providerKey, setProviderKey] = useState<string>(initialProvider ?? usable[0]?.key ?? providers[0]?.key ?? "ecamp3");
  const [step, setStep] = useState(initialProvider ? 1 : 0);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const provider = providers.find((entry) => entry.key === providerKey) ?? null;
  const holiday = providerKey === HOLIDAY_PROVIDER;
  const ecamp = useEcampFlow(providers.find((entry) => entry.key === "ecamp3") ?? null);
  const form = useHolidayForm(null, { active: holiday && step >= 1, errorText: holidayErrorText });
  const selectionText = useHolidaySelectionText();
  const key = STEP_KEYS[step];
  const file = !holiday && ecamp.way === "file";
  const done = !holiday && ecamp.result !== null;

  useEffect(() => { setError(null); }, [step, providerKey]);
  const shownError = error ?? (holiday && step > 0 ? form.error : null);

  async function run(action: () => Promise<void>) {
    if (busy) return;
    setBusy(true);
    setError(null);
    try {
      await action();
    } catch (caught) {
      setError((holiday ? holidayErrorText : errorText)(caught, holiday ? tHolidays("saveError") : t("addError")));
    } finally {
      setBusy(false);
    }
  }

  function submit(event: FormEvent) {
    event.preventDefault();
    if (busy || !ready) return;
    if (done) { onClose(); return; }
    if (key === "source" && providerKey === HITOBITO_PROVIDER && onHitobito) { onHitobito(); return; }
    if (holiday) {
      if (key === "preview") {
        void run(async () => {
          const result = await form.save();
          onCreated(result, providerKey);
          onClose();
        });
      } else setStep(step + 1);
      return;
    }
    if (key === "access" && !file) void run(async () => { await ecamp.loadCamps(); setStep(2); });
    else if (key === "sync") void run(async () => { const result = await ecamp.connect(); onCreated(result, providerKey); setStep(4); });
    else setStep(step + 1);
  }

  const manualCampValid = ecamp.campUrl.trim().length >= 12;
  const ready = done ? true
    : key === "source" ? Boolean(provider?.enabled)
      : holiday
        ? key === "access" ? Boolean(form.country && form.options)
          : key === "selection" ? form.selectionValid
            : key === "sync" ? form.valid
              : form.valid && form.preview !== null && !form.previewBusy
        : key === "access" ? (file ? ecamp.files.length > 0 : ecamp.identifier.trim().length >= 3 && ecamp.password.length > 0)
          : key === "selection" ? (file || ecamp.campChoice !== MANUAL || manualCampValid)
            : key === "sync" ? (file || ecamp.mode === "once" || ecamp.consent)
              : true;
  const submitLabel = done ? t("wizard.finish")
    : key === "access" && !holiday && !file ? t("wizard.showCamps")
      : key === "sync" ? (holiday ? t("wizard.toPreview") : file ? t("wizard.readProgram") : t("wizard.connectAndFetch"))
        : key === "preview" ? tHolidays("create")
          : t("wizard.next");
  const note = holiday && key === "selection" && !form.anyKind ? tHolidays("nothingSelected")
    : holiday && key === "selection" && form.needsRegion ? tHolidays("regionRequired")
      : !holiday && key === "sync" && !file && ecamp.mode === "stored" && !ecamp.consent ? t("errors.consent_required")
        : !holiday && key === "access" && !file ? t("wizard.rateLimitNote")
          : null;
  const lastStepLabel = holiday ? t("wizard.steps.preview") : t("wizard.steps.result");
  const stepLabel = (entry: StepKey) => (entry === "preview" ? lastStepLabel : t(`wizard.steps.${entry}`));
  const heading = key === "preview" ? (holiday ? t("wizard.heading.preview") : t("wizard.heading.result")) : t(`wizard.heading.${key}`);

  // Zusammenfassung: ein Wert erscheint, sobald der Schritt erledigt ist
  const intervalText = t("form.intervalHours", { hours: ecamp.interval / 60 });
  const summary: { label: string; value: string | null }[] = [
    { label: t("wizard.summary.source"), value: provider ? providerName(provider.key) : null },
    {
      label: t("wizard.summary.access"),
      value: step > 1 ? (holiday ? t("wizard.summary.public", { country: form.countryName }) : file ? t("wizard.summary.file") : t("wizard.summary.login")) : null,
    },
    {
      label: t("wizard.summary.selection"),
      value: step > 2 ? (holiday ? selectionText(form.config) : file ? t("wizard.summary.fromFile") : ecamp.selectedCamp?.title ?? (ecamp.campUrl.trim() || "–")) : null,
    },
    {
      label: t("wizard.summary.sync"),
      value: step > 3 ? (holiday ? t("wizard.summary.weekly", { mode: form.mode === "info" ? t("wizard.summary.modeInfo") : t("wizard.summary.modeEvents") })
        : file ? t("wizard.summary.fileSync") : ecamp.mode === "stored" ? t("wizard.summary.stored", { interval: intervalText }) : t("wizard.summary.once")) : null,
    },
    {
      label: kindOf(providerKey) === "events" ? t("wizard.summary.events") : t("wizard.summary.activities"),
      value: holiday ? (step > 3 && form.preview ? String(form.preview.total) : null) : ecamp.result ? String(ecamp.result.created) : null,
    },
  ];

  let body: ReactNode = null;
  if (key === "source") {
    body = (
      <fieldset className="external-sources-fieldset">
        <legend className="visually-hidden">{heading}</legend>
        <div className="external-sources-choices">
          {providers.map((entry) => (
            <ChoiceCard
              key={entry.key} name={sourceName} checked={providerKey === entry.key} onSelect={() => setProviderKey(entry.key)} disabled={!entry.enabled}
              title={providerName(entry.key)}
              description={entry.enabled ? t(`providers.${entry.key}.brings`) : t("providerDisabledLong", { provider: providerName(entry.key) })}
              meta={t(`wizard.kind.${kindOf(entry.key) ?? "activities"}`)}
            />
          ))}
        </div>
      </fieldset>
    );
  } else if (holiday) {
    body = key === "access" ? <HolidayAccessFields form={form} busy={busy} />
      : key === "selection" ? <HolidaySelectionFields form={form} busy={busy} />
        : key === "sync" ? <HolidaySyncFields form={form} busy={busy} />
          : <HolidayPreview form={form} />;
  } else if (key === "access") {
    body = (
      <>
        <div className="field-stack">
          <span className="field-label" id={wayLabel}>{t("wizard.wayLegend")}</span>
          <SegmentedControl
            aria-labelledby={wayLabel}
            value={ecamp.way}
            onChange={(value) => ecamp.setWay(value as Way)}
            options={[{ value: "login", label: t("form.wayLogin"), disabled: busy }, { value: "file", label: t("form.wayFile"), disabled: busy }]}
          />
          <span className="field-help">{file ? t("wizard.wayFileHint") : t("wizard.wayLoginHint", { host: provider?.host ?? "" })}</span>
        </div>
        {file ? (
          <>
            <ExportGuide host={provider?.host ?? ""} campUrl={ecamp.campUrl} onCampUrl={ecamp.setCampUrl} disabled={busy} />
            <FileField onFiles={ecamp.setFiles} disabled={busy} />
          </>
        ) : (
          <>
            <div className="two-col external-sources-login-fields">
              <LoginFields
                identifier={ecamp.identifier} password={ecamp.password} onIdentifier={ecamp.setIdentifier} onPassword={ecamp.setPassword} disabled={busy}
                autoFocus="identifier"
              />
            </div>
            <div className="external-sources-callout">
              <strong>{t("wizard.noPasswordTitle")}</strong>
              <span>{t("wizard.noPasswordText")}</span>
              <button type="button" className="button-secondary" onClick={() => ecamp.setWay("file")} disabled={busy}>{t("wizard.switchToFile")}</button>
            </div>
          </>
        )}
      </>
    );
  } else if (key === "selection") {
    body = file ? <StatusBanner tone="neutral" message={t("wizard.fileSelection")} /> : (
      <>
        <fieldset className="external-sources-fieldset" disabled={busy}>
          <legend className="field-label">{t("form.campSelect")}</legend>
          {ecamp.camps && ecamp.camps.length === 0 ? <p className="muted">{t("form.noCamps")}</p> : null}
          <div className="external-sources-choices">
            {(ecamp.camps ?? []).map((camp) => (
              <ChoiceCard
                key={camp.external_id} name={campName} checked={ecamp.campChoice === camp.external_id} onSelect={() => ecamp.pickCamp(camp.external_id)}
                title={camp.title} description={camp.url ?? undefined}
              />
            ))}
            <ChoiceCard name={campName} checked={ecamp.campChoice === MANUAL} onSelect={() => ecamp.pickCamp(MANUAL)} title={t("wizard.campManual")} description={t("form.campUrlHint")} />
          </div>
        </fieldset>
        {ecamp.campChoice === MANUAL ? (
          <label className="field-stack">
            <span className="field-label">{t("form.campUrl")}</span>
            <input
              type="text" inputMode="url" value={ecamp.campUrl} onChange={(event) => ecamp.setCampUrl(event.target.value)}
              placeholder={`https://${provider?.host ?? ""}/camps/…`} maxLength={500} required disabled={busy} autoFocus
            />
          </label>
        ) : null}
      </>
    );
  } else if (key === "sync") {
    body = (
      <>
        {file ? (
          <div className="field-stack">
            <span className="field-label">{tHolidays("rhythm")}</span>
            <p className="external-sources-static">{t("wizard.fileRhythm")}</p>
          </div>
        ) : (
          <ModeFields
            mode={ecamp.mode} consent={ecamp.consent} interval={ecamp.interval} storedAvailable={provider?.stored_available ?? false}
            onMode={ecamp.setMode} onConsent={ecamp.setConsent} onInterval={ecamp.setInterval} disabled={busy}
          />
        )}
        <label className="field-stack">
          <span className="field-label">{t("wizard.nameInHocx")}</span>
          <input
            type="text" value={ecamp.name} onChange={(event) => ecamp.setName(event.target.value)} maxLength={200} disabled={busy}
            placeholder={file ? t("wizard.namePlaceholder") : undefined}
          />
          {file ? <span className="field-help">{t("wizard.nameHint")}</span> : null}
        </label>
      </>
    );
  } else if (ecamp.result) {
    const days = campDays(ecamp.result);
    body = (
      <>
        <StatusBanner tone="success" message={t("wizard.doneText")} />
        <section className="external-sources-kpis" aria-label={t("wizard.resultLabel")}>
          <StatTile label={t("wizard.newActivities")} value={ecamp.result.created} />
          {days !== null ? <StatTile label={t("wizard.campDays")} value={days} /> : null}
          <StatTile label={t("wizard.photosMatchable")} value={ecamp.result.connection.photo_count ?? 0} hint={t("wizard.photosHint")} />
        </section>
        {ecamp.markers && ecamp.markers.length ? (
          <div className="external-sources-block">
            <h4 className="external-sources-block-title">{t("wizard.firstEntries")}</h4>
            <DataTable columns={[t("drawer.columns.time"), t("drawer.columns.activity")]} className="external-sources-mini-table">
              {ecamp.markers.map((marker) => (
                <tr key={marker.id}>
                  <td className="muted external-sources-nowrap">{formatDateTime(marker.starts_at, locale)}</td>
                  <td>{marker.title}</td>
                </tr>
              ))}
            </DataTable>
          </div>
        ) : null}
      </>
    );
  }

  return (
    <Modal
      open
      size="wide"
      className="external-sources-wizard"
      title={step === 0 || !provider ? t("add") : t("wizard.title", { provider: providerName(provider.key) })}
      description={step === 0 ? t("intro") : t(`providers.${providerKey}.brings`)}
      onClose={onClose}
      /* Aktionen fest unten, damit «Weiter» bei langer Anleitung sichtbar bleibt */
      footer={
        <div className="modal-actions">
          {done ? (
            <Link className="button-secondary" href="/photos/activities">{t("openActivities")}</Link>
          ) : step === 0 ? (
            <button type="button" className="button-ghost" onClick={onClose} disabled={busy}>{t("cancel")}</button>
          ) : (
            <button type="button" className="button-ghost" onClick={() => setStep(step - 1)} disabled={busy}>{t("wizard.back")}</button>
          )}
          <span className="field-help external-sources-actions-note">{note ?? t("wizard.stepCounter", { step: step + 1, count: STEP_KEYS.length })}</span>
          <button type="submit" form={formId} className="button-primary" disabled={busy || !ready}>{busy ? t("working") : submitLabel}</button>
        </div>
      }
    >
      <form id={formId} className="section-stack" onSubmit={submit}>
        <ol className="wizard-steps external-sources-wizard-steps" aria-label={t("wizard.stepsLabel")}>
          {STEP_KEYS.map((entry, index) => (
            <li className="wizard-step" key={entry} aria-current={index === step ? "step" : undefined}>
              <span className={`wizard-step-dot${index === step ? " is-active" : ""}${index < step ? " is-done" : ""}`} aria-hidden="true">{index + 1}</span>
              <span className={`wizard-step-label${index === step ? " is-active" : ""}`}>
                <span className="visually-hidden">{t("wizard.stepOf", { step: index + 1, count: STEP_KEYS.length })} </span>
                {stepLabel(entry)}
              </span>
              {index < STEP_KEYS.length - 1 ? <span className={`wizard-step-line${index < step ? " is-done" : ""}`} aria-hidden="true" /> : null}
            </li>
          ))}
        </ol>
        <div className="external-sources-split">
          <div className="section-stack">
            <h3 className="external-sources-block-title external-sources-step-title">{heading}</h3>
            {body}
            {shownError ? <StatusBanner tone="error" message={shownError} /> : null}
          </div>
          <aside className="external-sources-summary" aria-labelledby={`${formId}-summary`}>
            <h3 className="external-sources-block-title" id={`${formId}-summary`}>{t("wizard.summary.title")}</h3>
            <dl className="external-sources-summary-list">
              {summary.map((row) => (
                <div key={row.label}>
                  <dt>{row.label}</dt>
                  <dd className={row.value ? undefined : "muted"}>{row.value ?? "–"}</dd>
                </div>
              ))}
            </dl>
          </aside>
        </div>
      </form>
    </Modal>
  );
}
