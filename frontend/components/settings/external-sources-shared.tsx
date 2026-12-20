"use client";

import { ReactNode } from "react";
import { useTranslations } from "next-intl";

import { ApiError } from "@/lib/api/client";
import { useHitobitoSourceName } from "@/lib/integrations/hitobito-source";

import { HITOBITO_ERRORS, HITOBITO_PROVIDER } from "./hitobito/hitobito-shared";

// Gemeinsame Typen, Konstanten und kleine Bausteine der Seite «Externe Quellen»
// (external-sources-settings.tsx, -connect.tsx, -dialogs.tsx). Design 2026-11-30.

export type ExternalProvider = {
  key: string;
  enabled: boolean;
  host: string;
  stored_available: boolean;
  default_interval_minutes: number;
  min_interval_minutes: number;
  max_interval_minutes: number;
};

export type AuthMode = "once" | "stored" | "file" | "none" | "token";

/** Einstellung einer Feiertags-Verbindung (OpenHolidays, backend HolidayConfigIn). */
export type HolidayConfig = {
  country: string;
  regions: string[];
  groups: string[];
  public: boolean;
  school: boolean;
  optional: boolean;
  bank: boolean;
  mode: "info" | "events";
  language: string | null;
  /** Termine voraus laden: null = Standard (bis Ende übernächstes Jahr), sonst Monate ab heute */
  months_ahead: number | null;
};

export const HOLIDAY_MONTHS_AHEAD = [3, 6, 12, 18, 24] as const;

/** Nur hitobito (Mitglieder): Instanz, Ebene, Auswahl und Zähler (backend PeopleStatusRead). */
export type PeopleStatus = {
  instance: string;
  layer_group_id: string | null;
  layer_name: string | null;
  group_ids: string[];
  role_types: string[];
  linked: number;
  ignored: number;
  pending: number;
  conflicts: number;
  /** 1.12.2: davon ausgetreten bzw. fehlen im letzten Abruf (Austritt noch nicht übernommen) */
  exited?: number;
  missing?: number;
  /** P6 (1.18): übernommene Kontaktfelder (ab Werk alle aus) */
  person_fields?: HitobitoPersonFields;
  /** P6 (1.18): Rollen → Funktion je Verbindung */
  roles_to_function?: HitobitoRolesToFunction;
  /** P6 (1.18): Ist die Funktions-Liste an einen Lesekreis gebunden? (Einschalten dann mit Kreis-Recht) */
  function_circle_bound?: boolean;
};

/** P6 (1.18): die vier Schalter «Personenangaben übernehmen» (ab Werk alle aus). */
export type HitobitoPersonFields = {
  nickname: boolean;
  address: boolean;
  phone: boolean;
  birthdate: boolean;
};

/** P6 (1.18): Rollen als Funktion. ``include`` = gezählte Rollentypen (leer = alle), ``merge`` = Rollentyp → Ziel. */
export type HitobitoRolesToFunction = {
  enabled: boolean;
  include: string[];
  merge: Record<string, string>;
};

export type ExternalSource = {
  id: string;
  external_id: string;
  title: string;
  url: string | null;
  enabled: boolean;
  marker_count: number;
  last_success_at: string | null;
  last_error_code: string | null;
  first_starts_at?: string | null;
  last_ends_at?: string | null;
};

export type ExternalConnection = {
  id: string;
  provider: string;
  display_name: string;
  status: string;
  auth_mode: AuthMode;
  instance_host: string;
  account_label: string | null;
  has_stored_password: boolean;
  consent_at: string | null;
  sync_interval_minutes: number;
  next_sync_at: string | null;
  last_attempt_at: string | null;
  last_success_at: string | null;
  last_error_code: string | null;
  paused_at: string | null;
  created_at: string;
  created_by_name: string | null;
  is_own: boolean;
  sources: ExternalSource[];
  /** Zugeordnete Fotos (nur sichtbare); null ohne «Fotos ansehen» */
  photo_count?: number | null;
  /** Nur OpenHolidays: Einstellung, verknüpfte und davon von Hand geänderte Termine */
  holiday_config?: HolidayConfig | null;
  event_count?: number | null;
  modified_event_count?: number | null;
  /** Nur hitobito: Ebene, Auswahl und Zähler */
  people?: PeopleStatus | null;
};

/** Nächster Eintrag einer Verbindung (GET /api/integrations/connections/{id}/upcoming, heute nur
 * Feiertage & Schulferien). */
export type UpcomingEntry = { title: string; starts_on: string; ends_on: string; modified: boolean };

export type SyncResult = { connection: ExternalConnection; created: number; updated: number; deleted: number; unchanged: number; kept?: number };
export type CampOption = { external_id: string; title: string; url: string | null };
export type ErrorText = (error: unknown, fallback: string) => string;

/** Was ein Anbieter nach hocX bringt: Aktivitäten (Zeitmarker für Fotos) oder Termine. Die Seite
 * gliedert die Verbindungen danach in eigene Tabellen. */
export type ProviderKind = "activities" | "events" | "members";

/** Anbieter mit eigener Oberfläche (Texte unter `providers.<key>`). Ein weiterer Anbieter kommt hier,
 * in den Übersetzungen und mit eigenen Schritten im Verbinden-Ablauf dazu
 * (external-sources-connect.tsx); die Seite listet nur Anbieter, die das Backend meldet. */
export const PROVIDER_UI: Record<string, { kind: ProviderKind }> = {
  ecamp3: { kind: "activities" },
  openholidays: { kind: "events" },
  hitobito: { kind: "members" },
};
export const KNOWN_PROVIDERS = new Set(Object.keys(PROVIDER_UI));
export const PROVIDER_KINDS: ProviderKind[] = ["members", "activities", "events"];

export function kindOf(provider: string): ProviderKind | null {
  return PROVIDER_UI[provider]?.kind ?? null;
}

/** Anbieter ohne Anmeldung (öffentliche API, eigener Einrichtungsdialog). */
export const HOLIDAY_PROVIDER = "openholidays";

// Anmeldung und Abgleich bei eCamp können länger dauern als der Standard von 15 s.
export const SYNC_TIMEOUT_MS = 90_000;
export const INTERVALS = [60, 180, 360, 720, 1440];
export const MAX_UPLOAD_FILES = 3;

// Fehlercodes des Backends (detail.code), für die es einen eigenen Text gibt (errors.<code>).
export const KNOWN_ERRORS = new Set([
  "access_denied", "auth_failed", "auth_failed_paused", "bad_request", "bad_response", "consent_required", "creator_no_permission",
  "creator_removed", "credentials_incomplete", "credentials_required", "file_count", "file_missing_activities", "file_not_json",
  "file_other_camp", "file_too_large", "file_unknown", "file_unknown_camp", "instance_changed", "invalid_auth_mode", "invalid_camp_url",
  "login_rejected", "name_required", "network", "not_found", "paused_reenter_password", "provider_disabled", "rejected_after_login",
  "secret_storage_unavailable", "server_error", "sync_running", "too_many_markers", "upload_required",
]);

// Fehlercodes für Feiertags-Verbindungen (OpenHolidays) mit eigenem Text (holidays.errors.<code>);
// sie haben Vorrang, weil die allgemeinen Texte von eCamp sprechen.
export const HOLIDAY_ERRORS = new Set([
  "bad_request", "bad_response", "creator_no_permission", "instance_changed", "internal", "invalid_config", "invalid_country", "invalid_groups", "invalid_mode",
  "invalid_regions", "name_required", "network", "not_found", "not_supported", "nothing_selected", "provider_disabled", "region_required",
  "server_error", "sync_running", "throttled", "too_many_connections", "too_many_records",
]);

/** Gespeichertes Passwort fehlt oder wurde nach einer Ablehnung gelöscht: erst neu eingeben. */
export function needsPassword(connection: ExternalConnection): boolean {
  return connection.auth_mode === "stored" && (!connection.has_stored_password || connection.status !== "active");
}

export type ConnectionState = { key: string; variant: "success" | "warning" | "danger" | "info" | "neutral" };

/** Zustand für Tabelle und Seitenleiste: läuft gerade, Anbieter ausgeschaltet, Status der Verbindung,
 * oder aktiv mit Fehler beim letzten Versuch. Schlüssel unter `status.<key>`. */
export function connectionState(connection: ExternalConnection, providerEnabled: boolean, busy: boolean): ConnectionState {
  if (busy) return { key: "syncing", variant: "info" };
  if (!providerEnabled) return { key: "disabled", variant: "neutral" };
  switch (connection.status) {
    case "active":
      return connection.last_error_code ? { key: "lastFailed", variant: "warning" } : { key: "active", variant: "success" };
    case "needs_reauth":
      return { key: "needs_reauth", variant: "warning" };
    case "paused":
      return { key: "paused", variant: "warning" };
    case "error":
      return { key: "error", variant: "danger" };
    case "disabled":
      return { key: "disabled", variant: "neutral" };
    default:
      return { key: "unknown", variant: "neutral" };
  }
}

/** Fehlertext zum Code einer Verbindung (Feiertage zuerst, weil die allgemeinen Texte von eCamp sprechen). */
export function useConnectionErrorText(): (provider: string, code: string | null, source?: string) => string {
  const t = useTranslations("tenantSettings.externalSources");
  const sourceName = useHitobitoSourceName();
  // source: Name der Datenbank (hitobito-Texte mit {source}), ohne ihn ein neutraler Begriff
  return (provider, code, source) => (code && provider === HOLIDAY_PROVIDER && HOLIDAY_ERRORS.has(code) ? t(`holidays.errors.${code}`)
    : code && provider === HITOBITO_PROVIDER && HITOBITO_ERRORS.has(code) ? t(`hitobito.errors.${code}`, { source: source || sourceName(null, null) })
      : code && KNOWN_ERRORS.has(code) ? t(`errors.${code}`) : t("errors.unknown"));
}

export function errorCodeOf(error: unknown): string | null {
  if (!(error instanceof ApiError)) return null;
  const detail = error.detail as { code?: unknown } | undefined;
  return detail && typeof detail.code === "string" ? detail.code : null;
}

export function closestInterval(minutes: number): number {
  return INTERVALS.reduce((best, value) => (Math.abs(value - minutes) < Math.abs(best - minutes) ? value : best), INTERVALS[0]);
}

/** Kurzzeichen des Anbieters (Logo-Kachel, rein dekorativ). */
export function ProviderMark({ provider, size = "md" }: { provider: string; size?: "sm" | "md" }) {
  const t = useTranslations("tenantSettings.externalSources");
  return (
    <span className={`external-sources-mark external-sources-mark-${size} external-sources-mark-${provider}`} aria-hidden="true">
      {KNOWN_PROVIDERS.has(provider) ? t(`providers.${provider}.mark`) : provider.slice(0, 2)}
    </span>
  );
}

type IconName = "sync" | "upload" | "key" | "camp" | "link" | "lock" | "external" | "check" | "calendar" | "globe" | "chevron";
const ICON_PATHS: Record<IconName, string> = {
  sync: "M20 12a8 8 0 01-14.3 4.9M4 12a8 8 0 0114.3-4.9M18.5 3v4.5H14M5.5 21v-4.5H10",
  upload: "M12 15V4m0 0L8 8m4-4 4 4M5 20h14",
  key: "M14.5 9.5a4 4 0 11-8 0 4 4 0 018 0zM13.3 12.3L20 19M17 16l2-2",
  camp: "M3 20l7-14 4 8 2-3 5 9z",
  link: "M10 14a4 4 0 005.7 0l3-3a4 4 0 00-5.7-5.7l-1 1M14 10a4 4 0 00-5.7 0l-3 3a4 4 0 005.7 5.7l1-1",
  lock: "M7 11V8a5 5 0 0110 0v3M5 11h14v10H5z",
  external: "M7 17L17 7M9 7h8v8",
  check: "M5 12.5l4 4L19 7",
  calendar: "M4 6h16v14H4zM4 10h16M8 3v5M16 3v5",
  chevron: "M9 6l6 6-6 6",
  globe: "M12 3a9 9 0 100 18 9 9 0 000-18zM3 12h18M12 3c2.5 2.5 3.5 5.5 3.5 9s-1 6.5-3.5 9c-2.5-2.5-3.5-5.5-3.5-9s1-6.5 3.5-9z",
};

/** Strichsymbole der Seite (dekorativ, Farbe aus `currentColor`). */
export function SourceIcon({ name, className }: { name: IconName; className?: string }) {
  return (
    <svg className={className ? `external-sources-icon ${className}` : "external-sources-icon"} viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="1.9" strokeLinecap="round" strokeLinejoin="round" aria-hidden="true">
      <path d={ICON_PATHS[name]} />
    </svg>
  );
}

/** Auswahlkarte mit nativem Radio (Pfeiltasten, Leertaste wie gewohnt), Titel, Erklärung, Zusatz. */
export function ChoiceCard({ name, checked, onSelect, title, description, meta, disabled }: {
  name: string; checked: boolean; onSelect: () => void; title: ReactNode; description?: ReactNode; meta?: ReactNode; disabled?: boolean;
}) {
  return (
    <label className={`external-sources-choice${checked ? " is-checked" : ""}${disabled ? " is-disabled" : ""}`}>
      <input type="radio" name={name} checked={checked} onChange={onSelect} disabled={disabled} />
      <span className="external-sources-choice-text">
        <span className="external-sources-choice-title">
          {title}
          {meta ? <span className="external-sources-choice-meta">{meta}</span> : null}
        </span>
        {description ? <span className="external-sources-choice-description">{description}</span> : null}
      </span>
    </label>
  );
}

/** Anzeigename eines Anbieters (übersetzt, sonst der technische Schlüssel). */
export function useProviderName(): (key: string) => string {
  const t = useTranslations("tenantSettings.externalSources");
  return (key: string) => (KNOWN_PROVIDERS.has(key) ? t(`providers.${key}.name`) : key);
}
