// Reine Hilfsfunktionen zur Verbindungs-Konfiguration (ohne React, ohne Übersetzung).

import {
  CLAUDE_AREAS,
  CLAUDE_DEFAULT_EXPIRY_DAYS,
  CLAUDE_MAX_EXPIRY_DAYS,
  type ClaudeAccessMe,
  type ClaudeArea,
  type ClaudeConfigSummary,
  type ClaudeConnection,
  type ClaudeConnectionConfig,
  type ClaudeFilterOptions,
  type EventFilter,
  type FileFilter,
  type PhotoFilter,
  type ProtocolFilter,
  type SubmissionFilter,
  type TodoFilter,
} from "@/lib/claude-access/types";

/** Namensmaskierung Standard an (Entscheid 5). */
export function defaultProtocolFilter(): ProtocolFilter {
  return { template_ids: [], all_templates: false, date_from: null, date_to: null, mask_names: true };
}

export function defaultPhotoFilter(): PhotoFilter {
  return { album_ids: [], file_ids: [], all_photos: false, sources: [], tags_any: [], date_from: null, date_to: null, allow_originals: false, exclude_cloud_imports: true };
}

export function defaultTodoFilter(): TodoFilter {
  return { only_mine: false, only_open: true, tags_any: [], all_todos: false, mask_names: true };
}

export function defaultEventFilter(): EventFilter {
  return { date_from: null, date_to: null, tags_any: [], all_events: false, mask_names: true };
}

export function defaultFileFilter(): FileFilter {
  return { sources: [], tags_any: [], file_ids: [], all_files: false, date_from: null, date_to: null, mask_names: true, exclude_cloud_imports: true };
}

/** Abgaben: keine Vorauswahl - mindestens ein Auftrag muss gewählt werden (Plan 3). */
export function defaultSubmissionFilter(): SubmissionFilter {
  return { assignment_ids: [], mask_names: true };
}

const DEFAULT_FILTERS: { [K in ClaudeArea]: () => NonNullable<ClaudeConnectionConfig[K]> } = {
  protocols: defaultProtocolFilter,
  photos: defaultPhotoFilter,
  files: defaultFileFilter,
  submissions: defaultSubmissionFilter,
  todos: defaultTodoFilter,
  events: defaultEventFilter,
};

function setFilter<K extends ClaudeArea>(target: ClaudeConnectionConfig, area: K, value: ClaudeConnectionConfig[K]): void {
  target[area] = value;
}

/** Bereiche mit eigener Namensmaskierung (Fotos haben keine Namen im Text). */
const MASKED_AREAS = ["protocols", "files", "submissions", "todos", "events"] as const;

export function emptyConfig(): ClaudeConnectionConfig {
  return { schema_version: 1 };
}

/** Bereiche, die in der Konfiguration eingeschaltet sind (feste Reihenfolge). */
export function configAreas(config: ClaudeConnectionConfig): ClaudeArea[] {
  return CLAUDE_AREAS.filter((area) => Boolean(config[area]));
}

/** Bereich ein- oder ausschalten; beim Einschalten mit Standardfilter. */
export function toggleArea(config: ClaudeConnectionConfig, area: ClaudeArea, on: boolean): ClaudeConnectionConfig {
  const next: ClaudeConnectionConfig = { ...config };
  if (!on) {
    delete next[area];
    return next;
  }
  setFilter(next, area, config[area] ?? DEFAULT_FILTERS[area]());
  return next;
}

type Limits = Pick<ClaudeAccessMe, "areas_allowed" | "allow_photo_originals" | "force_name_masking">;

/** Konfiguration auf die Obergrenze kürzen (Bereiche, Originale, Maskierung) - Bearbeiten einer
 * Verbindung, die der Verein seither eingeschränkt hat. */
export function clampConfig(config: ClaudeConnectionConfig, limits: Limits): ClaudeConnectionConfig {
  const stored = withDefaults(config);
  const next: ClaudeConnectionConfig = { schema_version: 1 };
  if (stored.protocols && limits.areas_allowed.includes("protocols")) {
    next.protocols = { ...stored.protocols, mask_names: limits.force_name_masking ? true : stored.protocols.mask_names };
  }
  if (stored.photos && limits.areas_allowed.includes("photos")) {
    next.photos = { ...stored.photos, allow_originals: limits.allow_photo_originals ? stored.photos.allow_originals : false };
  }
  for (const area of MASKED_AREAS) {
    if (area === "protocols") continue;
    const filter = stored[area];
    if (filter && limits.areas_allowed.includes(area)) {
      setFilter(next, area, { ...filter, mask_names: limits.force_name_masking ? true : filter.mask_names });
    }
  }
  return next;
}

/** Gespeicherte Konfiguration mit den Standardwerten des Backends (config_schema.py) ergänzen:
 * Verbindungen von vor 1.10.2 haben z. B. kein `exclude_cloud_imports` (Server: blockiert). Ohne
 * Ergänzung zeigte der Editor den Schalter «Cloud-Importe freigeben» als an, Speichern ohne Änderung
 * war kein Erweitern und die Freigabe blieb still aus (Bugfix 1.12). Die Standardfilter oben
 * entsprechen den Backend-Standardwerten. */
export function withDefaults(config: ClaudeConnectionConfig): ClaudeConnectionConfig {
  const next: ClaudeConnectionConfig = { ...config, schema_version: 1 };
  for (const area of CLAUDE_AREAS) {
    const filter = config[area];
    if (filter) setFilter(next, area, { ...DEFAULT_FILTERS[area](), ...filter } as NonNullable<ClaudeConnectionConfig[typeof area]>);
  }
  return next;
}

/** Fotos ganz ohne Eingrenzung = alle eigenen Fotos (Vertrag Abschnitt 0). */
export function photoFilterIsEmpty(filter: PhotoFilter): boolean {
  return (
    filter.album_ids.length === 0 &&
    filter.file_ids.length === 0 &&
    filter.sources.length === 0 &&
    filter.tags_any.length === 0 &&
    !filter.date_from &&
    !filter.date_to
  );
}

export type ConfigProblem =
  | "no_area"
  | "protocols_range"
  | "photos_range"
  | "events_range"
  | "files_range"
  | "submissions_none"
  | `${Exclude<ClaudeArea, "submissions">}_no_release`;

/**
 * 1.11, Standard «nichts»: gibt der Bereich etwas frei? Nur eine ausdrückliche Auswahl (Vorlagen,
 * Alben/Einzelfotos, «nur meine»/Tags, Termin-Tags, einzelne Dateien, gewählte Abgaben) oder
 * «alle …». Quelle, Tags (bei Fotos/Dateien) und Zeitraum grenzen nur ein. Gleiche Regel wie
 * `has_release` im Backend (config_schema.py).
 */
export function areaHasRelease(config: ClaudeConnectionConfig, area: ClaudeArea): boolean {
  switch (area) {
    case "protocols":
      return Boolean(config.protocols && (config.protocols.all_templates || config.protocols.template_ids.length > 0));
    case "photos":
      return Boolean(config.photos && (config.photos.all_photos || config.photos.album_ids.length > 0 || config.photos.file_ids.length > 0));
    case "todos":
      return Boolean(config.todos && (config.todos.all_todos || config.todos.only_mine || config.todos.tags_any.length > 0));
    case "events":
      return Boolean(config.events && (config.events.all_events || config.events.tags_any.length > 0));
    case "files":
      return Boolean(config.files && (config.files.all_files || config.files.file_ids.length > 0));
    case "submissions":
      return Boolean(config.submissions && config.submissions.assignment_ids.length > 0);
  }
}

/** Prüft die Konfiguration vor dem Speichern (das Backend prüft dasselbe mit extra="forbid"). */
export function configProblems(config: ClaudeConnectionConfig): ConfigProblem[] {
  const problems: ConfigProblem[] = [];
  if (configAreas(config).length === 0) problems.push("no_area");
  const p = config.protocols;
  if (p?.date_from && p.date_to && p.date_from > p.date_to) problems.push("protocols_range");
  const f = config.photos;
  if (f?.date_from && f.date_to && f.date_from > f.date_to) problems.push("photos_range");
  const e = config.events;
  if (e?.date_from && e.date_to && e.date_from > e.date_to) problems.push("events_range");
  const d = config.files;
  if (d?.date_from && d.date_to && d.date_from > d.date_to) problems.push("files_range");
  if (config.submissions && config.submissions.assignment_ids.length === 0) problems.push("submissions_none");
  for (const area of ["protocols", "photos", "todos", "events", "files"] as const) {
    if (config[area] && !areaHasRelease(config, area)) problems.push(`${area}_no_release`);
  }
  return problems;
}

/** Wählbare Laufzeiten bis zur Vereinsgrenze (Standard 90, höchstens 365 Tage). */
export function expiryChoices(maxDays: number): number[] {
  const cap = Math.max(1, Math.min(maxDays || CLAUDE_MAX_EXPIRY_DAYS, CLAUDE_MAX_EXPIRY_DAYS));
  const base = [30, 90, 180, 365].filter((days) => days <= cap);
  return base.includes(cap) ? base : [...base, cap];
}

export function defaultExpiry(maxDays: number, preferred: number = CLAUDE_DEFAULT_EXPIRY_DAYS): number {
  const choices = expiryChoices(maxDays);
  if (choices.includes(preferred)) return preferred;
  return choices.filter((days) => days <= preferred).pop() ?? choices[0];
}

/** Zählt gegen die Höchstzahl: vorbereitete und aktive Verbindungen (`status`, nicht berechnet). */
export function openConnections(connections: ClaudeConnection[]): ClaudeConnection[] {
  return connections.filter((connection) => connection.status === "pending" || connection.status === "active");
}

export function canAddConnection(connections: ClaudeConnection[], maxConnections: number): boolean {
  return openConnections(connections).length < maxConnections;
}

/** «Neu verbinden» anbieten: Zeitfenster abgelaufen oder nach Passwortwechsel/«überall abmelden». */
export function needsPrepare(connection: Pick<ClaudeConnection, "effective_status" | "restriction_reasons">): boolean {
  return connection.effective_status === "pending_expired" || connection.restriction_reasons.includes("session_revoked");
}

/**
 * Rücksprung nach der Zustimmung (Vertrag Abschnitt 3): approve und deny liefern beide
 * `redirect_url` = https://<connector_host>/oauth/authorize/complete. Erlaubt ist nur https auf genau
 * diesen Host aus `consent/inspect` (kein offener Redirect, auch nicht auf den Redirect-Host des
 * Clients - dorthin leitet erst der Connector). Ohne bekannten Connector-Host: nie.
 */
export function isSafeConsentRedirect(url: string, connectorHost: string | null | undefined): boolean {
  const expected = (connectorHost ?? "").trim().toLowerCase();
  if (!expected) return false;
  try {
    const parsed = new URL(url);
    if (parsed.protocol !== "https:") return false;
    if (parsed.username || parsed.password) return false;
    return parsed.host === expected;
  } catch {
    return false;
  }
}

/** Konfiguration (mit IDs) in die Wort-Zusammenfassung umrechnen, wie sie Verein und Zustimmung sehen. */
export function summaryFromConfig(
  config: ClaudeConnectionConfig,
  options: Pick<ClaudeFilterOptions, "templates" | "albums" | "assignments"> | null,
): ClaudeConfigSummary {
  const nameOf = (list: Array<{ id: string; name: string }> | undefined, id: string) => list?.find((item) => item.id === id)?.name ?? null;
  const known = (names: Array<string | null>) => names.filter((name): name is string => Boolean(name));
  const summary: ClaudeConfigSummary = { areas: configAreas(config) };
  if (config.protocols) {
    const p = config.protocols;
    summary.protocols = {
      templates: known(p.template_ids.map((id) => nameOf(options?.templates, id))),
      all_templates: p.all_templates,
      date_from: p.date_from,
      date_to: p.date_to,
      mask_names: p.mask_names,
    };
  }
  if (config.photos) {
    const f = config.photos;
    summary.photos = {
      albums: known(f.album_ids.map((id) => nameOf(options?.albums, id))),
      all_photos: f.all_photos,
      selected_photo_count: f.file_ids.length,
      sources: f.sources,
      tags_any: f.tags_any,
      date_from: f.date_from,
      date_to: f.date_to,
      allow_originals: f.allow_originals,
      exclude_cloud_imports: f.exclude_cloud_imports,
    };
  }
  if (config.todos) {
    const { all_todos, only_mine, only_open, tags_any, mask_names } = config.todos;
    summary.todos = { all_todos, only_mine, only_open, tags_any, mask_names };
  }
  if (config.events) {
    const { all_events, date_from, date_to, tags_any, mask_names } = config.events;
    summary.events = { all_events, date_from, date_to, tags_any, mask_names };
  }
  if (config.files) {
    const d = config.files;
    summary.files = {
      all_files: d.all_files,
      sources: d.sources,
      tags_any: d.tags_any,
      selected_file_count: d.file_ids.length,
      date_from: d.date_from,
      date_to: d.date_to,
      mask_names: d.mask_names,
      exclude_cloud_imports: d.exclude_cloud_imports,
    };
  }
  if (config.submissions) {
    summary.submissions = {
      assignments: known(config.submissions.assignment_ids.map((id) => nameOf(options?.assignments, id))),
      mask_names: config.submissions.mask_names,
    };
  }
  return summary;
}
