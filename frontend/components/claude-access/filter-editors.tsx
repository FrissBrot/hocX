"use client";

import { useEffect, useMemo, useRef, useState } from "react";
import { useTranslations } from "next-intl";

import { ClaudeSwitch, useSourceLabel } from "@/components/claude-access/shared";
import { DateInput } from "@/components/ui/date-input";
import { SearchInput } from "@/components/ui/search-input";
import { SearchableMultiSelect } from "@/components/ui/searchable-select";
import { StatusBanner } from "@/components/ui/status-banner";
import { searchClaudeDocuments, searchClaudePhotos } from "@/lib/claude-access/api";
import { photoFilterIsEmpty } from "@/lib/claude-access/config";
import {
  CLAUDE_DEFAULT_PHOTO_SOURCES,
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

// Filter-Editoren des Assistenten «Claude verbinden» (Plan Abschnitt 6, Entscheide 5, 7, 9, 10, 11).
// Jede Änderung geht sofort an onChange; gespeichert wird erst am Ende des Assistenten.

type StringOption = { id: string; name: string };

/** Protokolle: nur abgeschlossene (fest), Vorlagen, Zeitraum, Namensmaskierung (Standard an). */
export function ProtocolFilterEditor({
  value,
  onChange,
  templates,
  forceMask,
}: {
  value: ProtocolFilter;
  onChange: (next: ProtocolFilter) => void;
  templates: ClaudeOption[];
  forceMask: boolean;
}) {
  const t = useTranslations("claudeAccess.filters");
  const tAccess = useTranslations("claudeAccess");
  const rangeInvalid = Boolean(value.date_from && value.date_to && value.date_from > value.date_to);
  return (
    <fieldset className="claude-filter" aria-describedby="claude-filter-protocols-final">
      <legend className="claude-filter-legend">{t("protocols.legend")}</legend>
      <p id="claude-filter-protocols-final" className="claude-filter-fixed">
        {t("protocols.onlyFinal")}
      </p>
      <div className="field-stack">
        <span className="field-label" id="claude-filter-templates-label">{t("protocols.templates")}</span>
        <SearchableMultiSelect<ClaudeOption, string>
          options={templates}
          getId={(option) => option.id}
          getLabel={(option) => option.name}
          values={value.template_ids}
          onChange={(ids) => onChange({ ...value, template_ids: ids })}
          emptySelectionLabel={t("protocols.allTemplates")}
          triggerProps={{ id: "claude-filter-templates-trigger", "aria-labelledby": "claude-filter-templates-label claude-filter-templates-trigger" }}
        />
        <span className="field-help">{t("protocols.templatesHelp")}</span>
      </div>
      <div className="two-col">
        <label className="field-stack">
          <span className="field-label">{t("dateFrom")}</span>
          <DateInput value={value.date_from} max={value.date_to ?? undefined} onChange={(next) => onChange({ ...value, date_from: next || null })} />
        </label>
        <label className="field-stack">
          <span className="field-label">{t("dateTo")}</span>
          <DateInput value={value.date_to} min={value.date_from ?? undefined} onChange={(next) => onChange({ ...value, date_to: next || null })} />
        </label>
      </div>
      {rangeInvalid ? <StatusBanner tone="warning" message={t("rangeInvalid")} /> : null}
      <ClaudeSwitch
        checked={forceMask ? true : value.mask_names}
        disabled={forceMask}
        onChange={(checked) => onChange({ ...value, mask_names: checked })}
        label={t("protocols.maskNames")}
        help={forceMask ? t("protocols.maskForced") : t("protocols.maskHelp")}
        note={tAccess("maskingLimits")}
      />
    </fieldset>
  );
}

/** Fotos: Alben, Quelle, Tags, Zeitraum und/oder Einzelauswahl; Originale nur, wenn der Verein sie erlaubt. */
export function PhotoFilterEditor({
  value,
  onChange,
  options,
  originalsAllowed,
  submissionNames = [],
}: {
  value: PhotoFilter;
  onChange: (next: PhotoFilter) => void;
  options: Pick<ClaudeFilterOptions, "albums" | "photo_sources" | "photo_tags">;
  originalsAllowed: boolean;
  /** Titel der unter «Abgaben» gewählten Abgaben (leer: Bereich aus oder nichts gewählt) */
  submissionNames?: string[];
}) {
  const t = useTranslations("claudeAccess.filters");
  const sourceLabel = useSourceLabel();
  const sourceOptions = useMemo<StringOption[]>(() => options.photo_sources.map((code) => ({ id: code, name: sourceLabel(code) })), [options.photo_sources, sourceLabel]);
  const tagOptions = useMemo<StringOption[]>(() => options.photo_tags.map((tag) => ({ id: tag, name: tag })), [options.photo_tags]);
  const albumOptions = useMemo(() => options.albums.map((album) => ({
        id: album.id,
        // photo_count steht im Vertrag, fehlt aber (noch) in der Backend-Antwort: dann nur der Name
        name: typeof album.photo_count === "number" ? t("photos.albumOption", { name: album.name, count: album.photo_count }) : album.name,
      })), [options.albums, t]);
  const rangeInvalid = Boolean(value.date_from && value.date_to && value.date_from > value.date_to);
  const unbounded = photoFilterIsEmpty(value);

  return (
    <fieldset className="claude-filter">
      <legend className="claude-filter-legend">{t("photos.legend")}</legend>
      <StatusBanner tone="warning" message={t("photos.minorsHint")} />
      <p className="muted claude-filter-lead">{t("photos.lead")}</p>
      <div className="field-stack">
        <span className="field-label" id="claude-filter-albums-label">{t("photos.albums")}</span>
        <SearchableMultiSelect<StringOption, string>
          options={albumOptions}
          getId={(option) => option.id}
          getLabel={(option) => option.name}
          values={value.album_ids}
          onChange={(ids) => onChange({ ...value, album_ids: ids })}
          emptySelectionLabel={t("photos.noAlbum")}
          triggerProps={{ id: "claude-filter-albums-trigger", "aria-labelledby": "claude-filter-albums-label claude-filter-albums-trigger" }}
        />
      </div>
      <ItemPicker
        selected={value.file_ids}
        onChange={(ids) => onChange({ ...value, file_ids: ids })}
        search={searchClaudePhotos}
        namespace="claudeAccess.filters.photos"
        idPrefix="claude-photo-picker"
      />
      <p className="field-help claude-filter-narrow">{t("photos.narrow")}</p>
      <div className="two-col">
        <div className="field-stack">
          <span className="field-label" id="claude-filter-sources-label">{t("photos.sources")}</span>
          <SearchableMultiSelect<StringOption, string>
            options={sourceOptions}
            getId={(option) => option.id}
            getLabel={(option) => option.name}
            values={value.sources}
            onChange={(ids) => onChange({ ...value, sources: ids })}
            emptySelectionLabel={t("photos.defaultSources", { names: CLAUDE_DEFAULT_PHOTO_SOURCES.map(sourceLabel).join(", ") })}
            triggerProps={{ id: "claude-filter-sources-trigger", "aria-labelledby": "claude-filter-sources-label claude-filter-sources-trigger" }}
          />
        </div>
        <div className="field-stack">
          <span className="field-label" id="claude-filter-tags-label">{t("photos.tags")}</span>
          <SearchableMultiSelect<StringOption, string>
            options={tagOptions}
            getId={(option) => option.id}
            getLabel={(option) => option.name}
            values={value.tags_any}
            onChange={(ids) => onChange({ ...value, tags_any: ids })}
            emptySelectionLabel={t("photos.anyTag")}
            triggerProps={{ id: "claude-filter-tags-trigger", "aria-labelledby": "claude-filter-tags-label claude-filter-tags-trigger" }}
          />
        </div>
      </div>
      <div className="two-col">
        <label className="field-stack">
          <span className="field-label">{t("dateFrom")}</span>
          <DateInput value={value.date_from} max={value.date_to ?? undefined} onChange={(next) => onChange({ ...value, date_from: next || null })} />
        </label>
        <label className="field-stack">
          <span className="field-label">{t("dateTo")}</span>
          <DateInput value={value.date_to} min={value.date_from ?? undefined} onChange={(next) => onChange({ ...value, date_to: next || null })} />
        </label>
      </div>
      <SubmissionSourceHint sources={value.sources} names={submissionNames} />
      {rangeInvalid ? <StatusBanner tone="warning" message={t("rangeInvalid")} /> : null}
      {unbounded ? <StatusBanner tone="warning" message={t("photos.unbounded")} /> : null}
      <ClaudeSwitch
        checked={originalsAllowed && value.allow_originals}
        disabled={!originalsAllowed}
        onChange={(checked) => onChange({ ...value, allow_originals: checked })}
        label={t("photos.originals")}
        help={originalsAllowed ? t("photos.originalsHelp") : t("photos.originalsNotAllowed")}
      />
      <CloudImportControl blocked={value.exclude_cloud_imports} onChange={(exclude_cloud_imports) => onChange({ ...value, exclude_cloud_imports })} />
    </fieldset>
  );
}

const SEARCH_DEBOUNCE_MS = 300;

type PickerNamespace = "claudeAccess.filters.photos" | "claudeAccess.filters.files";

/** Einzelauswahl (Fotos bzw. Dokumente): Suche, Treffer als Checkboxen, Auswahl als Liste. */
function ItemPicker({
  selected,
  onChange,
  search,
  namespace,
  idPrefix,
}: {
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
  // Namen der gewählten Fotos, soweit sie in einer Suche vorkamen (gespeicherte Auswahl kennt nur IDs)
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
          for (const photo of found) known.current.set(photo.id, photo);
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

  function label(photo: ClaudePhotoOption) {
    return photo.taken_at ? t("photoOption", { name: photo.name, date: formatDate(photo.taken_at) }) : photo.name;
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
          {results.map((photo) => (
            <li key={photo.id}>
              <label className="checkbox-row claude-photo-option">
                <input type="checkbox" checked={selected.includes(photo.id)} onChange={(event) => toggle(photo.id, event.target.checked)} />
                <span>{label(photo)}</span>
              </label>
            </li>
          ))}
        </ul>
      ) : query.trim().length >= 2 && !searching && !failed ? (
        <p className="muted">{t("noResults")}</p>
      ) : null}
      {selected.length > 0 ? (
        <div className="claude-photo-selected">
          <span className="field-help" aria-live="polite">{t("selectedCount", { count: selected.length })}</span>
          <ul className="claude-photo-selected-list">
            {selected.map((id) => {
              const photo = known.current.get(id);
              const name = photo ? label(photo) : t("unknownPhoto");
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

/** Namensmaskierung eines Bereichs (Standard an, vom Verein erzwingbar). */
/** Cloud-Importe (Google, Microsoft, Dropbox, WebDAV): standardmässig blockiert, gut sichtbar mit
 *  fester Statuszeile; Freigabe nur ausdrücklich, mit Warnung und Google-Hinweis (1.10.2). */
function CloudImportControl({ blocked, onChange }: { blocked: boolean; onChange: (blocked: boolean) => void }) {
  const t = useTranslations("claudeAccess.filters.cloudImports");
  return (
    <div className="section-stack">
      <p className="claude-filter-fixed">{blocked ? t("statusBlocked") : t("statusReleased")}</p>
      <ClaudeSwitch checked={!blocked} onChange={(released) => onChange(!released)} label={t("release")} help={t("releaseHelp")} />
      {blocked ? null : <StatusBanner tone="warning" message={t("warning")} />}
      {blocked ? null : <StatusBanner tone="warning" message={t("googleWarning")} />}
    </div>
  );
}

/** Quelle «Abgabebox» bei Fotos/Dateien liefert nur Dateien der unter «Abgaben» gewählten Abgaben
 *  (Backend: submissions.scope_for_sources, Security-Review 1.10 M2) - das sagt dieser Hinweis (1.10.2). */
function SubmissionSourceHint({ sources, names }: { sources: string[]; names: string[] }) {
  const t = useTranslations("claudeAccess.filters");
  if (!sources.includes("submission_upload")) return null;
  return names.length > 0
    ? <StatusBanner tone="neutral" message={t("submissionSource", { names: names.join(", ") })} />
    : <StatusBanner tone="warning" message={t("submissionSourceNone")} />;
}

function MaskSwitch({ value, forceMask, onChange, help }: { value: boolean; forceMask: boolean; onChange: (checked: boolean) => void; help: string }) {
  const t = useTranslations("claudeAccess.filters");
  const tAccess = useTranslations("claudeAccess");
  return (
    <ClaudeSwitch
      checked={forceMask ? true : value}
      disabled={forceMask}
      onChange={onChange}
      label={t("protocols.maskNames")}
      help={forceMask ? t("protocols.maskForced") : help}
      note={tAccess("maskingLimits")}
    />
  );
}

function TagSelect({ id, label, empty, tags, values, onChange }: {
  id: string;
  label: string;
  empty: string;
  tags: string[];
  values: string[];
  onChange: (next: string[]) => void;
}) {
  const options = useMemo<StringOption[]>(() => tags.map((tag) => ({ id: tag, name: tag })), [tags]);
  return (
    <div className="field-stack">
      <span className="field-label" id={`${id}-label`}>{label}</span>
      <SearchableMultiSelect<StringOption, string>
        options={options}
        getId={(option) => option.id}
        getLabel={(option) => option.name}
        values={values}
        onChange={onChange}
        emptySelectionLabel={empty}
        triggerProps={{ id: `${id}-trigger`, "aria-labelledby": `${id}-label ${id}-trigger` }}
      />
    </div>
  );
}

function DateRange({ from, to, onChange }: { from: string | null; to: string | null; onChange: (from: string | null, to: string | null) => void }) {
  const t = useTranslations("claudeAccess.filters");
  const rangeInvalid = Boolean(from && to && from > to);
  return (
    <>
      <div className="two-col">
        <label className="field-stack">
          <span className="field-label">{t("dateFrom")}</span>
          <DateInput value={from} max={to ?? undefined} onChange={(next) => onChange(next || null, to)} />
        </label>
        <label className="field-stack">
          <span className="field-label">{t("dateTo")}</span>
          <DateInput value={to} min={from ?? undefined} onChange={(next) => onChange(from, next || null)} />
        </label>
      </div>
      {rangeInvalid ? <StatusBanner tone="warning" message={t("rangeInvalid")} /> : null}
    </>
  );
}

/** Pendenzen: nur eigene, nur offene (Standard), Tags; nie Bussen, nie aus Entwürfen. */
export function TodoFilterEditor({ value, onChange, tags, forceMask }: {
  value: TodoFilter;
  onChange: (next: TodoFilter) => void;
  tags: string[];
  forceMask: boolean;
}) {
  const t = useTranslations("claudeAccess.filters.todos");
  return (
    <fieldset className="claude-filter">
      <legend className="claude-filter-legend">{t("legend")}</legend>
      <p className="claude-filter-fixed">{t("fixed")}</p>
      <ClaudeSwitch checked={value.only_open} onChange={(only_open) => onChange({ ...value, only_open })} label={t("onlyOpen")} help={t("onlyOpenHelp")} />
      <ClaudeSwitch checked={value.only_mine} onChange={(only_mine) => onChange({ ...value, only_mine })} label={t("onlyMine")} help={t("onlyMineHelp")} />
      <TagSelect id="claude-filter-todo-tags" label={t("tags")} empty={t("anyTag")} tags={tags} values={value.tags_any}
        onChange={(tags_any) => onChange({ ...value, tags_any })} />
      <MaskSwitch value={value.mask_names} forceMask={forceMask} onChange={(mask_names) => onChange({ ...value, mask_names })} help={t("maskHelp")} />
    </fieldset>
  );
}

/** Termine: Zeitraum und Tags; Personenlisten nie (nur die Anzahl). */
export function EventFilterEditor({ value, onChange, tags, forceMask }: {
  value: EventFilter;
  onChange: (next: EventFilter) => void;
  tags: string[];
  forceMask: boolean;
}) {
  const t = useTranslations("claudeAccess.filters.events");
  return (
    <fieldset className="claude-filter">
      <legend className="claude-filter-legend">{t("legend")}</legend>
      <p className="claude-filter-fixed">{t("fixed")}</p>
      <DateRange from={value.date_from} to={value.date_to} onChange={(date_from, date_to) => onChange({ ...value, date_from, date_to })} />
      <TagSelect id="claude-filter-event-tags" label={t("tags")} empty={t("anyTag")} tags={tags} values={value.tags_any}
        onChange={(tags_any) => onChange({ ...value, tags_any })} />
      <MaskSwitch value={value.mask_names} forceMask={forceMask} onChange={(mask_names) => onChange({ ...value, mask_names })} help={t("maskHelp")} />
    </fieldset>
  );
}

/** Dateien: nur Dokumente als Text; Quelle, Tags, Zeitraum und/oder Einzelauswahl; Cloud-Importe standardmässig blockiert. */
export function FileFilterEditor({ value, onChange, options, forceMask, submissionNames = [] }: {
  value: FileFilter;
  onChange: (next: FileFilter) => void;
  options: Pick<ClaudeFilterOptions, "file_sources" | "file_tags">;
  forceMask: boolean;
  /** Titel der unter «Abgaben» gewählten Abgaben (leer: Bereich aus oder nichts gewählt) */
  submissionNames?: string[];
}) {
  const t = useTranslations("claudeAccess.filters.files");
  const sourceLabel = useSourceLabel();
  const sourceOptions = useMemo<StringOption[]>(
    () => (options.file_sources ?? []).map((code) => ({ id: code, name: sourceLabel(code) })),
    [options.file_sources, sourceLabel],
  );
  return (
    <fieldset className="claude-filter">
      <legend className="claude-filter-legend">{t("legend")}</legend>
      <p className="claude-filter-fixed">{t("fixed")}</p>
      <ItemPicker
        selected={value.file_ids}
        onChange={(ids) => onChange({ ...value, file_ids: ids })}
        search={searchClaudeDocuments}
        namespace="claudeAccess.filters.files"
        idPrefix="claude-file-picker"
      />
      <p className="field-help claude-filter-narrow">{t("narrow")}</p>
      <div className="two-col">
        <div className="field-stack">
          <span className="field-label" id="claude-filter-file-sources-label">{t("sources")}</span>
          <SearchableMultiSelect<StringOption, string>
            options={sourceOptions}
            getId={(option) => option.id}
            getLabel={(option) => option.name}
            values={value.sources}
            onChange={(ids) => onChange({ ...value, sources: ids })}
            emptySelectionLabel={t("defaultSources")}
            triggerProps={{ id: "claude-filter-file-sources-trigger", "aria-labelledby": "claude-filter-file-sources-label claude-filter-file-sources-trigger" }}
          />
          <span className="field-help">{t("sourcesHelp")}</span>
        </div>
        <TagSelect id="claude-filter-file-tags" label={t("tags")} empty={t("anyTag")} tags={options.file_tags ?? []} values={value.tags_any}
          onChange={(tags_any) => onChange({ ...value, tags_any })} />
      </div>
      <SubmissionSourceHint sources={value.sources} names={submissionNames} />
      <CloudImportControl blocked={value.exclude_cloud_imports} onChange={(exclude_cloud_imports) => onChange({ ...value, exclude_cloud_imports })} />
      <DateRange from={value.date_from} to={value.date_to} onChange={(date_from, date_to) => onChange({ ...value, date_from, date_to })} />
      <MaskSwitch value={value.mask_names} forceMask={forceMask} onChange={(mask_names) => onChange({ ...value, mask_names })} help={t("maskHelp")} />
    </fieldset>
  );
}

/** Abgaben: nur einzeln gewählte Aufträge (Pflicht) - Inhalte stammen oft von Aussenstehenden. */
export function SubmissionFilterEditor({ value, onChange, assignments, forceMask }: {
  value: SubmissionFilter;
  onChange: (next: SubmissionFilter) => void;
  assignments: ClaudeOption[];
  forceMask: boolean;
}) {
  const t = useTranslations("claudeAccess.filters.submissions");
  return (
    <fieldset className="claude-filter">
      <legend className="claude-filter-legend">{t("legend")}</legend>
      <StatusBanner tone="warning" message={t("outsidersHint")} />
      <div className="field-stack">
        <span className="field-label" id="claude-filter-assignments-label">{t("assignments")}</span>
        <SearchableMultiSelect<ClaudeOption, string>
          options={assignments}
          getId={(option) => option.id}
          getLabel={(option) => option.name}
          values={value.assignment_ids}
          onChange={(ids) => onChange({ ...value, assignment_ids: ids })}
          emptySelectionLabel={t("noneSelected")}
          triggerProps={{ id: "claude-filter-assignments-trigger", "aria-labelledby": "claude-filter-assignments-label claude-filter-assignments-trigger" }}
        />
        <span className="field-help">{t("assignmentsHelp")}</span>
      </div>
      {value.assignment_ids.length === 0 ? <StatusBanner tone="warning" message={t("required")} /> : null}
      <MaskSwitch value={value.mask_names} forceMask={forceMask} onChange={(mask_names) => onChange({ ...value, mask_names })} help={t("maskHelp")} />
    </fieldset>
  );
}
