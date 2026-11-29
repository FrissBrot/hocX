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
  type PhotoFilter,
  type ProtocolFilter,
} from "@/lib/claude-access/types";

/** Namensmaskierung Standard an (Entscheid 5). */
export function defaultProtocolFilter(): ProtocolFilter {
  return { template_ids: [], date_from: null, date_to: null, mask_names: true };
}

export function defaultPhotoFilter(): PhotoFilter {
  return { album_ids: [], file_ids: [], sources: [], tags_any: [], date_from: null, date_to: null, allow_originals: false };
}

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
  if (area === "protocols") next.protocols = config.protocols ?? defaultProtocolFilter();
  if (area === "photos") next.photos = config.photos ?? defaultPhotoFilter();
  return next;
}

type Limits = Pick<ClaudeAccessMe, "areas_allowed" | "allow_photo_originals" | "force_name_masking">;

/** Konfiguration auf die Obergrenze kürzen (Bereiche, Originale, Maskierung) - Bearbeiten einer
 * Verbindung, die der Verein seither eingeschränkt hat. */
export function clampConfig(config: ClaudeConnectionConfig, limits: Limits): ClaudeConnectionConfig {
  const next: ClaudeConnectionConfig = { schema_version: 1 };
  if (config.protocols && limits.areas_allowed.includes("protocols")) {
    next.protocols = { ...config.protocols, mask_names: limits.force_name_masking ? true : config.protocols.mask_names };
  }
  if (config.photos && limits.areas_allowed.includes("photos")) {
    next.photos = { ...config.photos, allow_originals: limits.allow_photo_originals ? config.photos.allow_originals : false };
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

export type ConfigProblem = "no_area" | "protocols_range" | "photos_range";

/** Prüft die Konfiguration vor dem Speichern (das Backend prüft dasselbe mit extra="forbid"). */
export function configProblems(config: ClaudeConnectionConfig): ConfigProblem[] {
  const problems: ConfigProblem[] = [];
  if (configAreas(config).length === 0) problems.push("no_area");
  const p = config.protocols;
  if (p?.date_from && p.date_to && p.date_from > p.date_to) problems.push("protocols_range");
  const f = config.photos;
  if (f?.date_from && f.date_to && f.date_from > f.date_to) problems.push("photos_range");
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
  options: Pick<ClaudeFilterOptions, "templates" | "albums"> | null,
): ClaudeConfigSummary {
  const nameOf = (list: Array<{ id: string; name: string }> | undefined, id: string) => list?.find((item) => item.id === id)?.name ?? null;
  const known = (names: Array<string | null>) => names.filter((name): name is string => Boolean(name));
  const summary: ClaudeConfigSummary = { areas: configAreas(config) };
  if (config.protocols) {
    const p = config.protocols;
    summary.protocols = {
      templates: known(p.template_ids.map((id) => nameOf(options?.templates, id))),
      date_from: p.date_from,
      date_to: p.date_to,
      mask_names: p.mask_names,
    };
  }
  if (config.photos) {
    const f = config.photos;
    summary.photos = {
      albums: known(f.album_ids.map((id) => nameOf(options?.albums, id))),
      selected_photo_count: f.file_ids.length,
      sources: f.sources,
      tags_any: f.tags_any,
      date_from: f.date_from,
      date_to: f.date_to,
      allow_originals: f.allow_originals,
    };
  }
  return summary;
}
