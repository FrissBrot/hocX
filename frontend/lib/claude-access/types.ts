// Typen des «Claude-Zugriffs» (MCP-Connector, nur lesend, hocX 1.8.0).
//
// Einzige Stelle im Frontend, an der die Form der API steht (zusammen mit ./paths.ts und ./api.ts).
// Quelle: API-Vertrag audit-reports/plans/2026-11-29-claude-connector-api.md (Stand 2026-11-29,
// Fassung (3) mit Formular-Rücksprung, Mitgliedersuche per POST und deny_reason-Liste 5a) und Plan 2026-11-28-claude-zugriff-mcp-plan.md mit den «Entscheiden des Users».
// Ändert sich der Vertrag, wird hier und in api.ts angeglichen, nicht in den Komponenten.

/** Bereiche (1.8: Protokolle, Fotos; 1.10: Pendenzen, Termine, Dateien, Abgaben). Die Oberfläche
 * zeigt nur, was das Backend in `available_areas` meldet. Reihenfolge wie im Backend (ALL_AREAS). */
export type ClaudeArea = "protocols" | "photos" | "files" | "submissions" | "todos" | "events";

export const CLAUDE_AREAS: readonly ClaudeArea[] = ["protocols", "photos", "files", "submissions", "todos", "events"];

/** Höchstens drei Verbindungen je Person (Entscheid 6); massgebend ist `max_connections`. */
export const CLAUDE_MAX_CONNECTIONS = 3;
/** Ablauf: Standard 90, höchstens 365 Tage, der Verein kann senken (Entscheid 3). */
export const CLAUDE_DEFAULT_EXPIRY_DAYS = 90;
export const CLAUDE_MAX_EXPIRY_DAYS = 365;
/** Zugriffsprotokoll: 90 Tage Aufbewahrung (Plan Abschnitt 3). */
export const CLAUDE_LOG_RETENTION_DAYS = 90;
/** Fotoquellen bei leerer Auswahl - wie DEFAULT_PHOTO_SOURCES im Backend (claude_access/constants.py,
 *  Abgaben bewusst nur ausdrücklich). Die Oberfläche zeigt sie statt «Alle Quellen» (1.10.2). */
export const CLAUDE_DEFAULT_PHOTO_SOURCES: readonly string[] = ["gallery_upload", "protocol_image"];

/** Filter «Protokolle». Immer nur abgeschlossene (Entscheid 11), es gibt keinen Entwurfs-Schalter. */
export type ProtocolFilter = {
  /** gewählte Vorlagen (1.11: leer = nichts, ausser `all_templates`) */
  template_ids: string[];
  /** ausdrücklich alle lesbaren Vorlagen (1.11) */
  all_templates: boolean;
  date_from: string | null;
  date_to: string | null;
  /** Namensmaskierung, Standard an (Entscheid 5); der Verein kann sie erzwingen. */
  mask_names: boolean;
};

/**
 * Filter «Fotos» (Entscheid 10). `album_ids` und `file_ids` sind ODER-verknüpft («diese Alben
 * und/oder diese Einzelfotos»); `sources`, `tags_any` und Datum grenzen weiter ein. Beide leer:
 * alle eigenen Fotos, eingegrenzt durch die übrigen Filter.
 */
export type PhotoFilter = {
  album_ids: string[];
  /** einzeln ausgewählte Fotos (höchstens 500) */
  file_ids: string[];
  /** ausdrücklich alle eigenen Fotos (1.11; sonst nur Alben/Einzelfotos) */
  all_photos: boolean;
  sources: string[];
  tags_any: string[];
  date_from: string | null;
  date_to: string | null;
  /** Originale in voller Auflösung ohne Standort/Seriennummer/Besitzer (Entscheide 7 und 9). */
  allow_originals: boolean;
  /** Cloud-Importe blockiert (Standard true); false = ausdrücklich freigegeben (1.10.2) */
  exclude_cloud_imports: boolean;
};

/** Filter «Pendenzen» (1.10). Bussen und Pendenzen aus Protokoll-Entwürfen sind nie dabei. */
export type TodoFilter = {
  only_mine: boolean;
  /** Standard an: nur offene und laufende Pendenzen */
  only_open: boolean;
  tags_any: string[];
  /** ausdrücklich alle Pendenzen (1.11; sonst «nur meine» und/oder Tags) */
  all_todos: boolean;
  mask_names: boolean;
};

/** Filter «Termine» (1.10). Personenlisten gehen nie hinaus, nur ihre Anzahl. */
export type EventFilter = {
  date_from: string | null;
  date_to: string | null;
  tags_any: string[];
  /** ausdrücklich alle Termine (1.11; sonst nur gewählte Tags) */
  all_events: boolean;
  mask_names: boolean;
};

/** Filter «Dateien» (1.10, Entscheid 10): nur Dokumente als Text; Cloud-Importe nie. `file_ids`
 * leer = alle passenden, sonst nur diese (weiter eingegrenzt durch Quelle, Tags, Zeitraum). */
export type FileFilter = {
  sources: string[];
  tags_any: string[];
  file_ids: string[];
  /** ausdrücklich alle Dokumente der Quellen (1.11; sonst nur einzeln gewählte) */
  all_files: boolean;
  date_from: string | null;
  date_to: string | null;
  mask_names: boolean;
  /** Cloud-Importe blockiert (Standard true); false = ausdrücklich freigegeben (1.10.2) */
  exclude_cloud_imports: boolean;
};

/** Filter «Abgaben» (1.10): nur einzeln gewählte Aufträge, mindestens einer (Pflicht). */
export type SubmissionFilter = {
  assignment_ids: string[];
  mask_names: boolean;
};

/** `config` einer Verbindung. Ein Bereich ohne Eintrag (oder null) ist aus. */
export type ClaudeConnectionConfig = {
  schema_version: 1;
  protocols?: ProtocolFilter | null;
  photos?: PhotoFilter | null;
  files?: FileFilter | null;
  submissions?: SubmissionFilter | null;
  todos?: TodoFilter | null;
  events?: EventFilter | null;
};

/** Filter in Worten (Vereins- und Zustimmungsansicht): keine Objekt-IDs (Entscheid 4). */
export type ClaudeConfigSummary = {
  areas: ClaudeArea[];
  /** gespeicherte Konfiguration nicht lesbar (Backend `connections.summary`) */
  invalid?: boolean;
  /** 1.11: Bereiche mit ausdrücklich «alle …» (Hinweis «weit offen – jetzt eingrenzen») */
  wide_open?: ClaudeArea[];
  protocols?: {
    templates: string[];
    /** Admin-Sicht fremder Verbindungen: Vorlagen, die der Admin selbst nicht lesen darf (nur Anzahl, B-7) */
    hidden_templates?: number;
    all_templates?: boolean;
    date_from: string | null;
    date_to: string | null;
    mask_names: boolean;
  } | null;
  photos?: {
    albums: string[];
    /** Admin-Sicht: Alben ohne eigenes Leserecht (nur Anzahl, B-7) */
    hidden_albums?: number;
    all_photos?: boolean;
    selected_photo_count: number;
    sources: string[];
    tags_any: string[];
    date_from: string | null;
    date_to: string | null;
    allow_originals: boolean;
    /** fehlt bei Zusammenfassungen vor 1.10.2 (= blockiert) */
    exclude_cloud_imports?: boolean;
  } | null;
  todos?: { all_todos?: boolean; only_mine: boolean; only_open: boolean; tags_any: string[]; mask_names: boolean } | null;
  events?: { all_events?: boolean; date_from: string | null; date_to: string | null; tags_any: string[]; mask_names: boolean } | null;
  files?: {
    all_files?: boolean;
    sources: string[];
    tags_any: string[];
    selected_file_count: number;
    date_from: string | null;
    date_to: string | null;
    mask_names: boolean;
    exclude_cloud_imports?: boolean;
  } | null;
  /** `hidden_assignments`: Admin-Sicht, Abgaben ohne eigenes Leserecht (nur Anzahl, B-7) */
  submissions?: { assignments: string[]; hidden_assignments?: number; mask_names: boolean } | null;
};

export type ClaudeConnectionStatus = "pending" | "active" | "revoked" | "expired";
/** Berechnet: `limited` = aktiv, aber gerade wirkungslos (Grund in `restriction_reasons`). */
export type ClaudeEffectiveStatus = "pending" | "pending_expired" | "active" | "limited" | "revoked" | "expired";
export type ClaudeRestrictionReason =
  | "platform_disabled"
  | "feature_not_booked"
  | "tenant_disabled"
  | "user_blocked"
  | "user_not_allowed"
  | "area_capped"
  | "originals_capped"
  | "session_revoked"
  | "account_inactive"
  | "invalid_config";
export type ClaudeRevokeReason = "user" | "admin" | "client" | "reuse_detected" | "restore";

type ConnectionBase = {
  id: string;
  name: string;
  status: ClaudeConnectionStatus;
  effective_status: ClaudeEffectiveStatus;
  restriction_reasons: ClaudeRestrictionReason[];
  summary: ClaudeConfigSummary;
  created_at: string;
  authorized_at: string | null;
  expires_at: string | null;
  last_used_at: string | null;
  revoked_at: string | null;
  revoke_reason: ClaudeRevokeReason | null;
  client_host: string | null;
};

/** Eigene Verbindung (GET /api/claude-access/me/connections). */
export type ClaudeConnection = ConnectionBase & {
  config: ClaudeConnectionConfig;
  /** verbindbar bis (30 Minuten nach Anlegen/Vorbereiten), sonst null */
  pending_until: string | null;
};

/** Warum der Claude-Zugriff für die Person nicht verfügbar ist (`MyAccess.reason`). */
export type ClaudeUnavailableReason =
  | "feature_not_booked"
  | "platform_disabled"
  | "tenant_disabled"
  | "user_blocked"
  | "user_not_allowed"
  | "no_readable_area"
  | "connector_not_configured";

export type ClaudeLimits = {
  calls_per_minute: number;
  calls_per_day: number;
  images_per_day: number;
  originals_per_day: number;
  text_chars_per_day: number;
};

/** GET /api/claude-access/me */
export type ClaudeAccessMe = {
  available: boolean;
  reason: ClaudeUnavailableReason | null;
  /** Zentrale Connector-URL (Entscheid 1); null, solange der Connector nicht eingerichtet ist */
  connector_url: string | null;
  /** Obergrenze des Vereins ∩ eigene Leserechte */
  areas_allowed: ClaudeArea[];
  allow_photo_originals: boolean;
  max_expiry_days: number;
  default_expiry_days: number;
  force_name_masking: boolean;
  max_connections: number;
  connection_count: number;
  available_areas: ClaudeArea[];
  limits: ClaudeLimits;
};

export type ClaudeOption = { id: string; name: string };
/** `photo_count` steht im Vertrag, das Backend liefert es (Stand 1.8-int) noch nicht. */
export type ClaudeAlbumOption = ClaudeOption & { photo_count?: number | null };
/** Treffer der Einzelauswahl (aus GET /api/files?only_images=true bzw. exclude_images=true) */
export type ClaudePhotoOption = { id: string; name: string; taken_at: string | null };

/** GET /api/claude-access/me/options */
export type ClaudeFilterOptions = {
  templates: ClaudeOption[];
  albums: ClaudeAlbumOption[];
  photo_tags: string[];
  photo_sources: string[];
  /** 1.10 - fehlen bei älterem Backend */
  file_tags?: string[];
  file_sources?: string[];
  /** lesbare Aufträge der Abgabebox */
  assignments?: ClaudeOption[];
  todo_tags?: string[];
  event_tags?: string[];
};

/** POST /api/claude-access/me/preview - dieselbe Policy im Zählmodus, ohne Protokolleintrag */
export type ClaudePreview = {
  counts: {
    protocols?: number | null;
    photos?: number | null;
    photo_albums?: number | null;
    todos?: number | null;
    events?: number | null;
    files?: number | null;
    submissions?: number | null;
  };
  sample: { protocol_id: string; title: string; markdown: string } | null;
};

/** GET /api/claude-access/me/connections/{id}/status (1.11): schlanker Zustand fürs Warten auf Claude. */
export type ClaudeConnectionState = {
  id: string;
  status: ClaudeConnectionStatus;
  effective_status: ClaudeEffectiveStatus;
  restriction_reasons: ClaudeRestrictionReason[];
  pending_until: string | null;
  authorized_at: string | null;
  expires_at: string | null;
  client_host: string | null;
};

export type ClaudeConnectionInput = {
  name: string;
  expires_in_days: number;
  config: ClaudeConnectionConfig;
};

// expired (1.11): Download-Link einer Originaldatei ungenutzt abgelaufen, Tageslimit zurückgebucht
export type ClaudeAccessOutcome = "ok" | "denied" | "limited" | "error" | "expired";

/** Werte von `deny_reason` (Vertrag Abschnitt 5a); `ok` hat null. */
export type ClaudeDenyReason =
  // outcome = "denied"
  | "unauthenticated"
  | "unknown_tool"
  | "invalid_arguments"
  | "platform_disabled"
  | "feature_not_booked"
  | "tenant_disabled"
  | "user_blocked"
  | "user_not_allowed"
  | "area_not_in_connection"
  | "area_capped"
  | "area_denied"
  | "permission_missing"
  | "not_found"
  | "originals_not_allowed"
  | "image_too_large"
  | "image_unreadable"
  | "no_verifier"
  | "token_reuse"
  // 1.11: Originaldatei per Download-Link (photo_get_original_file / photo_original_download)
  | "link_expired"
  | "link_used"
  | "original_format_unsupported"
  | "file_too_large"
  // outcome = "limited"
  | "calls_per_minute"
  | "calls_per_day"
  | "images_per_day"
  | "originals_per_day"
  | "text_chars_per_day"
  | "busy"
  // outcome = "error"
  | "limiter_unavailable"
  | "internal";

/** Eintrag im Zugriffsprotokoll (ohne Inhalte, ohne Suchbegriffe, ohne IP). */
export type ClaudeAccessLogEntry = {
  at: string;
  tool: string;
  area: ClaudeArea | null;
  outcome: ClaudeAccessOutcome;
  /** Werte siehe ClaudeDenyReason; unbekannte (neuere) Werte zeigt die Oberfläche ohne Grund an. */
  deny_reason: ClaudeDenyReason | (string & {}) | null;
  object_count: number;
  /** nur in der eigenen Ansicht (höchstens 50), nie für den Verein (Entscheid 4) */
  object_ids?: string[];
};

export type ClaudeLogPage = { items: ClaudeAccessLogEntry[]; next_before: string | null };

/** Vereinseinstellungen (GET /api/claude-access/tenant) */
export type ClaudeUserMode = "only_listed" | "all_allowed";

export type ClaudeTenantSettings = {
  feature_booked: boolean;
  platform_enabled: boolean;
  enabled: boolean;
  /** Obergrenze je Bereich, alle Standard aus */
  areas: Partial<Record<ClaudeArea, boolean>>;
  allow_photo_originals: boolean;
  /** Standard «nur ausgewählte Benutzer» (Entscheid 8) */
  user_mode: ClaudeUserMode;
  max_expiry_days: number;
  force_name_masking: boolean;
  acknowledged_at: string | null;
  updated_at: string | null;
  updated_by_name: string | null;
  available_areas: ClaudeArea[];
  connector_url: string | null;
  limits: ClaudeLimits;
};

/** PUT /api/claude-access/tenant (alle Felder; `acknowledged` Pflicht beim Einschalten) */
export type ClaudeTenantSettingsInput = Pick<
  ClaudeTenantSettings,
  "enabled" | "areas" | "allow_photo_originals" | "user_mode" | "max_expiry_days" | "force_name_masking"
> & { acknowledged?: boolean };

export type ClaudeUserState = "allowed" | "blocked" | "default";

export type ClaudeTenantUser = {
  id: string;
  display_name: string;
  /** Login-E-Mail nur mit access.manage, sonst null (B-1) */
  email: string | null;
  state: ClaudeUserState;
  /** darf jetzt verbinden (Modus + Zustand) */
  effective: boolean;
  connection_count: number;
  active_connection_count: number;
};

export type ClaudePage<T> = { items: T[]; total: number };

/** POST /api/claude-access/tenant/users/search - Suchbegriff nur im Body (Personendaten nicht in URL/Logs). */
export type ClaudeTenantUserSearch = { q: string; offset: number; limit: number };

export type ClaudeTenantConnection = ConnectionBase & {
  /** null nur, wenn das Konto nicht (mehr) zum Verein gehört (Backend `_admin_connection`) */
  user: { id: string; display_name: string } | null;
};

/** POST /api/claude-access/consent/inspect */
export type ClaudeConsentRequest = {
  /** Host der Client-ID (CIMD), gut sichtbar */
  client_host: string;
  /**
   * Host des Connector-Dienstes: approve/deny liefern `redirect_url` = https://<connector_host>/oauth/authorize/complete.
   * Die Seite postet nur dorthin. null = Connector nicht eingerichtet (dann wird nie weitergeleitet).
   */
  connector_host: string | null;
  /** Host der Redirect-URI - Pflichtanzeige (MCP-Spezifikation); der Connector leitet danach dorthin (303) */
  redirect_host: string;
  tenant_name: string;
  /** Anfrage gültig 10 Minuten */
  expires_at: string;
  available: boolean;
  reason: ClaudeUnavailableReason | "no_pending_connection" | null;
  connections: Array<{ id: string; name: string; summary: ClaudeConfigSummary; expires_at: string | null; pending_until: string | null }>;
};

/**
 * approve/deny: danach ein Formular-POST (top-level, kein fetch) an `redirect_url` mit dem Feld
 * `complete_token` (application/x-www-form-urlencoded). Das Token steht nie in der URL.
 */
export type ClaudeConsentResult = { redirect_url: string; complete_token: string };

/** Plattform-Admin: GET /api/admin/claude-access */
export type AdminClaudeAccessOverview = {
  enabled: boolean;
  updated_at: string | null;
  connector_configured: boolean;
  connector_url: string | null;
  metrics: {
    tenants_enabled: number;
    tenants_with_feature: number;
    active_connections: number;
    pending_connections: number;
    calls_24h: number;
    calls_30d: number;
    denied_24h: number;
    limited_24h: number;
    errors_24h: number;
    token_reuse_30d: number;
  };
  daily: Array<{ day: string; calls: number; denied: number; limited: number; errors: number }>;
};
