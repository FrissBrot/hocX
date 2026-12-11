"use client";

import { Fragment, FormEvent, useEffect, useId, useMemo, useRef, useState } from "react";
import { useLocale, useTranslations } from "next-intl";

import { DataTable } from "@/components/ui/data-table";
import { Modal } from "@/components/ui/modal";
import { SearchableMultiSelect, SearchableSelect } from "@/components/ui/searchable-select";
import { StatTile } from "@/components/ui/stat-tile";
import { LoadState } from "@/components/ui/load-state";
import { StatusBanner } from "@/components/ui/status-banner";
import { Switch } from "@/components/ui/switch";
import { browserApiFetch } from "@/lib/api/client";
import { formatDateRange, formatDateTime } from "@/lib/utils/format";

import { Select } from "@/components/ui/select";
import { ChoiceCard, HOLIDAY_MONTHS_AHEAD, SYNC_TIMEOUT_MS, type ErrorText, type ExternalConnection, type HolidayConfig, type SyncResult } from "./external-sources-shared";

// Feiertage und Schulferien (OpenHolidays API, hocX 1.9; backend routes/holiday_sources.py),
// Design 2026-11-30. Ein Formularzustand (useHolidayForm) für den Verbinden-Ablauf
// (external-sources-connect.tsx: Zugang › Auswahl › Abgleich › Vorschau) und den Dialog
// «Verbindung bearbeiten» (gleiche Gliederung). Land (Vorschlag aus den Fotostandorten des Vereins,
// sonst Schweiz), Kantone, optional Gemeinden für lokale Feiertage, Schulgruppen (Standard:
// Volksschule), Arten einzeln, Modus «Ferien & Feiertage» (nur Info) oder «normale Termine».
// Daten: OpenHolidays API (ODbL) - der Hinweis steht immer sichtbar.

type RegionOption = { code: string; short: string; name: string; category: string; level: number; parent: string | null };
type HolidayOptions = {
  countries: { code: string; name: string }[];
  country: string;
  subdivisions: RegionOption[];
  groups: RegionOption[];
  suggested_country: string;
  suggested_regions: string[];
  language: string;
};
export type HolidayPreviewData = {
  total: number;
  years: { year: number; events: number; days: number }[];
  items: { title: string; kind: "public" | "optional" | "bank" | "school"; starts_on: string; ends_on: string; half_day: boolean }[];
};

export const HOLIDAY_KINDS = ["public", "school", "optional", "bank"] as const;
type Kind = (typeof HOLIDAY_KINDS)[number];
const PREVIEW_DELAY_MS = 500;

function cantonOf(code: string) {
  return code.split("-").slice(0, 2).join("-");
}

/** Standard-Schulgruppe einer Region: Volksschule (Code «…-VS»), wo es Gruppen gibt. */
export function defaultGroups(cantons: string[], groups: RegionOption[]): string[] {
  return cantons.flatMap((canton) => {
    const own = groups.filter((group) => cantonOf(group.code) === canton);
    const primary = own.find((group) => group.code.endsWith("-VS"));
    return primary ? [primary.code] : [];
  });
}

/** Zustand des Feiertags-Formulars. `active`: erst dann Auswahllisten und Vorschau laden. */
export function useHolidayForm(connection: ExternalConnection | null, { active, errorText }: { active: boolean; errorText: ErrorText }) {
  const t = useTranslations("tenantSettings.externalSources.holidays");
  const initial = connection?.holiday_config ?? null;
  const [options, setOptions] = useState<HolidayOptions | null>(null);
  const [country, setCountry] = useState(initial?.country ?? "");
  const [cantons, setCantons] = useState<string[]>(() => (initial?.regions ?? []).filter((code) => code.split("-").length === 2));
  const [locals, setLocals] = useState<string[]>(() => (initial?.regions ?? []).filter((code) => code.split("-").length > 2));
  const [groups, setGroups] = useState<string[]>(initial?.groups ?? []);
  const [kinds, setKinds] = useState<Record<Kind, boolean>>({
    public: initial?.public ?? true, school: initial?.school ?? false, optional: initial?.optional ?? false, bank: initial?.bank ?? false,
  });
  const [mode, setMode] = useState<"info" | "events">(initial?.mode ?? "info");
  const [monthsAhead, setMonthsAhead] = useState<number | null>(initial?.months_ahead ?? null);
  const [name, setNameValue] = useState(connection?.display_name ?? "");
  const [nameTouched, setNameTouched] = useState(Boolean(connection));
  const [preview, setPreview] = useState<HolidayPreviewData | null>(null);
  const [previewBusy, setPreviewBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);
  // Auswahllisten nicht ladbar (API langsam/weg): eigener Zustand mit «Erneut laden» (1.13.1)
  const [optionsFailed, setOptionsFailed] = useState<string | null>(null);
  const [optionsAttempt, setOptionsAttempt] = useState(0);
  const groupsTouched = useRef(Boolean(connection));

  // Auswahllisten laden (Land wechseln = neu laden); beim ersten Mal mit Vorschlag
  const loadedCountry = useRef<string | null>(null);
  useEffect(() => {
    if (!active) return;
    if (country && loadedCountry.current === country) return;
    let cancelled = false;
    setOptionsFailed(null);
    const query = country ? `?country=${encodeURIComponent(country)}` : "";
    browserApiFetch<HolidayOptions>(`/api/integrations/openholidays/options${query}`, { timeoutMs: SYNC_TIMEOUT_MS })
      .then((loaded) => {
        if (cancelled || !loaded) return;
        loadedCountry.current = loaded.country;
        setOptions(loaded);
        if (!country) {
          setCountry(loaded.country);
          if (!connection && loaded.suggested_regions.length) setCantons(loaded.suggested_regions);
        }
      })
      .catch(() => { if (!cancelled) setOptionsFailed(t("optionsUnavailable")); });
    return () => { cancelled = true; };
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [country, active, optionsAttempt]);
  const retryOptions = () => {
    loadedCountry.current = null;
    setOptionsAttempt((attempt) => attempt + 1);
  };

  const topRegions = useMemo(() => (options?.subdivisions ?? []).filter((region) => region.level === 1), [options]);
  const localRegions = useMemo(
    () => (options?.subdivisions ?? []).filter((region) => region.level > 1 && cantons.includes(cantonOf(region.code))),
    [options, cantons],
  );
  const groupOptions = useMemo(() => (options?.groups ?? []).filter((group) => cantons.includes(cantonOf(group.code))), [options, cantons]);
  const regionName = (code: string) => topRegions.find((region) => region.code === code)?.name ?? code;
  const countryName = options?.countries.find((entry) => entry.code === country)?.name ?? country;

  // Schulgruppen folgen den Kantonen, bis jemand sie selbst wählt (Standard Volksschule)
  useEffect(() => {
    if (!options) return;
    if (!groupsTouched.current) setGroups(defaultGroups(cantons, options.groups));
    else setGroups((current) => current.filter((code) => cantons.includes(cantonOf(code))));
    setLocals((current) => current.filter((code) => cantons.includes(cantonOf(code))));
  }, [cantons, options]);

  // Name folgt der Auswahl, bis er von Hand geändert wurde
  useEffect(() => {
    if (nameTouched || !options) return;
    const regions = cantons.map(regionName).join(", ");
    setNameValue(regions ? t("defaultName", { regions }) : t("defaultNameCountry", { country: countryName }));
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [cantons, country, options, nameTouched]);

  const config: HolidayConfig = useMemo(() => ({
    country, regions: [...cantons, ...locals], groups, mode, language: initial?.language ?? null, months_ahead: monthsAhead, ...kinds,
  }), [country, cantons, locals, groups, mode, monthsAhead, kinds, initial?.language]);
  const anyKind = HOLIDAY_KINDS.some((kind) => kinds[kind]);
  const needsRegion = kinds.school && cantons.length === 0;
  const selectionValid = Boolean(country) && anyKind && !needsRegion;
  const valid = selectionValid && name.trim().length > 0;

  // Vorschau verzögert nach jeder Änderung
  useEffect(() => {
    if (!active || !options || !selectionValid) {
      setPreview(null);
      return;
    }
    let cancelled = false;
    const timer = window.setTimeout(() => {
      setPreviewBusy(true);
      browserApiFetch<HolidayPreviewData>("/api/integrations/openholidays/preview", { method: "POST", body: JSON.stringify(config), timeoutMs: SYNC_TIMEOUT_MS })
        .then((loaded) => { if (!cancelled) { setPreview(loaded ?? null); setError(null); } })
        .catch((caught) => { if (!cancelled) { setPreview(null); setError(errorText(caught, t("previewError"))); } })
        .finally(() => { if (!cancelled) setPreviewBusy(false); });
    }, PREVIEW_DELAY_MS);
    return () => { cancelled = true; window.clearTimeout(timer); };
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [config, options, active]);

  function changeCountry(code: string) {
    if (code === country) return;
    setCantons([]);
    setLocals([]);
    setGroups([]);
    setOptions(null);
    setCountry(code);
  }

  /** Neu anlegen (POST) oder ändern (PATCH, gleicht sofort ab). */
  async function save(): Promise<SyncResult> {
    return connection
      ? browserApiFetch<SyncResult>(`/api/integrations/openholidays/connections/${connection.id}`, {
        method: "PATCH", body: JSON.stringify({ display_name: name.trim(), config }), timeoutMs: SYNC_TIMEOUT_MS,
      })
      : browserApiFetch<SyncResult>("/api/integrations/openholidays/connections", {
        method: "POST", body: JSON.stringify({ display_name: name.trim(), config }), timeoutMs: SYNC_TIMEOUT_MS,
      });
  }

  return {
    connection, options, country, countryName, changeCountry, cantons, setCantons, locals, setLocals, groups,
    setGroups: (next: string[]) => { groupsTouched.current = true; setGroups(next); },
    kinds, setKind: (kind: Kind, checked: boolean) => setKinds((current) => ({ ...current, [kind]: checked })),
    mode, setMode, monthsAhead, setMonthsAhead, name, setName: (value: string) => { setNameValue(value); setNameTouched(true); },
    topRegions, localRegions, groupOptions, regionName, config, anyKind, needsRegion, selectionValid, valid,
    preview, previewBusy, error, setError, save, optionsFailed, retryOptions,
  };
}

export type HolidayForm = ReturnType<typeof useHolidayForm>;

/** Zugang: Land und Hinweis, dass es keine Anmeldung braucht. */
export function HolidayAccessFields({ form, busy }: { form: HolidayForm; busy: boolean }) {
  const t = useTranslations("tenantSettings.externalSources.holidays");
  return (
    <>
      <label className="field-stack">
        <span className="field-label">{t("country")}</span>
        <SearchableSelect
          options={form.options?.countries ?? []}
          getId={(entry) => entry.code}
          getLabel={(entry) => entry.name}
          value={form.country || null}
          onChange={(entry) => { if (entry) form.changeCountry(entry.code); }}
          disabled={busy || !form.options}
          placeholder={t("loading")}
        />
        {form.options && !form.connection && form.options.suggested_regions.length ? <span className="field-help">{t("suggested")}</span> : null}
      </label>
      {form.optionsFailed ? <LoadState failed={form.optionsFailed} onRetry={form.retryOptions} /> : null}
      <div className="field-stack">
        <span className="field-label">{t("access")}</span>
        <p className="external-sources-static">{t("accessValue")}</p>
      </div>
    </>
  );
}

/** Auswahl: Kantone, Gemeinden, Schulgruppe, Arten. */
export function HolidaySelectionFields({ form, busy }: { form: HolidayForm; busy: boolean }) {
  const t = useTranslations("tenantSettings.externalSources.holidays");
  return (
    <>
      <label className="field-stack">
        <span className="field-label">{t("regions")}</span>
        <SearchableMultiSelect
          options={form.topRegions}
          getId={(region) => region.code}
          getLabel={(region) => `${region.name} (${region.short})`}
          values={form.cantons}
          onChange={form.setCantons}
          disabled={busy || !form.options}
          emptySelectionLabel={t("regionsNone")}
        />
        <span className="field-help">{t("regionsHelp")}</span>
      </label>

      {form.cantons.length ? (
        <div className="two-col holiday-fields">
          <label className="field-stack">
            <span className="field-label">{t("locals")}</span>
            <SearchableMultiSelect
              options={form.localRegions}
              getId={(region) => region.code}
              getLabel={(region) => `${region.name} · ${region.category}`}
              values={form.locals}
              onChange={form.setLocals}
              disabled={busy || form.localRegions.length === 0}
              emptySelectionLabel={t("localsNone")}
            />
            <span className="field-help">{t("localsHelp")}</span>
          </label>
          {form.kinds.school ? (
            <label className="field-stack">
              <span className="field-label">{t("groups")}</span>
              <SearchableMultiSelect
                options={form.groupOptions}
                getId={(group) => group.code}
                getLabel={(group) => `${group.name} (${group.short})`}
                values={form.groups}
                onChange={form.setGroups}
                disabled={busy || form.groupOptions.length === 0}
                emptySelectionLabel={form.groupOptions.length ? t("groupsAll") : t("groupsNone")}
              />
              <span className="field-help">{t("groupsHelp")}</span>
            </label>
          ) : null}
        </div>
      ) : null}

      <fieldset className="external-sources-fieldset holiday-kinds" disabled={busy}>
        <legend className="field-label">{t("kinds")}</legend>
        {HOLIDAY_KINDS.map((kind) => (
          <Fragment key={kind}>
            <Switch
              checked={form.kinds[kind]}
              onChange={(checked) => form.setKind(kind, checked)}
              label={t(`kind.${kind}`)}
              help={t(`kindHelp.${kind}`)}
            />
            {/* Hinweis nur hier, direkt am Schulferien-Schalter (einmal, nur wenn eingeschaltet ohne Kanton) */}
            {kind === "school" && form.needsRegion ? <StatusBanner tone="warning" message={t("regionRequired")} /> : null}
          </Fragment>
        ))}
        {!form.anyKind ? <StatusBanner tone="warning" message={t("nothingSelected")} /> : null}
      </fieldset>
    </>
  );
}

/** Abgleich: Darstellung, Rhythmus (fest wöchentlich), Name. */
export function HolidaySyncFields({ form, busy }: { form: HolidayForm; busy: boolean }) {
  const t = useTranslations("tenantSettings.externalSources.holidays");
  const tSources = useTranslations("tenantSettings.externalSources");
  const modeName = useId();
  return (
    <>
      <fieldset className="external-sources-fieldset" disabled={busy}>
        <legend className="field-label">{t("mode")}</legend>
        <div className="external-sources-choices external-sources-choices-row">
          <ChoiceCard name={modeName} checked={form.mode === "info"} onSelect={() => form.setMode("info")} title={t("modeInfo")} description={t("modeInfoHint")} meta={tSources("recommended")} />
          <ChoiceCard name={modeName} checked={form.mode === "events"} onSelect={() => form.setMode("events")} title={t("modeEvents")} description={t("modeEventsHint")} />
        </div>
      </fieldset>
      <label className="field-stack">
        <span className="field-label">{t("monthsAhead")}</span>
        <Select value={form.monthsAhead === null ? "default" : String(form.monthsAhead)} onChange={(event) => form.setMonthsAhead(event.target.value === "default" ? null : Number(event.target.value))} disabled={busy}>
          <option value="default">{t("monthsAheadDefault")}</option>
          {HOLIDAY_MONTHS_AHEAD.map((months) => <option key={months} value={months}>{t("monthsAheadOption", { count: months })}</option>)}
        </Select>
        <span className="external-sources-static">{t("monthsAheadHint")}</span>
      </label>
      <div className="field-stack">
        <span className="field-label">{t("rhythm")}</span>
        <p className="external-sources-static">{t("rhythmValue")}</p>
      </div>
      <label className="field-stack">
        <span className="field-label">{t("name")}</span>
        <input type="text" value={form.name} onChange={(event) => form.setName(event.target.value)} maxLength={200} disabled={busy} required />
      </label>
    </>
  );
}

/** Vorschau: Tage und Termine je Jahr, erste Einträge. */
export function HolidayPreview({ form }: { form: HolidayForm }) {
  const t = useTranslations("tenantSettings.externalSources.holidays");
  const tSources = useTranslations("tenantSettings.externalSources");
  const preview = form.preview;
  return (
    <section className="section-stack holiday-preview" aria-label={t("preview")} aria-busy={form.previewBusy}>
      {preview ? (
        <>
          <div className="external-sources-kpis">
            {preview.years.map((year) => (
              <StatTile key={year.year} label={String(year.year)} value={t("previewEvents", { count: year.events })} hint={t("previewDays", { count: year.days })} />
            ))}
          </div>
          <div className="external-sources-block">
            <h4 className="external-sources-block-title">{tSources("wizard.firstEntries")}</h4>
            <DataTable columns={[tSources("drawer.columns.date"), tSources("drawer.columns.entry")]} emptyMessage={t("previewEmpty")} className="external-sources-mini-table">
              {preview.items.map((item) => (
                <tr key={`${item.kind}-${item.starts_on}-${item.title}`}>
                  <td className="muted external-sources-nowrap">{formatDateRange(item.starts_on, item.ends_on)}</td>
                  <td>
                    {item.title}
                    <span className="muted"> · {t(`kind.${item.kind}`)}{item.half_day ? ` · ${t("halfDay")}` : ""}</span>
                  </td>
                </tr>
              ))}
            </DataTable>
          </div>
        </>
      ) : <p className="muted">{form.previewBusy || form.selectionValid ? t("previewLoading") : t("previewHint")}</p>}
      <p className="field-help holiday-license">{t("license")}</p>
      <span className="visually-hidden" aria-live="polite">{preview ? t("previewAnnounce", { count: preview.total }) : ""}</span>
    </section>
  );
}

/** Kurzfassung der Auswahl für Zusammenfassung und Seitenleiste: «ZH, LU + 2 Gemeinden · Feiertage, Schulferien». */
export function useHolidaySelectionText(): (config: HolidayConfig | null | undefined) => string {
  const t = useTranslations("tenantSettings.externalSources.holidays");
  return (config) => {
    if (!config) return "–";
    const cantons = config.regions.filter((code) => code.split("-").length === 2).map((code) => code.split("-").slice(1).join("-"));
    const locals = config.regions.filter((code) => code.split("-").length > 2).length;
    const kinds = HOLIDAY_KINDS.filter((kind) => config[kind]).map((kind) => t(`kind.${kind}`)).join(", ");
    const where = (cantons.length ? cantons.join(", ") : t("regionsCountry")) + (locals ? ` ${t("localsCount", { count: locals })}` : "");
    return kinds ? `${where} · ${kinds}` : where;
  };
}

/** «Verbindung bearbeiten» für Feiertage: Zugang · Auswahl · Abgleich, daneben «Aktuell». */
export function HolidayEditDialog({ connection, errorText, onClose, onSaved }: {
  connection: ExternalConnection;
  errorText: ErrorText;
  onClose: () => void;
  onSaved: (result: SyncResult) => void;
}) {
  const t = useTranslations("tenantSettings.externalSources");
  const locale = useLocale();
  const formId = useId();
  const form = useHolidayForm(connection, { active: true, errorText });
  const [busy, setBusy] = useState(false);

  async function submit(event: FormEvent) {
    event.preventDefault();
    if (busy || !form.valid) return;
    setBusy(true);
    form.setError(null);
    try {
      onSaved(await form.save());
    } catch (caught) {
      form.setError(errorText(caught, t("holidays.saveError")));
      setBusy(false);
    }
  }

  return (
    <Modal
      open
      size="wide"
      className="external-sources-edit"
      title={t("editTitle")}
      description={t("editDescription", { provider: t("providers.openholidays.name"), name: connection.display_name })}
      onClose={onClose}
      footer={
        <div className="modal-actions">
          <button type="button" className="button-ghost" onClick={onClose} disabled={busy}>{t("cancel")}</button>
          <button type="submit" form={formId} className="button-primary" disabled={busy || !form.valid || !form.options}>
            {busy ? t("working") : t("holidays.save")}
          </button>
        </div>
      }
    >
      <form id={formId} className="external-sources-split" onSubmit={(event) => void submit(event)}>
        <div className="section-stack">
          <h3 className="external-sources-sep">{t("edit.access")}</h3>
          <HolidayAccessFields form={form} busy={busy} />
          <h3 className="external-sources-sep">{t("edit.selection")}</h3>
          <HolidaySelectionFields form={form} busy={busy} />
          <h3 className="external-sources-sep">{t("edit.sync")}</h3>
          <HolidaySyncFields form={form} busy={busy} />
          {connection.modified_event_count ? <p className="field-help">{t("holidays.modifiedKept", { count: connection.modified_event_count })}</p> : null}
          <p className="field-help holiday-license">{t("holidays.license")}</p>
          {form.error ? <StatusBanner tone="error" message={form.error} /> : null}
        </div>
        <aside className="external-sources-summary" aria-labelledby={`${formId}-current`}>
          <h3 className="external-sources-block-title" id={`${formId}-current`}>{t("edit.current")}</h3>
          <dl className="external-sources-summary-list">
            <div><dt>{t("holidays.factEvents")}</dt><dd>{t("holidays.factEventsValue", { count: connection.event_count ?? 0 })}</dd></div>
            <div><dt>{t("holidays.factModified")}</dt><dd>{connection.modified_event_count ?? 0}</dd></div>
            <div><dt>{t("facts.lastSuccess")}</dt><dd>{connection.last_success_at ? formatDateTime(connection.last_success_at, locale) : t("facts.never")}</dd></div>
          </dl>
        </aside>
      </form>
    </Modal>
  );
}

export function HolidayDeleteDialog({ connection, errorText, onClose, onDone }: {
  connection: ExternalConnection; errorText: ErrorText; onClose: () => void; onDone: () => void;
}) {
  const t = useTranslations("tenantSettings.externalSources.holidays");
  const tSources = useTranslations("tenantSettings.externalSources");
  const name = useId();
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
      await browserApiFetch<null>(`/api/integrations/connections/${connection.id}?keep_events=${keep ? "true" : "false"}`, { method: "DELETE" });
      onDone();
    } catch (caught) {
      submitted.current = false;
      setError(errorText(caught, tSources("disconnectError")));
      setBusy(false);
    }
  }

  return (
    <Modal open title={tSources("disconnectTitle", { name: connection.display_name })} description={t("disconnectDescription")} onClose={onClose}>
      <div className="section-stack">
        <fieldset className="external-sources-fieldset" disabled={busy}>
          <legend className="field-label">{t("disconnectLegend", { count: connection.event_count ?? 0 })}</legend>
          <div className="external-sources-choices">
            <ChoiceCard name={name} checked={keep} onSelect={() => setKeep(true)} title={t("disconnectKeep")} description={t("disconnectKeepHint")} meta={tSources("recommended")} />
            <ChoiceCard name={name} checked={!keep} onSelect={() => setKeep(false)} title={t("disconnectDelete")} description={t("disconnectDeleteHint")} />
          </div>
        </fieldset>
        {error ? <StatusBanner tone="error" message={error} /> : null}
        <div className="modal-actions">
          <button type="button" className="button-ghost" onClick={onClose} disabled={busy}>{tSources("cancel")}</button>
          <button type="button" className="button-danger" onClick={() => void submit()} disabled={busy}>
            {busy ? tSources("working") : t(keep ? "disconnectAndKeep" : "disconnectAndDelete")}
          </button>
        </div>
      </div>
    </Modal>
  );
}
