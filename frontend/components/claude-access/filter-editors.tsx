"use client";

import { ReactNode, useEffect, useId, useMemo, useRef, useState } from "react";
import { useTranslations } from "next-intl";

import { ClaudeIcon } from "@/components/claude-access/claude-icons";
import { ClaudeSwitch, useSourceLabel } from "@/components/claude-access/shared";
import { DateInput } from "@/components/ui/date-input";
import { SearchInput } from "@/components/ui/search-input";
import { SearchableMultiSelect } from "@/components/ui/searchable-select";
import { StatusBanner } from "@/components/ui/status-banner";
import { searchClaudeDocuments, searchClaudePhotos } from "@/lib/claude-access/api";
import {
  CLAUDE_DEFAULT_PHOTO_SOURCES,
  type ClaudeArea,
  type ClaudeFilterOptions,
  type ClaudeOption,
  type ClaudePhotoOption,
  type EventFilter,
  type FileFilter,
  type PhotoFilter,
  type ProtocolFilter,
  type SubmissionFilter,
  type TodoFilter,
} from "@/lib/claude-access/types";
import { formatDate } from "@/lib/utils/format";

// Filter-Editoren des Assistenten «Claude verbinden» (Plan Abschnitt 6, Entscheide 5, 7, 9, 10, 11;
// Design 2026-12-02 Schritt «Eingrenzen»): je Bereich ein Abschnitt mit Kopf (Bereich und Anzahl),
// festen Grenzen, Hinweisen und den Filtern. Jede Änderung geht sofort an onChange; gespeichert
// wird erst am Ende des Assistenten.

type StringOption = { id: string; name: string };

/** Bis zu so vielen Optionen erscheinen Chips, darüber die durchsuchbare Mehrfachauswahl. */
export const CHIP_LIMIT = 12;

/** Rahmen eines Bereichs: Kopf mit Icon, Name und Anzahl («41 Protokolle»), feste Grenze, Hinweis. */
function FilterSection({ area, count, fixed, warning, released = true, children }: {
  area: ClaudeArea;
  count?: string | null;
  fixed?: string;
  warning?: string;
  /** 1.11: gibt der Bereich (schon) etwas frei? Sonst Hinweis «noch nichts freigegeben» */
  released?: boolean;
  children: ReactNode;
}) {
  const tAccess = useTranslations("claudeAccess");
  const t = useTranslations("claudeAccess.filters");
  const titleId = useId();
  return (
    <section className="claude-filter" aria-labelledby={titleId} data-area={area}>
      <div className="claude-filter-head">
        <span className="claude-filter-icon"><ClaudeIcon name={area} size={17} /></span>
        <h4 id={titleId} className="claude-filter-title" tabIndex={-1}>{tAccess(`areas.${area}`)}</h4>
        {count ? <span className="claude-filter-count num">{count}</span> : null}
      </div>
      <div className="claude-filter-body">
        {fixed ? (
          <p className="claude-filter-fixed">
            <ClaudeIcon name="shield" size={14} />
            <span>{fixed}</span>
          </p>
        ) : null}
        {warning ? <StatusBanner tone="warning" message={warning} /> : null}
        {!released ? <p className="claude-filter-norelease" role="status">{t("noRelease")}</p> : null}
        {children}
      </div>
    </section>
  );
}

/**
 * Mehrfachauswahl als Chips (aria-pressed), bei vielen Optionen als SearchableMultiSelect.
 * `required`: Hinweis in Warnfarbe, solange nichts gewählt ist.
 */
function ChoiceChips({ label, options, values, onChange, help, required, empty }: {
  label: string;
  options: StringOption[];
  values: string[];
  onChange: (next: string[]) => void;
  help?: string;
  required?: string;
  /** Text im Auswahlfeld ohne Auswahl (nur bei vielen Optionen) */
  empty: string;
}) {
  const labelId = useId();
  const triggerId = useId();
  const missing = Boolean(required) && values.length === 0;
  const helpText = missing ? required : help;
  function toggle(id: string) {
    onChange(values.includes(id) ? values.filter((value) => value !== id) : [...values, id]);
  }
  return (
    <div className="field-stack">
      <span className="field-label" id={labelId}>{label}</span>
      {options.length > CHIP_LIMIT ? (
        <SearchableMultiSelect<StringOption, string>
          options={options}
          getId={(option) => option.id}
          getLabel={(option) => option.name}
          values={values}
          onChange={onChange}
          emptySelectionLabel={empty}
          triggerProps={{ id: triggerId, "aria-labelledby": `${labelId} ${triggerId}` }}
        />
      ) : options.length > 0 ? (
        <div className="claude-chips" role="group" aria-labelledby={labelId}>
          {options.map((option) => {
            const on = values.includes(option.id);
            return (
              <button key={option.id} type="button" className={on ? "claude-chip claude-chip-on" : "claude-chip"} aria-pressed={on} onClick={() => toggle(option.id)}>
                {on ? <ClaudeIcon name="check" size={13} strokeWidth={2.5} /> : null}
                {option.name}
              </button>
            );
          })}
        </div>
      ) : (
        <span className="muted">{empty}</span>
      )}
      {helpText ? <span className={missing ? "field-help claude-help-warning" : "field-help"}>{helpText}</span> : null}
    </div>
  );
}

function DateRange({ from, to, onChange }: { from: string | null; to: string | null; onChange: (from: string | null, to: string | null) => void }) {
  const t = useTranslations("claudeAccess.filters");
  const rangeInvalid = Boolean(from && to && from > to);
  return (
    <>
      <div className="two-col claude-date-range">
        <label className="field-stack">
          <span className="field-label">{t("dateFrom")}</span>
          <DateInput value={from} max={to ?? undefined} onChange={(next) => onChange(next || null, to)} />
        </label>
        <label className="field-stack">
          <span className="field-label">{t("dateTo")}</span>
          <DateInput value={to} min={from ?? undefined} onChange={(next) => onChange(from, next || null)} />
        </label>
      </div>
      {rangeInvalid ? <p className="field-help claude-help-warning" role="alert">{t("rangeInvalid")}</p> : null}
    </>
  );
}

/** Namensmaskierung eines Bereichs (Standard an, von der Organisation erzwingbar). */
function MaskSwitch({ value, forceMask, onChange, help }: { value: boolean; forceMask: boolean; onChange: (checked: boolean) => void; help: string }) {
  const t = useTranslations("claudeAccess.filters");
  const tAccess = useTranslations("claudeAccess");
  return (
    <ClaudeSwitch
      checked={forceMask ? true : value}
      onChange={onChange}
      label={t("protocols.maskNames")}
      help={forceMask ? t("protocols.maskForced") : help}
      note={tAccess("maskingLimits")}
      locked={forceMask ? t("lockedAlways") : undefined}
    />
  );
}

/**
 * 1.11, Standard «nichts»: bewusste Freigabe «alle …» als Schalter mit Warnung, wenn an. Ist sie
 * aus, wählt die Person einzelne Werte (darunter); leer heisst dann «nichts».
 */
function ReleaseAll({ checked, onChange, label, warning }: { checked: boolean; onChange: (value: boolean) => void; label: string; warning: string }) {
  const t = useTranslations("claudeAccess.filters");
  return (
    <div className="claude-release-all">
      <ClaudeSwitch checked={checked} onChange={onChange} label={label} help={checked ? undefined : t("allHelp")} />
      {checked ? <StatusBanner tone="warning" message={warning} /> : null}
    </div>
  );
}

function tagOptions(tags: string[] | undefined): StringOption[] {
  return (tags ?? []).map((tag) => ({ id: tag, name: tag }));
}

/** Protokolle: nur abgeschlossene (fest), Vorlagen, Zeitraum, Namensmaskierung (Standard an). */
export function ProtocolFilterEditor({ value, onChange, templates, forceMask, count }: {
  value: ProtocolFilter;
  onChange: (next: ProtocolFilter) => void;
  templates: ClaudeOption[];
  forceMask: boolean;
  count?: string | null;
}) {
  const t = useTranslations("claudeAccess.filters");
  return (
    <FilterSection area="protocols" count={count} fixed={t("protocols.onlyFinal")} released={value.all_templates || value.template_ids.length > 0}>
      <ReleaseAll checked={value.all_templates} label={t("protocols.all")} warning={t("protocols.allWarning")}
        onChange={(all_templates) => onChange({ ...value, all_templates, template_ids: [] })} />
      {!value.all_templates ? (
        <ChoiceChips label={t("protocols.templates")} options={templates} values={value.template_ids}
          onChange={(template_ids) => onChange({ ...value, template_ids })} help={t("protocols.templatesHelp")} empty={t("protocols.noTemplates")} />
      ) : null}
      <DateRange from={value.date_from} to={value.date_to} onChange={(date_from, date_to) => onChange({ ...value, date_from, date_to })} />
      <MaskSwitch value={value.mask_names} forceMask={forceMask} onChange={(mask_names) => onChange({ ...value, mask_names })} help={t("protocols.maskHelp")} />
    </FilterSection>
  );
}

/** Fotos: Alben und/oder Einzelauswahl, dann Quelle, Tags, Zeitraum; Originale nur, wenn erlaubt. */
export function PhotoFilterEditor({ value, onChange, options, originalsAllowed, count, submissionNames = [] }: {
  value: PhotoFilter;
  onChange: (next: PhotoFilter) => void;
  options: Pick<ClaudeFilterOptions, "albums" | "photo_sources" | "photo_tags">;
  originalsAllowed: boolean;
  count?: string | null;
  /** Titel der unter «Abgaben» gewählten Abgaben (leer: Bereich aus oder nichts gewählt) */
  submissionNames?: string[];
}) {
  const t = useTranslations("claudeAccess.filters");
  const sourceLabel = useSourceLabel();
  const sourceOptions = useMemo<StringOption[]>(() => options.photo_sources.map((code) => ({ id: code, name: sourceLabel(code) })), [options.photo_sources, sourceLabel]);
  const albumOptions = useMemo(() => options.albums.map((album) => ({
    id: album.id,
    name: typeof album.photo_count === "number" ? t("photos.albumOption", { name: album.name, count: album.photo_count }) : album.name,
  })), [options.albums, t]);
  const released = value.all_photos || value.album_ids.length > 0 || value.file_ids.length > 0;
  return (
    <FilterSection area="photos" count={count} fixed={t("photos.lead")} warning={t("photos.minorsHint")} released={released}>
      <ReleaseAll checked={value.all_photos} label={t("photos.all")} warning={t("photos.unbounded")}
        onChange={(all_photos) => onChange({ ...value, all_photos, album_ids: [], file_ids: [] })} />
      {!value.all_photos ? (
        <>
          <ChoiceChips label={t("photos.albums")} options={albumOptions} values={value.album_ids}
            onChange={(album_ids) => onChange({ ...value, album_ids })}
            help={value.album_ids.length > 0 ? t("photos.albumsHelp") : t("photos.noAlbum")} empty={t("photos.noAlbums")} />
          <ItemPicker selected={value.file_ids} onChange={(file_ids) => onChange({ ...value, file_ids })} search={searchClaudePhotos}
            namespace="claudeAccess.filters.photos" idPrefix="claude-photo-picker" />
        </>
      ) : null}
      <p className="claude-filter-sub">{t("photos.narrow")}</p>
      <ChoiceChips label={t("photos.sources")} options={sourceOptions} values={value.sources}
        onChange={(sources) => onChange({ ...value, sources })} help={t("photos.anySourceHelp")}
        empty={t("photos.defaultSources", { names: CLAUDE_DEFAULT_PHOTO_SOURCES.map(sourceLabel).join(", ") })} />
      <ChoiceChips label={t("photos.tags")} options={tagOptions(options.photo_tags)} values={value.tags_any}
        onChange={(tags_any) => onChange({ ...value, tags_any })} help={t("anyTagHelp")} empty={t("photos.anyTag")} />
      <DateRange from={value.date_from} to={value.date_to} onChange={(date_from, date_to) => onChange({ ...value, date_from, date_to })} />
      <SubmissionSourceHint sources={value.sources} names={submissionNames} />
      <ClaudeSwitch
        checked={originalsAllowed && value.allow_originals}
        onChange={(checked) => onChange({ ...value, allow_originals: checked })}
        label={t("photos.originals")}
        help={originalsAllowed ? t("photos.originalsHelp") : t("photos.originalsNotAllowed")}
        locked={originalsAllowed ? undefined : t("lockedOff")}
      />
      <CloudImportControl blocked={value.exclude_cloud_imports} onChange={(exclude_cloud_imports) => onChange({ ...value, exclude_cloud_imports })} />
    </FilterSection>
  );
}

const SEARCH_DEBOUNCE_MS = 300;

type PickerNamespace = "claudeAccess.filters.photos" | "claudeAccess.filters.files";

/** Einzelauswahl (Fotos bzw. Dokumente): Suche, Treffer als Checkboxen, Auswahl als Liste. */
function ItemPicker({ selected, onChange, search, namespace, idPrefix }: {
  selected: string[];
  onChange: (ids: string[]) => void;
  search: (term: string) => Promise<ClaudePhotoOption[]>;
  namespace: PickerNamespace;
  idPrefix: string;
}) {
  const t = useTranslations(namespace);
  const [query, setQuery] = useState("");
  const [results, setResults] = useState<ClaudePhotoOption[]>([]);
  const [searching, setSearching] = useState(false);
  const [failed, setFailed] = useState(false);
  // Namen der gewählten Einträge, soweit sie in einer Suche vorkamen (gespeicherte Auswahl kennt nur IDs)
  const known = useRef(new Map<string, ClaudePhotoOption>());

  useEffect(() => {
    const term = query.trim();
    if (term.length < 2) {
      setResults([]);
      setFailed(false);
      return;
    }
    let cancelled = false;
    const timer = window.setTimeout(() => {
      setSearching(true);
      search(term)
        .then((found) => {
          if (cancelled) return;
          for (const item of found) known.current.set(item.id, item);
          setResults(found);
          setFailed(false);
        })
        .catch(() => {
          if (!cancelled) setFailed(true);
        })
        .finally(() => {
          if (!cancelled) setSearching(false);
        });
    }, SEARCH_DEBOUNCE_MS);
    return () => {
      cancelled = true;
      window.clearTimeout(timer);
    };
  }, [query, search]);

  function toggle(id: string, on: boolean) {
    onChange(on ? [...selected.filter((item) => item !== id), id] : selected.filter((item) => item !== id));
  }

  function label(item: ClaudePhotoOption) {
    return item.taken_at ? t("photoOption", { name: item.name, date: formatDate(item.taken_at) }) : item.name;
  }

  return (
    <div className="field-stack claude-photo-picker">
      <span className="field-label" id={`${idPrefix}-label`}>{t("single")}</span>
      <SearchInput value={query} onChange={setQuery} placeholder={t("searchPlaceholder")} aria-labelledby={`${idPrefix}-label`} clearLabel={t("clearSearch")} />
      <span className="field-help">{t("singleHelp")}</span>
      {searching ? <p className="muted" role="status">{t("searching")}</p> : null}
      {failed ? <StatusBanner tone="error" message={t("searchFailed")} /> : null}
      {results.length > 0 ? (
        <ul className="claude-photo-results" aria-label={t("results")}>
          {results.map((item) => (
            <li key={item.id}>
              <label className="checkbox-row claude-photo-option">
                <input type="checkbox" checked={selected.includes(item.id)} onChange={(event) => toggle(item.id, event.target.checked)} />
                <span>{label(item)}</span>
              </label>
            </li>
          ))}
        </ul>
      ) : query.trim().length >= 2 && !searching && !failed ? (
        <p className="muted">{t("noResults")}</p>
      ) : null}
      {selected.length > 0 ? (
        <div className="claude-photo-selected">
          <span className="claude-photo-selected-count" aria-live="polite">{t("selectedCount", { count: selected.length })}</span>
          <ul className="claude-photo-selected-list">
            {selected.map((id) => {
              const item = known.current.get(id);
              const name = item ? label(item) : t("unknownPhoto");
              return (
                <li key={id} className="claude-photo-chip">
                  <span>{name}</span>
                  <button type="button" className="button-icon-soft button-icon-soft-sm" aria-label={t("remove", { name })} onClick={() => toggle(id, false)}>
                    ×
                  </button>
                </li>
              );
            })}
          </ul>
        </div>
      ) : null}
    </div>
  );
}

/** Cloud-Importe: standardmässig blockiert, gut sichtbar mit fester Statuszeile; Freigabe nur
 *  ausdrücklich und nur für Microsoft, Dropbox, WebDAV - Google nie (1.10.2). */
function CloudImportControl({ blocked: stored, onChange }: { blocked: boolean | undefined; onChange: (blocked: boolean) => void }) {
  const t = useTranslations("claudeAccess.filters.cloudImports");
  // Fehlt der Wert (Verbindung von vor 1.10.2), gilt wie im Backend «blockiert» (Bugfix 1.12)
  const blocked = stored !== false;
  return (
    <div className="section-stack">
      <p className="claude-filter-fixed">{blocked ? t("statusBlocked") : t("statusReleased")}</p>
      <ClaudeSwitch checked={!blocked} onChange={(released) => onChange(!released)} label={t("release")} help={t("releaseHelp")} />
      {blocked ? null : <StatusBanner tone="warning" message={t("warning")} />}
      <p className="field-help">{t("googleWarning")}</p>
    </div>
  );
}

/** Quelle «Abgabebox» bei Fotos/Dateien liefert nur Dateien der unter «Abgaben» gewählten Abgaben
 *  (Backend: submissions.scope_for_sources, Security-Review 1.10 M2) - das sagt dieser Hinweis (1.10.2). */
function SubmissionSourceHint({ sources, names }: { sources: string[]; names: string[] }) {
  const t = useTranslations("claudeAccess.filters");
  if (!sources.includes("submission_upload")) return null;
  return names.length > 0
    ? <StatusBanner tone="info" message={t("submissionSource", { names: names.join(", ") })} />
    : <StatusBanner tone="warning" message={t("submissionSourceNone")} />;
}

/** Pendenzen: nur eigene, nur offene (Standard), Tags; nie Bussen, nie aus Entwürfen. */
export function TodoFilterEditor({ value, onChange, tags, forceMask, count }: {
  value: TodoFilter;
  onChange: (next: TodoFilter) => void;
  tags: string[];
  forceMask: boolean;
  count?: string | null;
}) {
  const t = useTranslations("claudeAccess.filters.todos");
  const tFilters = useTranslations("claudeAccess.filters");
  return (
    <FilterSection area="todos" count={count} fixed={t("fixed")} released={value.all_todos || value.only_mine || value.tags_any.length > 0}>
      <ReleaseAll checked={value.all_todos} label={t("all")} warning={t("allWarning")}
        onChange={(all_todos) => onChange({ ...value, all_todos, only_mine: false, tags_any: [] })} />
      {!value.all_todos ? (
        <>
          <ClaudeSwitch checked={value.only_mine} onChange={(only_mine) => onChange({ ...value, only_mine })} label={t("onlyMine")} help={t("onlyMineHelp")} />
          <ChoiceChips label={t("tags")} options={tagOptions(tags)} values={value.tags_any} onChange={(tags_any) => onChange({ ...value, tags_any })}
            help={t("tagsHelp")} empty={tFilters("noTags")} />
        </>
      ) : null}
      <p className="claude-filter-sub">{tFilters("narrowAll")}</p>
      <ClaudeSwitch checked={value.only_open} onChange={(only_open) => onChange({ ...value, only_open })} label={t("onlyOpen")} help={t("onlyOpenHelp")} />
      <MaskSwitch value={value.mask_names} forceMask={forceMask} onChange={(mask_names) => onChange({ ...value, mask_names })} help={t("maskHelp")} />
    </FilterSection>
  );
}

/** Termine: Zeitraum und Tags; Personenlisten nie (nur die Anzahl). */
export function EventFilterEditor({ value, onChange, tags, forceMask, count }: {
  value: EventFilter;
  onChange: (next: EventFilter) => void;
  tags: string[];
  forceMask: boolean;
  count?: string | null;
}) {
  const t = useTranslations("claudeAccess.filters.events");
  const tFilters = useTranslations("claudeAccess.filters");
  return (
    <FilterSection area="events" count={count} fixed={t("fixed")} released={value.all_events || value.tags_any.length > 0}>
      <ReleaseAll checked={value.all_events} label={t("all")} warning={t("allWarning")}
        onChange={(all_events) => onChange({ ...value, all_events, tags_any: [] })} />
      {!value.all_events ? (
        <ChoiceChips label={t("tags")} options={tagOptions(tags)} values={value.tags_any} onChange={(tags_any) => onChange({ ...value, tags_any })}
          help={t("tagsHelp")} empty={tFilters("noTags")} />
      ) : null}
      <p className="claude-filter-sub">{tFilters("narrowAll")}</p>
      <DateRange from={value.date_from} to={value.date_to} onChange={(date_from, date_to) => onChange({ ...value, date_from, date_to })} />
      <MaskSwitch value={value.mask_names} forceMask={forceMask} onChange={(mask_names) => onChange({ ...value, mask_names })} help={t("maskHelp")} />
    </FilterSection>
  );
}

/** Dateien: nur Dokumente als Text; Einzelauswahl, dann Quelle, Tags, Zeitraum; Cloud-Importe nie. */
export function FileFilterEditor({ value, onChange, options, forceMask, count, submissionNames = [] }: {
  value: FileFilter;
  onChange: (next: FileFilter) => void;
  options: Pick<ClaudeFilterOptions, "file_sources" | "file_tags">;
  forceMask: boolean;
  count?: string | null;
  /** Titel der unter «Abgaben» gewählten Abgaben (leer: Bereich aus oder nichts gewählt) */
  submissionNames?: string[];
}) {
  const t = useTranslations("claudeAccess.filters.files");
  const tFilters = useTranslations("claudeAccess.filters");
  const sourceLabel = useSourceLabel();
  const sourceOptions = useMemo<StringOption[]>(
    () => (options.file_sources ?? []).map((code) => ({ id: code, name: sourceLabel(code) })),
    [options.file_sources, sourceLabel],
  );
  return (
    <FilterSection area="files" count={count} fixed={t("fixed")} released={value.all_files || value.file_ids.length > 0}>
      <ReleaseAll checked={value.all_files} label={t("all")} warning={t("allWarning")}
        onChange={(all_files) => onChange({ ...value, all_files, file_ids: [] })} />
      {!value.all_files ? (
        <ItemPicker selected={value.file_ids} onChange={(file_ids) => onChange({ ...value, file_ids })} search={searchClaudeDocuments}
          namespace="claudeAccess.filters.files" idPrefix="claude-file-picker" />
      ) : null}
      <p className="claude-filter-sub">{t("narrow")}</p>
      <ChoiceChips label={t("sources")} options={sourceOptions} values={value.sources} onChange={(sources) => onChange({ ...value, sources })}
        help={value.sources.length > 0 ? t("sourcesHelp") : t("defaultSources")} empty={t("defaultSources")} />
      <ChoiceChips label={t("tags")} options={tagOptions(options.file_tags)} values={value.tags_any} onChange={(tags_any) => onChange({ ...value, tags_any })}
        help={tFilters("anyTagHelp")} empty={t("anyTag")} />
      <SubmissionSourceHint sources={value.sources} names={submissionNames} />
      <CloudImportControl blocked={value.exclude_cloud_imports} onChange={(exclude_cloud_imports) => onChange({ ...value, exclude_cloud_imports })} />
      <DateRange from={value.date_from} to={value.date_to} onChange={(date_from, date_to) => onChange({ ...value, date_from, date_to })} />
      <MaskSwitch value={value.mask_names} forceMask={forceMask} onChange={(mask_names) => onChange({ ...value, mask_names })} help={t("maskHelp")} />
    </FilterSection>
  );
}

/** Abgaben: nur einzeln gewählte Aufträge (Pflicht) - Inhalte stammen oft von Aussenstehenden. */
export function SubmissionFilterEditor({ value, onChange, assignments, forceMask, count }: {
  value: SubmissionFilter;
  onChange: (next: SubmissionFilter) => void;
  assignments: ClaudeOption[];
  forceMask: boolean;
  count?: string | null;
}) {
  const t = useTranslations("claudeAccess.filters.submissions");
  return (
    <FilterSection area="submissions" count={count} fixed={t("assignmentsHelp")} warning={t("outsidersHint")}>
      <ChoiceChips label={t("assignments")} options={assignments} values={value.assignment_ids}
        onChange={(assignment_ids) => onChange({ ...value, assignment_ids })} required={t("required")} empty={t("noneSelected")} />
      <MaskSwitch value={value.mask_names} forceMask={forceMask} onChange={(mask_names) => onChange({ ...value, mask_names })} help={t("maskHelp")} />
    </FilterSection>
  );
}
