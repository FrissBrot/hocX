"use client";

import { FormEvent, useEffect, useId, useMemo, useRef, useState } from "react";
import { useTranslations } from "next-intl";

import { Modal } from "@/components/ui/modal";
import { SearchableMultiSelect, SearchableSelect } from "@/components/ui/searchable-select";
import { StatTile } from "@/components/ui/stat-tile";
import { StatusBanner } from "@/components/ui/status-banner";
import { Switch } from "@/components/ui/switch";
import { browserApiFetch } from "@/lib/api/client";
import { formatDateRange } from "@/lib/utils/format";

import { ChoiceCard, SYNC_TIMEOUT_MS, type ErrorText, type ExternalConnection, type HolidayConfig, type SyncResult } from "./external-sources-shared";

// Feiertage und Schulferien (OpenHolidays API, hocX 1.9; backend routes/holiday_sources.py).
// Einrichten und Ändern in einem Formular: Land (Vorschlag aus den Fotostandorten des Vereins,
// sonst Schweiz), Kantone, optional Gemeinden für lokale Feiertage, Schulgruppen (Standard:
// Volksschule), Arten einzeln, Modus «Ferien & Feiertage» (nur Info) oder «normale Termine»,
// Vorschau mit Tagen je Jahr. Daten: OpenHolidays API (ODbL) - der Hinweis steht immer sichtbar.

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
type Preview = {
  total: number;
  years: { year: number; events: number; days: number }[];
  items: { title: string; kind: "public" | "optional" | "bank" | "school"; starts_on: string; ends_on: string; half_day: boolean }[];
};

const KINDS = ["public", "school", "optional", "bank"] as const;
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

export function HolidayDialog({ connection, errorText, onClose, onSaved }: {
  /** null = neu einrichten */
  connection: ExternalConnection | null;
  errorText: ErrorText;
  onClose: () => void;
  onSaved: (result: SyncResult, created: boolean) => void;
}) {
  const t = useTranslations("tenantSettings.externalSources.holidays");
  const tSources = useTranslations("tenantSettings.externalSources");
  const formId = useId();
  const modeName = useId();
  const initial = connection?.holiday_config ?? null;
  const [options, setOptions] = useState<HolidayOptions | null>(null);
  const [country, setCountry] = useState(initial?.country ?? "");
  const [cantons, setCantons] = useState<string[]>(() => (initial?.regions ?? []).filter((code) => code.split("-").length === 2));
  const [locals, setLocals] = useState<string[]>(() => (initial?.regions ?? []).filter((code) => code.split("-").length > 2));
  const [groups, setGroups] = useState<string[]>(initial?.groups ?? []);
  const [kinds, setKinds] = useState<Record<(typeof KINDS)[number], boolean>>({
    public: initial?.public ?? true, school: initial?.school ?? true, optional: initial?.optional ?? false, bank: initial?.bank ?? false,
  });
  const [mode, setMode] = useState<"info" | "events">(initial?.mode ?? "info");
  const [name, setName] = useState(connection?.display_name ?? "");
  const [nameTouched, setNameTouched] = useState(Boolean(connection));
  const [preview, setPreview] = useState<Preview | null>(null);
  const [previewBusy, setPreviewBusy] = useState(false);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const groupsTouched = useRef(Boolean(connection));

  // Auswahllisten laden (Land wechseln = neu laden); beim ersten Mal mit Vorschlag
  const loadedCountry = useRef<string | null>(null);
  useEffect(() => {
    if (country && loadedCountry.current === country) return;
    let cancelled = false;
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
      .catch((caught) => { if (!cancelled) setError(errorText(caught, t("loadError"))); });
    return () => { cancelled = true; };
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [country]);

  const topRegions = useMemo(() => (options?.subdivisions ?? []).filter((region) => region.level === 1), [options]);
  const localRegions = useMemo(
    () => (options?.subdivisions ?? []).filter((region) => region.level > 1 && cantons.includes(cantonOf(region.code))),
    [options, cantons],
  );
  const groupOptions = useMemo(() => (options?.groups ?? []).filter((group) => cantons.includes(cantonOf(group.code))), [options, cantons]);
  const regionName = (code: string) => topRegions.find((region) => region.code === code)?.name ?? code;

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
    setName(regions ? t("defaultName", { regions }) : t("defaultNameCountry", { country: options.countries.find((entry) => entry.code === country)?.name ?? country }));
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [cantons, country, options, nameTouched]);

  const config: HolidayConfig = useMemo(() => ({
    country, regions: [...cantons, ...locals], groups, mode, language: initial?.language ?? null, ...kinds,
  }), [country, cantons, locals, groups, mode, kinds, initial?.language]);
  const anyKind = KINDS.some((kind) => kinds[kind]);
  const needsRegion = kinds.school && cantons.length === 0;
  const valid = Boolean(country) && anyKind && !needsRegion && name.trim().length > 0;

  // Vorschau verzögert nach jeder Änderung
  useEffect(() => {
    if (!options || !country || !anyKind || needsRegion) {
      setPreview(null);
      return;
    }
    let cancelled = false;
    const timer = window.setTimeout(() => {
      setPreviewBusy(true);
      browserApiFetch<Preview>("/api/integrations/openholidays/preview", { method: "POST", body: JSON.stringify(config), timeoutMs: SYNC_TIMEOUT_MS })
        .then((loaded) => { if (!cancelled) { setPreview(loaded ?? null); setError(null); } })
        .catch((caught) => { if (!cancelled) { setPreview(null); setError(errorText(caught, t("previewError"))); } })
        .finally(() => { if (!cancelled) setPreviewBusy(false); });
    }, PREVIEW_DELAY_MS);
    return () => { cancelled = true; window.clearTimeout(timer); };
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [config, options]);

  async function submit(event: FormEvent) {
    event.preventDefault();
    if (busy || !valid) return;
    setBusy(true);
    setError(null);
    try {
      const result = connection
        ? await browserApiFetch<SyncResult>(`/api/integrations/openholidays/connections/${connection.id}`, {
          method: "PATCH", body: JSON.stringify({ display_name: name.trim(), config }), timeoutMs: SYNC_TIMEOUT_MS,
        })
        : await browserApiFetch<SyncResult>("/api/integrations/openholidays/connections", {
          method: "POST", body: JSON.stringify({ display_name: name.trim(), config }), timeoutMs: SYNC_TIMEOUT_MS,
        });
      onSaved(result, !connection);
    } catch (caught) {
      setError(errorText(caught, t("saveError")));
      setBusy(false);
    }
  }

  return (
    <Modal
      open
      size="wide"
      className="holiday-dialog"
      title={connection ? t("editTitle") : t("createTitle")}
      description={t("intro")}
      onClose={onClose}
      footer={
        <div className="modal-actions">
          <button type="button" className="button-ghost" onClick={onClose} disabled={busy}>{tSources("cancel")}</button>
          <button type="submit" form={formId} className="button-primary" disabled={busy || !valid || !options}>
            {busy ? tSources("working") : connection ? t("save") : t("create")}
          </button>
        </div>
      }
    >
      <form id={formId} className="section-stack holiday-form" onSubmit={submit}>
        <ol className="holiday-guide" aria-label={t("guide.label")}>
          <li>{t("guide.where")}</li>
          <li>{t("guide.what")}</li>
          <li>{t("guide.sync")}</li>
        </ol>

        <div className="two-col holiday-fields">
          <label className="field-stack">
            <span className="field-label">{t("country")}</span>
            <SearchableSelect
              options={options?.countries ?? []}
              getId={(entry) => entry.code}
              getLabel={(entry) => entry.name}
              value={country || null}
              onChange={(entry) => { if (entry && entry.code !== country) { setCantons([]); setLocals([]); setGroups([]); setOptions(null); setCountry(entry.code); } }}
              disabled={busy || !options}
              placeholder={t("loading")}
            />
            {options && !connection && options.suggested_regions.length ? <span className="field-help">{t("suggested")}</span> : null}
          </label>
          <label className="field-stack">
            <span className="field-label">{t("regions")}</span>
            <SearchableMultiSelect
              options={topRegions}
              getId={(region) => region.code}
              getLabel={(region) => `${region.name} (${region.short})`}
              values={cantons}
              onChange={setCantons}
              disabled={busy || !options}
              emptySelectionLabel={t("regionsNone")}
            />
            <span className="field-help">{t("regionsHelp")}</span>
          </label>
        </div>

        {cantons.length ? (
          <div className="two-col holiday-fields">
            <label className="field-stack">
              <span className="field-label">{t("locals")}</span>
              <SearchableMultiSelect
                options={localRegions}
                getId={(region) => region.code}
                getLabel={(region) => `${region.name} · ${region.category}`}
                values={locals}
                onChange={setLocals}
                disabled={busy || localRegions.length === 0}
                emptySelectionLabel={t("localsNone")}
              />
              <span className="field-help">{t("localsHelp")}</span>
            </label>
            {kinds.school ? (
              <label className="field-stack">
                <span className="field-label">{t("groups")}</span>
                <SearchableMultiSelect
                  options={groupOptions}
                  getId={(group) => group.code}
                  getLabel={(group) => `${group.name} (${group.short})`}
                  values={groups}
                  onChange={(next) => { groupsTouched.current = true; setGroups(next); }}
                  disabled={busy || groupOptions.length === 0}
                  emptySelectionLabel={groupOptions.length ? t("groupsAll") : t("groupsNone")}
                />
                <span className="field-help">{t("groupsHelp")}</span>
              </label>
            ) : null}
          </div>
        ) : null}

        <fieldset className="external-sources-fieldset holiday-kinds" disabled={busy}>
          <legend className="field-label">{t("kinds")}</legend>
          {KINDS.map((kind) => (
            <Switch
              key={kind}
              checked={kinds[kind]}
              onChange={(checked) => setKinds((current) => ({ ...current, [kind]: checked }))}
              label={t(`kind.${kind}`)}
              help={t(`kindHelp.${kind}`)}
            />
          ))}
          {!anyKind ? <StatusBanner tone="warning" message={t("nothingSelected")} /> : null}
          {needsRegion ? <StatusBanner tone="warning" message={t("regionRequired")} /> : null}
        </fieldset>

        <fieldset className="external-sources-fieldset" disabled={busy}>
          <legend className="field-label">{t("mode")}</legend>
          <div className="external-sources-choices external-sources-choices-row">
            <ChoiceCard name={modeName} checked={mode === "info"} onSelect={() => setMode("info")} title={t("modeInfo")} description={t("modeInfoHint")} meta={tSources("recommended")} />
            <ChoiceCard name={modeName} checked={mode === "events"} onSelect={() => setMode("events")} title={t("modeEvents")} description={t("modeEventsHint")} />
          </div>
        </fieldset>

        <label className="field-stack">
          <span className="field-label">{t("name")}</span>
          <input type="text" value={name} onChange={(event) => { setName(event.target.value); setNameTouched(true); }} maxLength={200} disabled={busy} required />
        </label>

        <section className="holiday-preview" aria-labelledby={`${formId}-preview`} aria-busy={previewBusy}>
          <h3 className="external-sources-section-title" id={`${formId}-preview`}>{t("preview")}</h3>
          {preview ? (
            <>
              <div className="external-sources-kpis">
                {preview.years.map((year) => (
                  <StatTile key={year.year} label={String(year.year)} value={t("previewDays", { count: year.days })} hint={t("previewEvents", { count: year.events })} />
                ))}
              </div>
              {preview.items.length ? (
                <ul className="holiday-preview-list" aria-label={t("previewFirst")}>
                  {preview.items.map((item) => (
                    <li key={`${item.kind}-${item.starts_on}-${item.title}`}>
                      <span className="holiday-preview-date">{formatDateRange(item.starts_on, item.ends_on)}</span>
                      <span>{item.title}</span>
                      <span className="muted">{t(`kind.${item.kind}`)}{item.half_day ? ` · ${t("halfDay")}` : ""}</span>
                    </li>
                  ))}
                </ul>
              ) : <p className="muted">{t("previewEmpty")}</p>}
            </>
          ) : <p className="muted">{previewBusy ? t("previewLoading") : t("previewHint")}</p>}
          {connection?.modified_event_count ? <p className="field-help">{t("modifiedKept", { count: connection.modified_event_count })}</p> : null}
        </section>

        <p className="field-help holiday-license">{t("license")}</p>
        {error ? <StatusBanner tone="error" message={error} /> : null}
        <span className="visually-hidden" aria-live="polite">{preview ? t("previewAnnounce", { count: preview.total }) : ""}</span>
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
    <Modal open title={tSources("disconnectTitle")} description={t("disconnectDescription", { name: connection.display_name })} onClose={onClose}>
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
