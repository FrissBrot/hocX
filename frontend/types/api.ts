import type { PhotoPlace } from "@/lib/photos/places";

export type SaveState = "saving" | "saved" | "error";

export type MfaFactorType = "totp" | "webauthn";

export type SessionInfo = {
  authenticated: boolean;
  /** MFA ist Pflicht, das bestehende Konto hat Frist bis hierhin (Migration 0192) */
  mfa_grace_until?: string | null;
  /** Passkey-Pflicht (1.13): Frist, bis zu der das Konto einen Passkey einrichten muss */
  passkey_grace_until?: string | null;
  /** Nach «Passwort vergessen» ohne zweiten Faktor: sensible Aktionen gesperrt bis (1.13) */
  sensitive_locked_until?: string | null;
  /** Passwort aus einem Datenleck bekannt (Migration 0219): Hinweis mit Pflicht zur Änderung */
  password_breached?: boolean;
  user: {
    id: string;
    first_name: string | null;
    last_name: string | null;
    display_name: string;
    email: string;
    preferred_language: string;
  } | null;
  current_tenant: TenantSummary | null;
  // Effektive Berechtigungen (inkl. Implikationen) und Rollen des Kontos (RBAC) - Prüfung im
  // Frontend über lib/permissions.ts::can, nie über Rollen-Codes.
  permissions: string[];
  /** Rechte mit Reichweite, die nur für zugewiesene Objekte gelten (Migration 0195) */
  assigned_only?: string[];
  /** Der Verein gibt Abgabe-Dateien frei (Kontext-Freigaben, Migration 0196) - Menüpunkt «Fotos aus Abgaben» */
  shared_submission_photos?: boolean;
  roles: RoleRef[];
  bridge_redirect_url: string | null;
  /** Betriebsschalter VIDEO_UPLOADS_ENABLED (1.8): false = Galerie-Upload nimmt keine Videos an. */
  video_uploads_enabled?: boolean;
};

export type MediaKind = "image" | "video";
export type VideoState = "pending" | "processing" | "ready" | "failed" | "blocked";
// copies_disabled: Verein hat Abspielkopien abgeschaltet, Video nicht browsertauglich (mode "none").
// quota bei video_state "ready": abspielbar über das Original, nur die Kopie fehlt (Hinweis, kein Fehler).
export type VideoError = "unreadable" | "timeout" | "too_long" | "quota" | "storage" | "copies_disabled";
export type VideoPlaybackMode = "original" | "remux" | "transcode" | "none";

/** POST /api/stored-files/{id}/video/prepare */
export type VideoPrepareResult = {
  status: "ready" | "preparing" | "processing" | "failed" | "unavailable";
  playback_url: string | null;
};

/** GET /api/stored-files/{id}/metadata → video (1.8) */
export type StoredFileVideoMetadata = {
  duration_ms: number | null;
  container: string | null;
  video_codec: string | null;
  audio_codec: string | null;
  frame_rate: number | null;
  width: number | null;
  height: number | null;
  playback_mode: VideoPlaybackMode | null;
  state: VideoState | null;
  error_code: VideoError | null;
  has_telemetry: boolean;
};

/** GET/PATCH /api/media-settings (settings.manage) */
export type MediaSettings = {
  video_playback_copies: boolean;
  /** Vorhandene Abspielkopien und Vorschauen (Rückfrage beim Ausschalten) */
  copies_count: number;
  copies_bytes: number;
  /** Nur nach dem Löschen: freigegebener Speicher */
  freed_bytes?: number | null;
  /** Fertige Videos ohne Kopie wegen der Einstellung (Rückfrage beim Wiedereinschalten) */
  videos_without_copies: number;
  /** Nur nach dem Wiedereinschalten mit Nachholen: eingereihte Videos */
  requeued_videos?: number | null;
};

export type RoleRef = {
  id: string;
  // NULL für unbenannte Standardrollen - angezeigt wird dann nav.roles.<system_key>.
  name: string | null;
  system_key: "admin" | "writer" | "kassier" | "reader" | null;
  // Ablaufdatum DIESER Zuweisung (1.18, Paket 7): ISO-Zeitpunkt oder null = unbefristet.
  expires_at?: string | null;
};

/** Mitglied eines Kreises (1.15, K2): Rolle oder Person (`id` = public_id). */
export type CircleMember = {
  kind: "role" | "user";
  id: string;
  /** Rolle: eigener Name (null bei unbenannten Standardrollen, dann system_key übersetzen); Person: Anzeigename */
  label: string | null;
  system_key: RoleRef["system_key"];
  /** Ohne «Sitzungen ansehen» (meetings.read): liest erst mit diesem Recht */
  lacks_read: boolean;
  /** 1.16 (L1): aus der Quelle des Kreises (Liste), in der Verwaltung nicht einzeln änderbar */
  from_source?: boolean;
  /** 1.16 (L1): Person ohne Login - geführt, beim Lesen ohne Wirkung */
  lacks_login?: boolean;
};

/** Kreis / Lesekreis (1.15, K2) */
/** Auswahl für Kreis-Mitglieder (GET /api/reading-circles/member-options): nur Namen. */
export type CircleMemberOptions = {
  roles: { id: string; name: string | null; system_key: RoleRef["system_key"] }[];
  people: { id: string; display_name: string }[];
};

export type CircleRead = {
  id: string;
  name: string;
  description: string | null;
  archived: boolean;
  members: CircleMember[];
  protocol_count: number;
  template_count: number;
  /** 1.16 (L1): Quelle der Mitglieder (Liste); null = nur von Hand. Ohne Kreis-Recht nur Art und Listenname. */
  source?: CircleSourceRead | null;
  /** Gruppenliste: Eintrag, aus dem der Kreis stammt */
  source_entry_id?: string | null;
  /** Eingefrorene Kopie beim Abschluss (Paket L2): nicht wählbar */
  frozen?: boolean;
  frozen_at?: string | null;
  frozen_from_id?: string | null;
};

/** Kreise aus Listen (1.16, L1, backend schemas/circle_source.py). Spalten über ihren Key. */
export type CircleSourceKind = "list_column" | "list_entries" | "matrix_row" | "matrix_columns";

export type CircleSourceCircleRef = { id: string; name: string; archived: boolean; entry_id: string | null; column_id?: string | null };

export type CircleSourceRead = {
  id: string;
  kind: CircleSourceKind;
  /** null = Quelle fehlt (Import ohne die Liste): die Kreise behalten die letzten Mitglieder */
  list_id: string | null;
  list_name: string | null;
  person_column: string | null;
  label_column: string | null;
  filter_column: string | null;
  filter_value: string | null;
  /** Filter auf Auswahl-Spalte (ID der Option) bzw. Ja/Nein-Spalte (1.17, L3) */
  filter_option_id?: string | null;
  filter_bool?: boolean | null;
  missing: boolean;
  /** Gefilterte Option gibt es nicht mehr: kein Abgleich, letzte Mitglieder bleiben («Quelle fehlt») */
  filter_missing?: boolean;
  last_synced_at: string | null;
  circles: CircleSourceCircleRef[];
  /** Matrix-Quelle (1.17, L4): Vorlage, Traktandum, Block, Zeile (+ Spalte), geltender und wartender Stand */
  template_id?: string | null;
  template_name?: string | null;
  template_element_id?: string | null;
  matrix_block_key?: string | null;
  matrix_block_title?: string | null;
  matrix_row_id?: string | null;
  matrix_row_label?: string | null;
  matrix_column_id?: string | null;
  matrix_column_title?: string | null;
  source_protocol_id?: string | null;
  source_protocol_number?: string | null;
  source_protocol_date?: string | null;
  pending_protocol_id?: string | null;
  pending_protocol_number?: string | null;
  missing_in_protocol?: boolean;
};

export type MatrixOptions = {
  template_id: string;
  template_name: string;
  blocks: {
    template_element_id: string;
    section: string;
    block_key: string;
    block_title: string;
    rows: { id: string; label: string }[];
    columns: { id: string; title: string }[];
    auto_columns: string | null;
  }[];
};

export type MatrixPreview = {
  circles: { name: string; column_id: string | null; existing_circle_id: string | null; final_name?: string | null; people: CircleSourcePerson[] }[];
  people_count: number;
  lacks_read_count: number;
  lacks_login_count: number;
  list_editor_count: number;
  protocol_id: string | null;
  protocol_number: string | null;
  protocol_date: string | null;
  missing: boolean;
};

export type MatrixCircleBinding = {
  block_id: string | null;
  template_element_id: string | null;
  block_key: string | null;
  row_id: string;
  column_id: string | null;
  per_column: boolean;
  circles: string[];
  requires_mfa: boolean;
};

export type CircleSourcePerson = { id: string; display_name: string; lacks_read: boolean; lacks_login: boolean };

export type CircleSourcePreview = {
  circles: { name: string; entry_id: string | null; existing_circle_id: string | null; people: CircleSourcePerson[] }[];
  people_count: number;
  lacks_read_count: number;
  lacks_login_count: number;
  /** «N Personen können diese Liste bearbeiten» */
  list_editor_count: number;
};

export type CircleSourceSyncResult = { circles: number; added: number; removed: number; created: number; archived: number };

/** Eintrag im Reiter «Verlauf» eines Kreises (aus dem Audit-Log) */
export type CircleHistoryEntry = {
  at: string;
  action: string;
  actor_name: string | null;
  /** Personen als public_id */
  added: string[];
  removed: string[];
  reason: string | null;
  details: Record<string, unknown>;
};

/** Kennzeichen an einer Liste (GET /api/list-circle-bindings): steuert diese Kreise */
export type ListCircleBinding = {
  list_id: string;
  circles: CircleSourceCircleRef[];
  /** Spalten-Keys, die eine Quelle benutzt (Löschen/Typwechsel gesperrt) */
  columns: string[];
  requires_mfa: boolean;
};

/** Vorschau-Endpunkt der Benutzerverwaltung - «Ansehen als …» (Plan «Berechtigungen», Phase 7), nur lesend */
export type AccessPreview = {
  user_id: string;
  display_name: string;
  is_active: boolean;
  login_enabled: boolean;
  roles: RoleRef[];
  permissions: {
    key: string;
    scope: "all" | "assigned" | null;
    feature_access: "full" | "read_only" | "none";
    effective: boolean;
    // Rollen des Kontos, die das Recht geben (auch über Implikationen)
    granted_by: RoleRef[];
  }[];
  enabled_features: string[];
  read_only_features: string[];
  mfa_required: boolean;
  mfa_active: boolean;
  submissions: {
    scope: "all" | "assigned";
    visible_count: number;
    assigned: { id: string; title: string }[];
  } | null;
};

export type RoleRead = RoleRef & {
  description: string | null;
  permissions: string[];
  /** Reichweite je Recht mit Reichweite ("all" | "assigned", Migration 0195) */
  scopes?: Record<string, "all" | "assigned">;
  user_count: number;
  // Standardrolle Administrator: fest, nicht änderbar, nicht löschbar.
  locked: boolean;
  /** MFA für alle Konten mit dieser Rolle (Migration 0192) */
  require_mfa?: boolean;
  /** Passkey für alle Konten mit dieser Rolle (1.13, Einstellungen › Sicherheit) */
  require_passkey?: boolean;
};

export type PendingMfaMethod = {
  factor_type: MfaFactorType;
  label: string;
};

export type PendingMfaLogin = {
  /** email_verification_required: erhöhtes Risiko, Konto ohne zweiten Faktor - Code per E-Mail */
  status: "setup_required" | "verification_required" | "email_verification_required";
  ticket: string;
  required: boolean;
  /** Pflicht kommt aus der Einstellung «MFA für alle Logins» der Organisation */
  required_by_tenant?: boolean;
  user_display_name: string;
  user_email: string;
  tenant_name: string | null;
  available_methods: PendingMfaMethod[];
  default_factor_type: MfaFactorType | null;
  default_factor_label: string | null;
  can_add_totp: boolean;
  can_add_passkey: boolean;
  /** «Später einrichten» erlaubt: Erstlogin ohne Pflicht oder bestehendes Konto in der Frist. */
  can_skip?: boolean;
  /** Ende der 3-Tage-Frist (Migration 0192), wenn sie der Grund für can_skip ist */
  grace_until?: string | null;
  /** Passkey-Pflicht der Organisation bzw. Rolle (1.13) */
  passkey_required?: boolean;
  /** Übergangsfrist der Passkey-Pflicht (Konto mit bisherigem Faktor) */
  passkey_grace_until?: string | null;
};

export type LoginResponse = SessionInfo & {
  mfa: PendingMfaLogin | null;
};

export type MfaFactor = {
  id: string;
  factor_type: MfaFactorType;
  /** Eigener Name; null = keiner, Anzeige über useMfaFactorName (übersetzter Typ) */
  label: string | null;
  created_at: string;
  last_used_at: string | null;
  /** Neuer Faktor in der Abkühlzeit (1.13): bis dann keine anderen Faktoren entfernen, keine Login-Adresse ändern */
  cooldown_until?: string | null;
  /** Passkey (1.15): synchronisierbar (BE) bzw. gerade synchronisiert (BS); null = unbekannt */
  backup_eligible?: boolean | null;
  backup_state?: boolean | null;
  /** Gesperrt, weil der Zähler zurücklief (möglicher Klon) */
  locked?: boolean;
};

export type UserMfaOverview = {
  required: boolean;
  has_factors: boolean;
  can_add_passkey_here: boolean;
  preferred_factor_type: MfaFactorType | null;
  preferred_factor_label: string | null;
  factors: MfaFactor[];
  /** Passkey-Pflicht für das Konto (1.15): Hinweis auf einen zweiten Passkey */
  passkey_required?: boolean;
  /** Notweg (1.15): Passkeys zurückgesetzt, Neueinrichtung über den Einrichtungslink steht an */
  passkey_reset_pending?: boolean;
  /** Rücksetzung durch den hocX-Support geplant (ISO-Zeitpunkt), abbrechbar */
  support_reset_due_at?: string | null;
};

export type TotpEnrollmentStart = {
  flow_token: string;
  secret: string;
  manual_entry_key: string;
  provisioning_uri: string;
  issuer: string;
  account_name: string;
};

export type PasskeyRegistrationStart = {
  flow_token: string;
  public_key: Record<string, unknown>;
};

export type PasskeyAssertionStart = {
  flow_token: string;
  public_key: Record<string, unknown>;
};

export type TenantSummary = {
  id: string;
  name: string;
  profile_image_path: string | null;
  profile_image_url: string | null;
  created_at?: string | null;
  updated_at?: string | null;
  enabled_features: string[];
  read_only_features?: string[];
  /** Währung der Organisation für Konten und Bussen (Einstellungen › Finanzen). */
  finance_currency?: string;
  /** Organisation durch hocX bestätigt: der Name ist dann gesperrt, ändern nur über den Support (1.12). */
  identity_verified?: boolean;
  /** MFA für alle Logins der Organisation verlangt (Zugriff › Sicherheit) */
  require_mfa?: boolean;
  /** Sprache der Organisation (null = Standard aus i18n/locales.json), Einrichtung 1.11 */
  default_language?: string | null;
  /** Ältere, abweichende Dokumentsprache (Ausnahme seit 1.16, nur zurücksetzbar) */
  document_language?: string | null;
};

/** GET/PUT /api/users/mfa-policy */
export type TenantMfaPolicy = {
  require_mfa: boolean;
  logins_total: number;
  logins_without_mfa: number;
  /** Passkey-Pflicht (1.13): alle Logins bzw. Rollen (IDs) */
  require_passkey?: boolean;
  passkey_role_ids?: string[];
  passkey_logins_total?: number;
  passkey_logins_without?: number;
  /** Konten mit access.manage (1.15): bei 1 Hinweis «zweite Person als Admin» */
  capable_admins?: number;
  /** Laufende Passkey-Rücksetzungen (Notweg 1.15) */
  passkey_resets?: { user_id: string; display_name: string; link_pending: boolean; support_reset_due_at: string | null }[];
  /** «Wer fehlt?» (1.16): Logins unter der Pflicht ohne zweiten Faktor bzw. ohne Passkey */
  mfa_missing_user_ids?: string[];
  passkey_missing_user_ids?: string[];
};

export type TenantSubscriptionFeature = {
  code: string;
  name: string;
  description: string | null;
  standalone_price_monthly_rp: number | null;
  included_in_plan: boolean;
  /** Nach einem Downgrade nur noch lesbar. */
  read_only?: boolean;
};

export type TenantSubscription = {
  plan_code: string | null;
  plan_name: string | null;
  billing_cycle: "monthly" | "yearly";
  plan_price_monthly_rp: number | null;
  plan_price_yearly_rp: number | null;
  included_user_limit: number | null;
  included_storage_bytes: number | null;
  user_limit_override: number | null;
  effective_user_limit: number | null;
  user_count: number;
  /** Offene Einladungen belegen schon einen Platz im Benutzerlimit. */
  pending_invite_count?: number;
  storage_used_bytes: number;
  storage_quota_bytes: number | null;
  package_storage_bytes: number;
  features: TenantSubscriptionFeature[];
  estimated_monthly_cost_rp: number | null;
  estimated_yearly_cost_rp: number | null;
  /** Rabatt in Prozent (bis 4 Nachkommastellen); estimated_* sind bereits rabattiert */
  discount_percent: number;
  list_monthly_cost_rp: number | null;
  list_yearly_cost_rp: number | null;
};

export type TenantDomainPurpose = "app" | "abgabebox" | "verify";

export type TenantDomain = {
  id: string;
  purpose: TenantDomainPurpose;
  domain: string;
  status: "pending" | "active";
  verification_token: string;
  challenge_record_name: string;
  target_host: string | null;
  verified_at: string | null;
  is_healthy: boolean;
  last_checked_at: string | null;
  /** Ausstehende Domain, die nach erfolgreicher Prüfung diese aktive Domain ersetzt (Migration 0179). */
  replaces_domain?: string | null;
};

export type SubmissionSourceType = "events" | "list" | "manual";
export type SubmissionElementStatus = "open" | "submitted" | "closed";
export type SubmissionSortOrder = "alphabetical" | "date" | "proximity";
/** Wann ein Abgabefeld nach einer Abgabe über die Abgabebox automatisch schliesst. */
export type SubmissionAutoClose = "never" | "first_upload" | "max_files";

/** Wie eingereicht wird (1.14, Migration 0980). */
export type SubmissionAccessMode = "internal" | "link";

export type SubmissionNotifyMode = "off" | "instant" | "daily";

export type SubmissionAssignment = {
  id: string;
  tenant_id: string;
  // Klassifizierung (1.16, K5): gewählte Stufe und Mindeststufe; Abgabe-Dateien erben die wirksame
  classification?: number;
  classification_min?: number;
  title: string;
  description: string | null;
  public_slug: string;
  source_type: SubmissionSourceType;
  tag_filter: string | null;
  offset_days_before: number | null;
  offset_days_after: number | null;
  cycle_config_id: string | null;
  /** 0 = aktueller Zyklus, -1 = vorheriger usw. Leer, wenn kein Zyklus-Filter gesetzt ist. */
  cycle_offsets: number[];
  list_definition_id: string | null;
  /** Namen der Quelle (Liste bzw. Zyklus), auch ohne Leserecht darauf (1.12.2) */
  list_name?: string | null;
  cycle_config_name?: string | null;
  deadline: string | null;
  allowed_file_types: string[];
  max_files_per_element: number | null;
  max_file_size_mb: number;
  /** Grenze je Video (.mp4/.m4v/.mov) in MB, bis 1024 (Migration 0410); null = Abgabebox ohne Videos */
  max_video_size_mb?: number | null;
  sort_order: SubmissionSortOrder;
  auto_close: SubmissionAutoClose;
  /** Nach dem Enddatum offen halten (Migration 0173) */
  keep_open_after_end?: boolean;
  /** Tags für jede Pendenz der Abgabe; todo_own_tag = zusätzlich ein Tag mit dem Titel (Migration 0202) */
  todo_tags?: string[];
  todo_own_tag?: boolean;
  responsible_participant_source: string | null;
  /** Persönlicher Link für Verantwortliche (Migration 0181) */
  owner_access?: "off" | "view" | "manage";
  /** Gültigkeit des persönlichen Links in Tagen (1–90, Migration 0182) */
  owner_access_days?: number;
  /** Nach dem Zurückziehen nur noch über den persönlichen Link abgeben (0182) */
  owner_resubmit_only_personal?: boolean;
  /** Gesetzt, sobald alle Elemente abgegeben oder geschlossen sind (Reiter «Abgeschlossen», 0182) */
  completed_at?: string | null;
  /** «internal» = nur angemeldet aus der Pendenz, ohne Link; «link» = zusätzlich über Abgabe-Links (0980) */
  access_mode?: SubmissionAccessMode;
  link_ids: string[];
  /** Erreichbarkeit über die zugeordneten Abgabe-Links, serverseitig berechnet (1.12.2) */
  link_state?: "ok" | "expired" | "unassigned";
  /** Prüfer des Auftrags (Konten mit Login, Migration 0195) */
  reviewer_ids?: string[];
  /** Meldung bei neuen Abgaben (1.19 D4): aus · sofort · täglich 18:00 */
  notify_mode?: SubmissionNotifyMode;
  /** Bestimmte Empfänger der Meldung; leer = Prüfer bzw. alle mit «Abgaben verwalten» */
  notify_recipients?: string[];
  /** Wer darf eingereichte Dateien sehen? (Kontext-Freigabe, Migration 0196) */
  file_visibility?: SubmissionFileVisibility;
  /** Von Hand angelegte Elemente einer Einzelabgabe (Migration 0198), sonst leer */
  manual_elements?: SubmissionManualElement[];
  created_at: string;
  updated_at: string;
};

/** Element einer Einzelabgabe (Migration 0198): Name, optionales Zeitfenster, Verantwortliche. */
export type SubmissionManualElement = {
  id: string;
  /** «manual» beim Standard-Element, sonst «manual-<id>» */
  element_ref: string;
  name: string;
  window_start: string | null;
  window_end: string | null;
  is_default: boolean;
  responsible_participant_ids: string[];
};

/** Kontext-Freigabe eines Abgabe-Auftrags (Migration 0196): «default» = Standard der Organisation. */
export type SubmissionFileVisibility = {
  mode: "default" | "custom";
  audience: "role_only" | "all_participants" | "own_submissions";
  file_filter: "all" | "images";
};

/** Kontext-Freigabe eines Moduls (Organisation › Datenschutz, Migration 0196). */
export type ContextVisibilityModule = {
  module: "abgabe" | "protokoll" | "album";
  audience: SubmissionFileVisibility["audience"];
  file_filter: SubmissionFileVisibility["file_filter"];
  fixed: boolean;
  audiences: SubmissionFileVisibility["audience"][];
};

/** Bild aus einer Abgabe, das eine Kontext-Freigabe zeigt («Fotos aus Abgaben»). */
export type ContextPhoto = {
  id: string;
  original_name: string;
  mime_type: string | null;
  created_at: string;
  assignment_title: string | null;
  content_url: string;
  thumbnail_url: string;
};

/** Wählbarer Prüfer eines Abgabe-Auftrags (aktives Konto mit Login, Migration 0195). */
export type SubmissionReviewerCandidate = {
  id: string;
  display_name: string;
};

export type SubmissionLink = {
  id: string;
  name: string;
  is_default: boolean;
  token: string;
  url: string;
  assignment_count: number;
  created_at: string;
  /** null = unbefristet */
  expires_at: string | null;
  /** Abgelaufen: die Abgabebox antwortet für diesen Link wie für einen unbekannten. */
  expired: boolean;
};

/** Fortschritt einer Abgabe: jedes Element zählt höchstens einmal (Backend summarize_states). */
export type AssignmentSummary = {
  /** mit geprüfter Datei */
  submitted: number;
  /** von Hand geschlossen ohne Datei, zählt als erledigt */
  closed: number;
  /** Datei im Virenscan oder Scanfehler */
  quarantine: number;
  /** nur infizierte Dateien */
  infected: number;
  total: number;
  /** Sichtbarkeit in der öffentlichen Abgabebox (fehlt in älteren Antworten) */
  box?: SubmissionBoxAvailability;
  /** Noch nicht eingereichte Elemente nach Zeitfenster (1.14, fehlt in älteren Antworten) */
  outstanding?: SubmissionOutstanding;
  /** «Nur intern»: Verantwortliche ohne Login, die nicht einreichen können (Zahl, erste Namen) */
  cannot_submit?: number;
  cannot_submit_names?: string[];
};

/** POST /api/submission-assignments/preview (Erstell-Assistent, 1.14). */
export type SubmissionPreviewRequest = {
  source_type: SubmissionSourceType;
  tag_filter?: string | null;
  cycle_config_id?: string | null;
  cycle_offsets?: number[];
  list_definition_id?: string | null;
  offset_days_before?: number | null;
  offset_days_after?: number | null;
  deadline?: string | null;
  responsible_participant_source?: string | null;
  /** Einmalige Sammlung: gewählte Personen */
  responsible_participant_ids?: string[];
  access_mode?: SubmissionAccessMode;
};

export type SubmissionPreview = {
  element_count: number;
  /** die ersten Abgabefelder */
  samples: { label: string; window_start: string | null; window_end: string | null }[];
  /** Terminfelder (key = Feldname, title null) bzw. Personenspalten der Liste (key = Spalten-Key) mit Anzahl gefüllter Einträge */
  responsible_sources: { key: string; title: string | null; filled: number }[];
  people: number;
  cannot_submit: number;
  cannot_submit_names: string[];
};

/** Je nicht erledigtem Element genau ein Zustand (Backend outstanding_status). */
export type SubmissionOutstanding = {
  /** Zeitfenster offen oder keines */
  open: number;
  /** Zeitfenster bzw. Stichtag vorbei */
  overdue: number;
  /** Zeitfenster beginnt später */
  upcoming: number;
  /** frühester Beginn eines noch nicht offenen Fensters (ISO) */
  next_opens_on: string | null;
  /** frühestes Ende eines offenen, noch nicht eingereichten Elements (ISO, «schliesst in 5 Tagen») */
  next_closes_on?: string | null;
};

/** Je Element genau ein Zustand; nur «open» erscheint in der Abgabebox (Backend box_availability). */
export type SubmissionBoxAvailability = {
  open: number;
  /** Fenster beginnt später */
  upcoming: number;
  /** Fenster bzw. Stichtag vorbei, nicht geschlossen, nicht offen gehalten */
  expired: number;
  /** von Hand geschlossen */
  closed: number;
  /** offen, aber nach dem Zurückziehen nur noch über den persönlichen Link (fehlt in älteren Antworten) */
  personal_only?: number;
  /** frühester Beginn eines noch nicht offenen Fensters (ISO) */
  next_opens_on: string | null;
  /** spätestes Ende eines abgelaufenen Fensters (ISO) */
  last_window_end: string | null;
};

export type SubmissionFile = {
  id: string;
  original_name: string;
  mime_type: string | null;
  file_size_bytes: number | null;
  content_url: string;
  scan_status: string;
};

export type FileOverviewSource = "protocol_image" | "submission_upload" | "gallery_upload" | "protocol_export";

// Logische Dokumente (backend/app/schemas/documents.py): ein Eintrag im Dateien-Tab, dahinter
// Originaldatei, PDF-Darstellung, extrahierter Inhalt und ggf. mehrere Versionen.
export type DocumentStatus = "processing" | "ready" | "partial" | "failed";
export type DocumentJobStatus = "queued" | "running" | "done" | "failed" | "blocked" | "none";

export type DocumentSummary = {
  id: string;
  status: DocumentStatus;
  // Nur während der Verarbeitung: woran sie gerade steht (Virenprüfung, PDF-Ansicht, Text).
  processing_stage?: "scan" | "pdf" | "text" | null;
  pdf_status: DocumentJobStatus;
  extraction_status: string | null;
  /** «nicht lesbar»: fester Grund (z. B. too_many_pages_for_ocr), nie freier Fehlertext (1.19, Nr. 85). */
  extraction_reason?: string | null;
  pdf_url: string | null;
  pdf_download_url: string | null;
  preview_url?: string | null;
  version_count: number;
  current_version_number: number | null;
  current_version_label: string | null;
  detail_url: string;
  /** Export einer anderen Sicht bzw. mit Daten ausserhalb der eigenen Rechte: keine Datei-URLs (1.12.2) */
  view_restricted?: boolean;
};

export type DocumentFileRead = {
  name: string;
  mime_type: string | null;
  size_bytes: number | null;
  url: string;
  download_url: string;
};

export type DocumentJobState = { status: DocumentJobStatus; result: string | null; attempts: number };

export type DocumentExtractionRead = {
  status: string;
  parser: string | null;
  parser_version: string | null;
  schema_version: number;
  page_count: number | null;
  char_count: number | null;
  ocr_applied: boolean;
  warnings: string[];
  error: string | null;
  text_url: string | null;
};

export type DocumentVersionRead = {
  id: string;
  version_number: number;
  label: string | null;
  created_at: string;
  is_current: boolean;
  original: DocumentFileRead | null;
  pdf: DocumentFileRead | null;
  preview?: DocumentFileRead | null;
  pdf_job: DocumentJobState;
  extract_job: DocumentJobState;
  extraction: DocumentExtractionRead | null;
  /** Wer die Version hochgeladen hat (fehlt bei anonymen Abgaben und älteren Antworten). */
  created_by_name?: string | null;
};

export type DocumentDetail = {
  id: string;
  display_name: string;
  source_kind: "upload" | "protocol_export";
  status: DocumentStatus;
  created_at: string;
  updated_at: string;
  current_version_id: string | null;
  versions: DocumentVersionRead[];
  can_reprocess: boolean;
  /** Aktuelle Version für diese Person nicht sichtbar (Protokollexport einer anderen Sicht, 1.12.2) */
  view_restricted?: boolean;
};

export type DocumentText = {
  format: "plain" | "markdown" | "json";
  status: string;
  text: string | null;
  content: Record<string, unknown> | null;
};

export type PhotoAlbumKind = "manual" | "cycle" | "submission" | "submission_element";

export type FileAlbumRef = {
  id: string;
  name: string;
  kind: PhotoAlbumKind;
  is_best: boolean;
};

export type FileOverviewItem = {
  id: string;
  // Foto-Standorte (0260): Ortsname, nur für Fotos des eigenen Mandanten
  place?: PhotoPlace | null;
  original_name: string;
  mime_type: string | null;
  file_size_bytes: number | null;
  created_at: string;
  source: FileOverviewSource;
  is_image: boolean;
  /** Videos (1.8): Galerie-Medium der Art Video; is_image bleibt dann false. Fehlt bei älteren Antworten. */
  is_video?: boolean;
  /** "image" | "video" für Galerie-Medien, null für Dokumente. */
  media_kind?: MediaKind | null;
  /** Videos: Dauer in Millisekunden (null solange unbekannt). */
  duration_ms?: number | null;
  /** Videos: Verarbeitung durch den Media-Worker (null für Nicht-Videos). */
  video_state?: VideoState | null;
  video_error?: VideoError | null;
  video_playback_mode?: VideoPlaybackMode | null;
  /** Videos: Range-fähiger Strom der für die Person richtigen Fassung - nie content_url abspielen. */
  playback_url?: string | null;
  /** Videos: grosses Standbild (404, solange nicht erzeugt). */
  poster_url?: string | null;
  /** Videos: stumme Hover-Vorschau (null, wenn keine erzeugt wird). */
  preview_url?: string | null;
  content_url: string;
  /** Bei Videos das kleine Poster (480 px), 404 solange der Media-Worker es nicht erzeugt hat. */
  thumbnail_url: string | null;
  tags_url: string;
  metadata_url: string;
  ref_label: string;
  ref_date: string | null;
  // End date of the linked Termin's range - null for a single-day Termin or when there's
  // no linked Termin. Used with ref_date/group_date to label a multi-day Termin's date
  // sections "Termin, Tag 1", "Termin, Tag 2", ... (see grouping.ts).
  ref_end_date: string | null;
  ref_href: string | null;
  /** Abgabe-Upload: Element der Abgabe (Termin bzw. Listeneintrag), aus dem die Datei stammt. */
  element_label?: string | null;
  element_date?: string | null;
  tags: string[];
  origin_tag: string;
  sharpness_score: number | null;
  exposure_score: number | null;
  face_quality_score: number | null;
  // Set once the worker has processed this file, regardless of whether a face was found -
  // face_quality_score alone can't express "analyzed, no face" (both are null then).
  face_analyzed_at: string | null;
  // Original pixel dimensions - lets the Fotos gallery reserve each tile's correct
  // aspect-ratio box before the thumbnail has loaded. Null for non-images and for images
  // uploaded before this field existed whose thumbnail hasn't been regenerated since.
  width: number | null;
  height: number | null;
  // The photo's logical date for the Fotos page's date-group headers (central priority:
  // real capture date, estimated date, upload date - see backend capture_date.py).
  group_date: string | null;
  // Where group_date comes from: real EXIF date, user estimate, upload-date fallback or the
  // protocol date. Drives the subtle date markers in the gallery.
  date_source?: PhotoDateSource;
  exif_taken_at?: string | null;
  // Calendar date only ("YYYY-MM-DD") - never carries a time or time zone.
  estimated_taken_on?: string | null;
  // Vom Benutzer korrigiertes Aufnahmedatum (Vorrang vor EXIF), floating wie exif_taken_at.
  capture_corrected_at?: string | null;
  // Short context label for that date group's header (protocol/submission/
  // event) - null when there's nothing more specific than the plain date.
  context_label: string | null;
  // Live Photo: content URL of the short MP4 played on hover (null for ordinary photos).
  live_video_url: string | null;
  // Virenprüfung: "pending" (wird geprüft), "clean", "error" (gesperrt). Fehlt bei älteren Antworten.
  scan_status?: string;
  // Markierung «Geteilt» (1.15): ein aktiver geteilter Link zeigt diese Datei gerade.
  shared_by_link?: boolean;
  // Klassifizierung (1.16, K5): wirksame Stufe (0 öffentlich, 1 intern, 2 vertraulich);
  // classification_context: "protocol"/"export" = folgt dem Protokoll bzw. Export (nicht änderbar)
  classification?: number;
  classification_context?: "protocol" | "export" | null;
  // Logisches Dokument (PDF-Ansicht, Status, Versionen) - fehlt/null bei Bildern, ZIPs usw.
  document?: DocumentSummary | null;
  // Dokument ohne Dokumentebene, das sie noch bekommt (Bestand, 1.19): «PDF-Ansicht wird erstellt»
  document_pending?: boolean;
  // Every album this file belongs to (only populated on the unscoped GET /files listing).
  albums: FileAlbumRef[];
  // Best-of ("Stern") state: within the album this item was fetched for when scoped by
  // album_id, otherwise "best-of in at least one album" (null if in no album at all).
  is_best: boolean | null;
  // Nur in der Albumansicht des Besitzers: automatisch einsortiert, noch nicht freigegeben.
  share_pending?: boolean;
};

export type AlbumTenantShareStatus = {
  tenant_public_id: string;
  // Nur bei Trust (Mandant hat schon einmal eine Freigabe angenommen), sonst null.
  tenant_name: string | null;
  tenant_profile_image_url: string | null;
  status: "pending" | "accepted" | "declined";
  invited_at: string;
  responded_at: string | null;
  // Standort (GPS) der Fotos mit diesem Partner teilen (Standard an).
  share_location: boolean;
  // Partner darf das Album öffentlich verlinken (setzt der Besitzer, Standard an).
  partner_public_links: boolean;
  // Fotos des Partners dürfen in öffentlichen Links erscheinen (setzt der Partner, Standard an).
  partner_photos_public: boolean;
};

// Eigene Freigabe in einem Album eines anderen Mandanten (nur für Partner gesetzt).
export type AlbumMyShare = {
  public_links_allowed: boolean;
  my_photos_public: boolean;
};

export type PhotoAlbum = {
  id: string;
  name: string;
  kind: PhotoAlbumKind;
  photo_count: number;
  best_of_count: number;
  cover_thumbnail_urls: string[];
  owner_tenant_name: string | null;
  shared_with: AlbumTenantShareStatus[];
  my_share: AlbumMyShare | null;
  // Gerade geteilt (Mandant eingeladen/angenommen oder aktiver Album-Link); Partner-Alben immer.
  is_shared: boolean;
  // Markierung «Geteilt» (1.15): aktiver geteilter Link der eigenen Organisation auf das Album.
  shared_by_link?: boolean;
  // Klassifizierung (1.16, K5): Stufe des Albums = Album-Standard für neue Bilder
  classification?: number;
  // Nur für den Besitzer: automatisch einsortierte Fotos, die noch freigegeben werden müssen.
  pending_share_count: number;
};

export type AlbumPendingRelease = {
  album_id: string;
  album_name: string;
  album_kind: PhotoAlbumKind;
  pending_count: number;
};

export type SharedTargetAlbum = {
  album_id: string;
  album_name: string;
};

export type AlbumShareRequest = {
  album_id: string;
  album_name: string;
  owner_tenant_name: string;
  created_at: string;
};

// Ohne Trust nur die ID (trusted=false, Rest null); mit Trust Name, Profilbild usw.
export type TenantLookup = {
  id: string;
  trusted: boolean;
  name: string | null;
  participant_count: number | null;
  profile_image_url: string | null;
};

export type ShareLinkStatus = "active" | "expired" | "revoked";

export type ShareLink = {
  id: string;
  name: string;
  url: string;
  album_name: string | null;
  file_count: number;
  created_at: string;
  created_by_name: string | null;
  expires_at: string | null;
  revoked_at: string | null;
  status: ShareLinkStatus;
  share_location: boolean;
  share_capture_date: boolean;
  share_camera: boolean;
};

export type CalendarFeedKind = "events" | "todos";

// Kalender-Abo ("Verknuepfungen"): `path` ist relativ, die eigene Origin kommt im Browser davor.
export type CalendarFeed = {
  kind: CalendarFeedKind;
  calendar_name: string;
  path: string;
  todo_scope: "mine" | "all";
  include_completed: boolean;
  hide_details: boolean;
  /** Tag-Filter (1.9): mindestens einer der Tags; leer = alles */
  filter_tags: string[];
  /** Info-Termine «Ferien & Feiertage» mitliefern (nur Termin-Abo) */
  include_holidays?: boolean;
  created_at: string;
  token_created_at: string;
  last_accessed_at: string | null;
  status: "active" | "invalid";
};

export type CalendarTagOptions = { events: string[]; todos: string[] };

export type PublicShareFile = {
  id: string;
  original_name: string;
  mime_type: string | null;
  file_size_bytes: number | null;
  is_image: boolean;
  width: number | null;
  height: number | null;
  taken_at: string | null;
  thumbnail_url: string | null;
  view_url: string | null;
  download_url: string;
  /** Seitenzahl eines Dokuments, sobald die Dokument-Pipeline es gelesen hat. */
  page_count?: number | null;
  /** Videos (1.10): view_url = abspielbare Fassung, poster_url = Standbild. */
  is_video?: boolean;
  duration_ms?: number | null;
  poster_url?: string | null;
  video_state?: "ready" | "preparing" | "unavailable" | null;
};

export type PublicShare = {
  name: string;
  context: string | null;
  is_album: boolean;
  tenant_name: string;
  expires_at: string | null;
  total_size_bytes: number;
  date_from: string | null;
  date_to: string | null;
  files: PublicShareFile[];
  download_all_url: string | null;
  /** «Alle herunterladen» lässt Videos über der ZIP-Grenze (2 GB) bzw. noch nicht bereite aus. */
  zip_omits_videos?: boolean;
};

export type SimilarityGroup = {
  best_id: string;
  images: FileOverviewItem[];
};

export type SimilarityGroupList = {
  status: "ready" | "pending" | "too_many";
  computed_at: string | null;
  groups: SimilarityGroup[];
};

export type PhotoAnalysisProgress = {
  total_images: number;
  /** Fotos und Videos (1.8); für den Zähler der Galerie */
  total_media?: number;
  analyzed_images: number;
  pending_images: number;
  active_jobs: number;
  active_job_image_count: number;
};

export type FileStats = {
  document_count: number;
  photo_count: number;
  /** Videos (1.8), getrennt von photo_count. */
  video_count?: number;
  total_bytes: number;
};

export type FileBulkDeleteResult = {
  deleted_ids: string[];
  errors: string[];
};

// POST /api/files/bulk-capture-date - je Liste die IDs der Bilder.
export type FileBulkCaptureDateResult = {
  updated_ids: string[];
  unchanged_ids: string[];
  skipped_no_date_ids: string[];
  invalid_ids: string[];
  not_found_ids: string[];
  // Verschieben, Fotos ohne Uhrzeit (nur ganze Tage wirken): unverändert bzw. nur um Tage verschoben.
  no_time_unchanged_ids?: string[];
  date_only_ids?: string[];
  // Dokumente der Auswahl (kein Aufnahmedatum, unverändert) - nur mit files.manage gemeldet.
  skipped_not_image_ids?: string[];
  // Korrektur für «Rückgängig» (Migration 0251); null, wenn nichts geändert wurde.
  batch_id?: string | null;
};

// POST /api/files/bulk-capture-date/preview - schreibt nichts.
export type CaptureEventRef = { title: string; date: string };
export type CaptureChangeSample = {
  id: string;
  name: string;
  thumbnail_url: string;
  before: string | null;
  before_has_time: boolean;
  before_source: "corrected" | "exif" | "estimated";
  after: string | null;
  after_has_time: boolean;
};
export type FileBulkCaptureDatePreview = {
  will_change: number;
  unchanged: number;
  no_date: number;
  date_only_unchanged: number;
  date_only_changed: number;
  invalid: number;
  not_found: number;
  not_image?: number;
  no_date_ids: string[];
  samples: CaptureChangeSample[];
  day_changes: number;
  event_changes: number;
  event_transitions: { from_event: CaptureEventRef | null; to_event: CaptureEventRef | null; count: number }[];
};

export type CaptureChangeBatch = {
  id: string;
  mode: "set" | "shift" | "reset";
  params: Record<string, string | number | boolean | null>;
  created_at: string;
  created_by_name: string | null;
  updated_count: number;
  remaining: number;
  undone_at: string | null;
  can_undo: boolean;
};

export type CaptureChangeUndoResult = { restored_ids: string[]; conflict_ids: string[]; not_found_ids: string[] };

// Foto-Standorte (0260, /api/photo-places, /api/place-changes)
export type { PhotoPlace, PlaceSearchHit } from "@/lib/photos/places";
export type PlaceAssignResult = {
  updated_ids: string[];
  unchanged_ids: string[];
  skipped_gps_ids: string[];
  not_found_ids: string[];
  batch_id: string | null;
};
export type PlaceChangeBatch = {
  id: string;
  mode: "set" | "clear";
  params: { place_key?: string; place_name?: string | null };
  created_at: string;
  created_by_name: string | null;
  updated_count: number;
  remaining: number;
  undone_at: string | null;
  can_undo: boolean;
};
export type PlaceChangeUndoResult = { restored_ids: string[]; conflict_ids: string[]; not_found_ids: string[] };

// Upload-Verlauf (Migration 0250, /api/upload-jobs)
export type UploadChannel =
  | "gallery" | "document" | "protocol_image" | "todo" | "submission_link" | "abgabebox" | "word_import" | "tenant_import" | "cloud_import";
export type UploadJobStatus = "open" | "processing" | "done" | "partial" | "failed" | "cancelled";
export type UploadItemStatus = "uploaded" | "duplicate" | "metadata_updated" | "rejected" | "infected" | "failed" | "discarded";
export type UploadJobCounts = {
  total: number; uploaded: number; duplicates: number; metadata_updated: number;
  rejected: number; infected: number; failed: number; discarded: number;
};
export type UploadJobRef = {
  kind: "event" | "submission" | "cycle" | "protocol" | "todo" | "import";
  id: string | null;
  label: string | null;
  on_date: string | null;
};
export type UploadJob = {
  id: string;
  channel: UploadChannel;
  actor_kind: "user" | "submission_person" | "anonymous_link" | "platform_admin" | "system";
  created_by_name: string | null;
  created_by_deleted: boolean;
  is_mine: boolean;
  status: UploadJobStatus;
  reconstructed: boolean;
  created_at: string;
  finished_at: string | null;
  counts: UploadJobCounts;
  ref: UploadJobRef | null;
  image_count?: number | null;
};
export type UploadJobList = { items: UploadJob[]; next_cursor: string | null };
export type UploadCameraGroup = {
  key: string;
  camera_make: string | null;
  camera_model: string | null;
  device_index: number | null;
  count: number;
  earliest: string | null;
  latest: string | null;
  with_time: number;
  with_gps_time: number;
  suggested_shift_minutes: number | null;
  suggestion_samples: number;
};
export type UploadJobDetail = UploadJob & {
  options: Record<string, unknown>;
  import_job_id: string | null;
  cameras: UploadCameraGroup[];
  file_count: number;
};
export type UploadItemFileState = "ok" | "trashed" | "deleted" | "infected_later" | "scan_pending" | "hidden";
export type UploadJobItemFile = { id: string | null; state: UploadItemFileState; is_image: boolean; is_video?: boolean; thumbnail_url: string | null };
export type UploadJobItem = {
  id: number;
  position: number;
  name: string | null;
  status: UploadItemStatus;
  reason_code: string | null;
  reason_params: Record<string, string | number>;
  source: "server" | "client";
  size_bytes: number | null;
  mime_type: string | null;
  applied: string[];
  file: UploadJobItemFile | null;
  existing_file: UploadJobItemFile | null;
};
export type UploadJobItemList = { items: UploadJobItem[]; next_cursor: number | null };
export type UploadJobFileIds = { file_ids: string[]; total: number; truncated: boolean };
export type UploadJobOfFile = {
  id: string;
  channel: UploadChannel;
  created_at: string;
  created_by_name: string | null;
  uploaded_count: number;
  reconstructed: boolean;
  /** Datei-Import (channel cloud_import): zip, folder, microsoft, google_drive, google_photos, dropbox, webdav (1.10.2) */
  import_source?: string | null;
};

// Papierkorb (Migration 0199): GET /api/files/trash
export type FileTrashItem = {
  id: string;
  original_name: string;
  mime_type: string | null;
  file_size_bytes: number | null;
  is_image: boolean;
  thumbnail_url: string | null;
  deleted_at: string;
  deleted_by_name: string | null;
  purge_at: string;
  days_left: number;
};

export type FileTrashList = {
  items: FileTrashItem[];
  total_bytes: number;
  retention_days: number;
};

export type FileTrashActionResult = {
  file_ids: string[];
  errors: string[];
};

export type PhotoAnalysisJob = {
  id: string;
  status: "queued" | "running" | "done" | "failed";
  image_count: number;
  created_at: string;
  started_at: string | null;
  finished_at: string | null;
  error: string | null;
};

export type GalleryUploadJob = {
  id: string;
  status: "queued" | "running" | "done" | "failed";
  // null until a ZIP has been opened and its matching entries counted - see
  // GalleryUploadModal/gallery-upload-progress.tsx.
  total_files: number | null;
  processed_files: number;
  imported_count: number;
  error_count: number;
  created_at: string;
  started_at: string | null;
  finished_at: string | null;
  error: string | null;
  // Vorgang im Upload-Verlauf (0250)
  upload_job_id?: string | null;
};

export type PhotoDateSource = "corrected" | "display" | "exif" | "estimated" | "upload" | "context";

export type MetadataField = "taken_at" | "gps" | "camera" | "dimensions" | "orientation" | "estimated_taken_on" | "live_video";

// Per-file outcome of an upload (see backend UploadFileResult).
export type UploadFileStatus = "uploaded" | "skipped" | "metadata_updated" | "failed";

export type UploadFileResult = {
  name: string;
  status: UploadFileStatus;
  file_id?: string | null;
  applied?: MetadataField[];
  conflicts?: MetadataField[];
  message?: string | null;
  // Grund eines Fehlschlags (siehe backend UploadFailureCode) - übersetzt statt Servertext.
  code?: UploadFailureCode | null;
  params?: Record<string, string | number>;
  // Hinweis zu einer gespeicherten Datei (1.14): Vorschau folgt, weil die Bildverarbeitung ausfiel
  notice?: "preview_pending" | null;
};

export type UploadFailureCode =
  | "too_large"
  | "unsupported_format"
  | "scan_failed"
  | "infected"
  | "quota_exceeded"
  | "heic_unreadable"
  | "rule_violation"
  // Bildverarbeitung (Parser-Dienst, 1.14) nicht erreichbar: HEIC nicht umgewandelt, nicht gespeichert
  | "processing_unavailable"
  // Betrieb hat Video-Uploads abgeschaltet (VIDEO_UPLOADS_ENABLED=false, 1.8)
  | "videos_disabled";

export type GalleryUploadJobDetail = GalleryUploadJob & {
  imported_items: FileOverviewItem[];
  errors: string[];
  file_results?: UploadFileResult[];
};

export type DocumentUploadResult = {
  items: FileOverviewItem[];
  errors: string[];
  file_results?: UploadFileResult[];
  upload_job_id?: string | null;
};

export type UploadPrecheckStatus = "upload_required" | "already_exists" | "metadata_updated" | "fallback_required";

export type UploadPrecheckResult = {
  client_id: string;
  status: UploadPrecheckStatus;
  file_id: string | null;
  applied: MetadataField[];
  conflicts: MetadataField[];
  /** Das vorhandene Bild hat schon ein Live-Video (1.12). */
  has_live_video?: boolean;
};

export type GpsMetadata = {
  latitude: number;
  longitude: number;
  altitude_m: number | null;
  direction_deg: number | null;
  accuracy_m: number | null;
  timestamp: string | null;
  source: string | null;
};

export type StoredFileMetadata = {
  id: string;
  original_name: string;
  mime_type: string | null;
  file_size_bytes: number | null;
  created_at: string;
  checksum_sha256: string | null;
  source: FileOverviewSource;
  ref_label: string;
  ref_date: string | null;
  tags: string[];
  origin_tag: string;
  width: number | null;
  height: number | null;
  exif_taken_at: string | null;
  exif_camera: string | null;
  uploaded_by_name: string | null;
  exif_taken_offset?: string | null;
  exif_taken_source?: string | null;
  estimated_taken_on?: string | null;
  estimated_taken_set_at?: string | null;
  estimated_taken_set_by_name?: string | null;
  // Korrigiertes Aufnahmedatum (Vorrang vor EXIF); ohne Uhrzeit technisch 12:00.
  capture_corrected_at?: string | null;
  capture_corrected_has_time?: boolean;
  capture_corrected_set_at?: string | null;
  capture_corrected_set_by_name?: string | null;
  // Stand der Bilddatei (Migration 0203): nur Hinweis, die Anzeige liest immer die Datumsfelder oben.
  capture_file_state?: "pending" | "written" | "unsupported" | "failed" | null;
  // Anzeigedatum vom Termin einer Abgabe (1.19 B++): weich, die Bilddatei bleibt unverändert
  display_date?: string | null;
  effective_date?: string | null;
  date_source?: PhotoDateSource;
  camera_make?: string | null;
  camera_model?: string | null;
  gps?: GpsMetadata | null;
  can_edit_capture_date?: boolean;
  // Herkunftsvorgang im Upload-Verlauf - nur, wenn die Person ihn sehen darf
  upload_job?: UploadJobOfFile | null;
  // Ortsname (0260) für alle, die das Foto sehen; Koordinaten nur in gps
  place?: PhotoPlace | null;
  /** Videos (1.8): technische Angaben, null für Bilder */
  video?: StoredFileVideoMetadata | null;
  /** Projekt der Datei (1.19) - nur, wenn die Person das Projekt sieht */
  project?: { id: string; number: number; title: string } | null;
};

export type SubmissionUploadLogEntry = {
  id: string;
  element_ref: string;
  status: string;
  error_message: string | null;
  created_at: string;
};

/** Hinweis «Anzeigedatum auf Termin-Datum gesetzt» im Upload-Verlauf (1.19 B++). */
export type SubmissionDisplayDateNotice = {
  id: string;
  element_ref: string;
  target_date: string;
  file_count: number;
  status: "pending" | "confirmed" | "undone" | "capture_written";
  failed_count: number;
  created_at: string;
  submitted_at: string | null;
  decided_at: string | null;
  decided_by_name: string | null;
};

export type SubmissionDisplayDateNoticeList = {
  notices: SubmissionDisplayDateNotice[];
  can_manage: boolean;
  can_write_capture: boolean;
};

export type SubmissionDisplayDateNoticeResult = { updated: number; files: number; failed: number };

export type SubmissionElementStatusEntry = {
  element_ref: string;
  label: string;
  window_start: string | null;
  window_end: string | null;
  /** Datum des Anlasses (nur Termin-Abgaben, 1.15) */
  event_date?: string | null;
  status: SubmissionElementStatus;
  submitted_at: string | null;
  upload_id: string | null;
  files: SubmissionFile[];
  responsible_participant_id: string | null;
  /** Alle Verantwortlichen (mehrere = gemeinsam); responsible_participant_id ist die erste */
  responsible_participant_ids?: string[];
  /** Namen der Verantwortlichen in derselben Reihenfolge (auch ohne participants.read, 1.12.2) */
  responsible_participant_names?: string[];
  /** Über den persönlichen Link zurückgezogene Dateien, wiederherstellbar */
  withdrawn_count?: number;
};


export type UserSummary = {
  id: string;
  first_name: string | null;
  last_name: string | null;
  display_name: string;
  email: string | null;
  preferred_language: string;
  is_active: boolean;
  joined_at?: string | null;
  /** Austrittsdatum (inklusiv); danach ist der Login gesperrt (AppUser.has_left) */
  left_at?: string | null;
  external_identity_json: Record<string, unknown>;
  tenant_id: string;
  tenant_name: string;
  roles: RoleRef[];
  login_enabled: boolean;
  /** Mindestens ein MFA-Faktor eingerichtet */
  mfa_enabled?: boolean;
  /** Neue Login-Adresse wartet auf Bestätigung per Link (1.10); die bisherige gilt weiter */
  pending_email?: string | null;
  pending_email_expires_at?: string | null;
  /** Haltefrist (1.13): bestätigt, wirksam ab */
  pending_email_effective_at?: string | null;
  created_at: string;
  updated_at: string;
} & ExternalOwnership;

export type AdminTenantUser = {
  user_id: string;
  email: string | null;
  display_name: string;
  roles: RoleRef[];
  login_enabled: boolean;
  is_active: boolean;
};

export type AdminSessionInfo = {
  authenticated: boolean;
  admin: { id: string; email: string; display_name: string; role: "owner" | "support" } | null;
  /** Passwort aus einem Datenleck bekannt (Migration 0219): Hinweis mit Pflicht zur Änderung */
  password_breached?: boolean;
};

export type AdminLoginResponse = AdminSessionInfo & {
  mfa: PendingMfaLogin | null;
};

export type AdminTenantSummary = {
  id: string;
  name: string;
  profile_image_path: string | null;
  profile_image_url: string | null;
  participant_count: number;
  user_count: number;
  created_at: string;
  storage_used_bytes: number;
  storage_quota_bytes: number | null;
  enabled_features: string[];
  read_only_features: string[];
  addon_features: string[];
  plan_code: string | null;
  plan_name: string | null;
  billing_cycle: "monthly" | "yearly";
  user_limit_override: number | null;
  effective_user_limit: number | null;
  plan_storage_bytes: number | null;
  package_storage_bytes: number;
  effective_storage_quota_bytes: number | null;
  assigned_storage_packages: AdminTenantStoragePackage[];
  discount_percent: number;
  billing_note: string | null;
  billing_start_date: string | null;
  contract_ends_on: string | null;
  show_on_website: boolean;
  // Identitätsprüfung (Admin-Redesign: Status «nicht verifiziert»)
  identity_verified_at?: string | null;
  /** hocX Nonprofit (Zulassung, Berechtigung = Zulassung + Verifizierung, Plan ist Nonprofit-Plan) */
  nonprofit_approved_at?: string | null;
  nonprofit_eligible?: boolean;
  plan_nonprofit_only?: boolean;
  // Zur Löschung vorgemerkt (1.13): gesperrt bis zur endgültigen Löschung ab deletion_due_at
  deletion_scheduled_at?: string | null;
  deletion_due_at?: string | null;
};

export type AdminTenantStoragePackage = {
  package_code: string;
  name: string;
  bytes: number;
  quantity: number;
  total_bytes: number;
};

export type AdminStoragePackage = {
  code: string;
  name: string;
  bytes: number;
  price_monthly_rp: number | null;
  price_yearly_rp: number | null;
  sort_order: number;
  is_bookable: boolean;
  tenant_count: number;
};

export type AdminStoragePackageWrite = {
  name: string;
  bytes: number;
  price_monthly_rp: number | null;
  price_yearly_rp: number | null;
  sort_order: number;
  is_bookable: boolean;
};

// JSON-Export/-Import des Preiskatalogs (backend/app/schemas/catalog_config.py).
export type CatalogImportRequest = {
  config: Record<string, unknown>;
  overwrite: boolean;
  base_fingerprint?: string | null;
};

export type CatalogFieldChange = {
  field: string;
  old: unknown;
  new: unknown;
};

export type CatalogImportChange = {
  entity: "feature" | "plan" | "storage_package";
  code: string;
  name: string;
  action: "create" | "update" | "delete" | "deactivate";
  changes: CatalogFieldChange[];
  tenant_count: number;
};

export type CatalogImportPreview = {
  overwrite: boolean;
  changes: CatalogImportChange[];
  errors: string[];
  unchanged_count: number;
  base_fingerprint: string;
};

export type AdminTenantStoragePackageItem = {
  package_code: string;
  quantity: number;
};

export type AdminTenantStoragePackagesUpdate = {
  items: AdminTenantStoragePackageItem[];
};

export type AdminFeature = {
  code: string;
  name: string;
  description: string | null;
  standalone_price_monthly_rp: number | null;
  /** Anzahl Mandanten, die das Feature gebucht haben */
  tenant_count?: number;
};

export type AdminFeatureUpdate = {
  name: string;
  description: string | null;
  standalone_price_monthly_rp: number | null;
};

export type AdminPlan = {
  code: string;
  name: string;
  price_monthly_rp: number | null;
  price_yearly_rp: number | null;
  included_user_limit: number | null;
  included_storage_bytes: number | null;
  /** KI-Assistent B1: Gratis-Kontingent je Monat in «Fragen» (null = keines). */
  included_assistant_credits: number | null;
  /** KI-Assistent (1605): Kostendeckel je Monat in Rappen Einkauf (null = keiner). */
  assistant_cost_cap_rp: number | null;
  sort_order: number;
  feature_codes: string[];
  description: string | null;
  is_bookable: boolean;
  is_featured: boolean;
  /** Priorität bei Überlast: 0 niedrig, 1 normal, 2 hoch. */
  load_priority: LoadPriority;
  /** hocX Nonprofit: nur für zugelassene und verifizierte Organisationen buchbar. */
  nonprofit_only: boolean;
  tenant_count: number;
};

export type LoadPriority = 0 | 1 | 2;

export type AdminPlanWrite = {
  name: string;
  price_monthly_rp: number | null;
  price_yearly_rp: number | null;
  included_user_limit: number | null;
  included_storage_bytes: number | null;
  /** KI-Assistent B1: Gratis-Kontingent je Monat in «Fragen» (null = keines). */
  included_assistant_credits: number | null;
  /** KI-Assistent (1605): Kostendeckel je Monat in Rappen Einkauf (null = keiner). */
  assistant_cost_cap_rp: number | null;
  sort_order: number;
  feature_codes: string[];
  description: string | null;
  is_bookable: boolean;
  is_featured: boolean;
  load_priority: LoadPriority;
  nonprofit_only: boolean;
  /** Nur beim Anlegen ausgewertet; leer = aus dem Namen erzeugt. */
  code?: string | null;
};

/** Preiskarte der oeffentlichen Website (GET /api/public/plans) - nur buchbare Plaene. */
export type PublicPlan = {
  code: string;
  name: string;
  description: string | null;
  price_monthly_rp: number | null;
  price_yearly_rp: number | null;
  included_user_limit: number | null;
  included_storage_bytes: number | null;
  is_featured: boolean;
  /** hocX Nonprofit: getrennt darstellen; keine Buchungsberechtigung für alle. */
  nonprofit_only: boolean;
  features: { code: string; name: string }[];
};

/** Zeile der Funktionsvergleichs-Tabelle der Website (GET /api/public/plan-comparison). */
export type PublicFeature = {
  code: string;
  name: string;
  description: string | null;
  // Produktmodul (permissions/features.json), "other" für Features nur aus der Datenbank
  module: string;
  standalone_price_monthly_rp: number | null;
};

export type PublicPlanComparison = {
  plans: PublicPlan[];
  features: PublicFeature[];
  /** Mindestens ein buchbares Speicher-Zusatzpaket im Katalog */
  storage_packages_available?: boolean;
};

/** Abgerundete Anzahl Organisationen (GET /api/public/customers/count), null unter der Mindestzahl. */
export type PublicCustomerCount = { organizations_at_least: number | null };

/** Kunde fuer "Im Einsatz bei" auf der oeffentlichen Website (GET /api/public/customers). */
export type PublicCustomerLogo = {
  /** Relative URL mit nicht erratbarer Kennung (GET /api/public/customers/logos/<key>.png) */
  url: string;
  /** Pixelmasse des ausgelieferten PNG (doppelte Anzeigegrösse) */
  width: number;
  height: number;
};

export type PublicCustomer = {
  name: string;
  logo: PublicCustomerLogo | null;
};

export type AdminTenantSubscriptionUpdate = {
  plan_code: string | null;
  billing_cycle: "monthly" | "yearly";
  user_limit_override: number | null;
  discount_percent: number;
  billing_note: string | null;
  billing_start_date: string | null;
  contract_ends_on: string | null;
};

export type AdminTenantCreate = {
  name: string;
  plan_code: string | null;
  billing_cycle: "monthly" | "yearly";
};

/** Zähler der Status-Filter: alle Mandanten, unabhängig von Suche und Filter */
export type AdminTenantStatusCounts = { all: number; read_only: number; contract_ending: number; unverified: number; storage_full: number };

export type AdminTenantPage = {
  items: AdminTenantSummary[];
  total: number;
  status_counts?: AdminTenantStatusCounts;
};

// User-facing groupings (see storage_service.py's docstring): uploaded images, other uploads,
// generated PDF exports, and the catch-all "everything else" bucket.
// videos: Original-Videos; video_copies: Abspielkopien und Hover-Vorschauen (1.8)
export type StorageCategoryKey = "photos" | "videos" | "video_copies" | "files" | "protocols" | "trash" | "other";

export type StorageCategoryUsage = {
  key: StorageCategoryKey;
  label: string;
  bytes: number;
};

export type StorageUsageRead = {
  total_bytes: number;
  quota_bytes: number | null;
  categories: StorageCategoryUsage[];
};

/** Verlauf 12 Monate und Prognose für Abo & Nutzung › Speicher (1.11, GET /api/storage/history). */
export type StorageJumpRead = {
  month: string;
  growth_bytes: number;
  kind: "event" | "album" | "assignment" | "protocol" | "cloud_import" | "photos";
  bytes: number;
  /** Nur, wenn die Person das Objekt sehen darf; sonst generischer Text */
  title: string | null;
};

export type StorageHistoryRead = {
  points: { month: string; bytes: number }[];
  /** Auffälliger Monatszuwachs mit Ursache (1.11) */
  jump?: StorageJumpRead | null;
  collecting_since: string | null;
  rate_bytes_per_month: number | null;
  months_left: number | null;
  quota_bytes: number | null;
};

export type PlatformStorageHint =
  | { code: "capacity_unknown" }
  | { code: "runway_short"; days: number; threshold: number }
  | { code: "oversold"; factor: number; ratio: number }
  | { code: "price_missing" };

export type PlatformStorageSettings = {
  price_rp_per_tb_month: number | null;
  oversell_factor: number;
  runway_warn_days: number;
  updated_at: string | null;
};

/** Plattform-Speicherübersicht (1.11, GET /api/admin/storage/usage-overview). */
export type PlatformStorageOverview = {
  mode: "local" | "external";
  provider: string | null;
  used_bytes: number;
  database_bytes: number | null;
  namespaces: Record<string, number>;
  measured_on: string | null;
  capacity_bytes: number | null;
  capacity_configured: boolean;
  sold_bytes: number;
  oversell_ratio: number | null;
  free_bytes: number | null;
  rate_bytes_per_month: number | null;
  runway_days: number | null;
  monthly_cost_rp: number | null;
  sold_value_rp: number | null;
  history: { month: string; values: { used?: number; sold?: number; capacity?: number } }[];
  hints: PlatformStorageHint[];
  settings: PlatformStorageSettings;
};

export type PlatformStorageTenantRow = {
  tenant_id: string;
  name: string;
  quota_bytes: number | null;
  used_bytes: number;
  share: number | null;
  trend_30d_bytes: number | null;
};

export type PlatformStorageTenants = { total: number; over_80_count: number; items: PlatformStorageTenantRow[] };

export type TenantCleanupCategory = "protocols" | "list_entries" | "lists_full" | "events" | "todos" | "participants" | "documents";

export type TenantCleanupCounts = {
  protocols: number;
  list_entries: number;
  lists_full: number;
  events: number;
  todos: number;
  participants: number;
  documents: number;
};

export type AdminDomainSummary = {
  id: string;
  tenant_id: string;
  tenant_name: string;
  purpose: TenantDomainPurpose;
  domain: string;
  status: "pending" | "active";
  is_healthy: boolean;
  last_checked_at: string | null;
  verified_at: string | null;
  created_at: string;
  /** Prüf-Job (1.10): Ablauf des ausgelieferten Zertifikats und Code der letzten Prüfung */
  cert_expires_at?: string | null;
  check_code?: DomainCheckCode | null;
};

export type DomainCheckCode = "ok" | "not_booked" | "no_target" | "dns_missing" | "dns_mismatch" | "tls_invalid" | "tls_unreachable";

/** Drawer im Adminportal: erwartetes/gefundenes DNS-Ziel der letzten Prüfung */
export type AdminDomainDetail = AdminDomainSummary & {
  expected_host: string | null;
  expected_ips: string[];
  found_ips: string[];
  tls: string | null;
  detail_checked_at: string | null;
};

/** Kennzahlen der Domain-Übersicht: alle Domains, unabhängig von Suche und Filter. */
export type AdminDomainCounts = { total: number; active: number; pending: number; unreachable: number };

export type AdminDomainPage = {
  items: AdminDomainSummary[];
  total: number;
  counts?: AdminDomainCounts;
};

/** Zeile der Benutzersuche im Plattform-Admin: UserSummary plus Angaben aus vorhandenen Daten */
export type AdminUserSummary = UserSummary & {
  /** Letzte erfolgreiche Anmeldung laut Anmeldeprotokoll; null = keine in der Aufbewahrungsfrist */
  last_login_at?: string | null;
  mfa_passkey_count?: number;
  mfa_totp?: boolean;
  /** Offene Einladung für ein Konto ohne Login */
  invite_pending?: boolean;
};

export type AdminUserPage = {
  items: AdminUserSummary[];
  total: number;
};

export type SystemErrorLogEntry = {
  id: string;
  source: string;
  tenant_id: string | null;
  tenant_name: string | null;
  actor_email: string | null;
  request_method: string | null;
  request_path: string | null;
  status_code: number | null;
  error_type: string;
  error_message: string;
  traceback: string | null;
  created_at: string;
};

export type NotificationLogEntry = {
  id: string;
  created_at: string;
  deliver_after: string;
  sent_at: string | null;
  tenant_name: string;
  recipient_name: string;
  recipient_email: string | null;
  kind: string;
  status: "pending" | "sent" | "skipped" | "failed";
  skip_reason: string | null;
  attempts: number;
  last_error: string | null;
  /** «Erneut senden» (1.10): nur fehlgeschlagene Mails */
  can_retry?: boolean;
};

export type NotificationLogPage = {
  items: NotificationLogEntry[];
  total: number;
  /** Anzahl je Ergebnis über das ganze Protokoll (Kennzahlen), unabhängig von Suche und Filtern */
  counts?: Partial<Record<NotificationLogEntry["status"], number>>;
};

export type SystemErrorLogPage = {
  items: SystemErrorLogEntry[];
  total: number;
};

/** Kennzahlen des Fehlerprotokolls für die letzten 24 Stunden (nur Zählwerte) */
export type SystemErrorLogSummary = {
  last_24h: number;
  previous_24h: number;
  tenants_24h: number;
  top_error_type: string | null;
  top_error_count: number;
  /** Fehlergruppen mit Status «offen» (1.10) */
  open_groups?: number;
};

export type ErrorGroupStatus = "open" | "resolved" | "ignored";

export type SystemErrorLogGroup = {
  error_type: string;
  /** Nur bei Gruppierung nach Route: Methode und Pfad mit «{id}» statt Kennungen */
  route?: string | null;
  count: number;
  tenants: number;
  first_at: string;
  last_at: string;
  /** Nur bei Gruppierung nach Route (1.10): Fingerabdruck und Bearbeitungsstand */
  fingerprint?: string | null;
  status?: ErrorGroupStatus | null;
  status_changed_at?: string | null;
  status_changed_by?: string | null;
  regressed_at?: string | null;
  note?: string | null;
};

export type SystemErrorLogFilterOptions = {
  error_types: string[];
  sources: string[];
};

// Same backend upload-source enum as FileOverviewSource - reused rather than redeclared
// with its own member order (audit fix, 2026-09-17: a fifth source added to one but not
// the other used to compile fine on both sides, and the un-updated view would silently
// fall through its `?? entry.source` fallback and show the raw enum string instead).
// Ausnahme: Protokollexporte sind keine Uploads und erscheinen in der Pipeline-Ansicht nicht.
export type UploadPipelineSource = Exclude<FileOverviewSource, "protocol_export">;

export type UploadPipelineFileEntry = {
  id: string;
  tenant_id: string;
  tenant_name: string;
  original_name: string;
  mime_type: string | null;
  file_size_bytes: number | null;
  source: UploadPipelineSource;
  origin_tag: string;
  scan_status: string;
  created_at: string;
};

export type UploadPipelineStatusPage = {
  items: UploadPipelineFileEntry[];
  total: number;
};

export type UploadPipelineSummaryEntry = {
  source: UploadPipelineSource;
  scan_status: string;
  count: number;
};

export type AbgabeboxQuarantineEntry = {
  tenant_id: string | null;
  tenant_name: string | null;
  assignment_id: number | null;
  file_name: string;
  age_seconds: number;
  file_size_bytes: number;
};

export type UploadPipelineOverview = {
  summary: UploadPipelineSummaryEntry[];
  files: UploadPipelineStatusPage;
  abgabebox_quarantine: AbgabeboxQuarantineEntry[];
};

export type JobState = "ok" | "running" | "failing" | "overdue" | "never_run";
export type JobCategory = "virus_scan" | "photo_analysis" | "uploads" | "cleanup" | "maintenance" | "backup" | "storage" | "documents";

export type JobStatusEntry = {
  name: string;
  // false = Job meldet sich, steht aber nicht in backend/app/core/job_registry.py
  registered: boolean;
  kind: "loop" | "worker" | "host_cron" | null;
  service: string | null;
  category: JobCategory | null;
  interval_seconds: number | null;
  max_silence_seconds: number | null;
  state: JobState;
  last_status: "running" | "success" | "failure" | null;
  last_started_at: string | null;
  last_finished_at: string | null;
  last_success_at: string | null;
  last_failure_at: string | null;
  last_heartbeat_at: string | null;
  last_duration_ms: number | null;
  last_error: string | null;
  consecutive_failures: number;
  run_count: number;
  failure_count: number;
  /** Handaktion (1.10): darf von Hand angestossen werden; offene Anforderung seit */
  manual?: boolean;
  trigger_pending_since?: string | null;
};

export type JobStatusOverview = {
  items: JobStatusEntry[];
  generated_at: string;
};

export type JobRunEntry = {
  id: number;
  status: "success" | "failure";
  started_at: string;
  finished_at: string;
  duration_ms: number;
  error: string | null;
};

export type JobRunPage = {
  items: JobRunEntry[];
  total: number;
};

export type HealthStatus = "ok" | "warning" | "critical" | "unknown";

export type ContainerStatusEntry = {
  name: string;
  service: string;
  container_id: string;
  state: string;
  health: string | null;
  health_output: string | null;
  restart_count: number;
  started_at: string | null;
  exit_code: number | null;
  oom_killed: boolean;
  image: string | null;
  version: string | null;
  cpu_percent: number | null;
  memory_bytes: number | null;
  memory_limit_bytes: number | null;
  /** Davon aktiver Page-Cache (freigebbar); fehlt bei älteren Snapshots. */
  memory_cache_bytes?: number | null;
  /** Nicht freigebbarer Speicher (anon + shmem), Basis der Warnung "memory_high". */
  memory_unreclaimable_bytes?: number | null;
  status: HealthStatus;
  reasons: string[];
};

export type HealthCheckEntry = {
  key: string;
  status: HealthStatus;
  params: Record<string, string | number | null>;
  error: string | null;
};

export type SystemHealthSnapshot = {
  collected_at: string;
  docker_configured: boolean;
  docker_available: boolean;
  docker_error: string | null;
  compose_project: string | null;
  containers: ContainerStatusEntry[];
  checks: HealthCheckEntry[];
};

export type SystemProblem = {
  key: string;
  source: "monitor" | "container" | "check" | "job" | "email";
  subject: string;
  reason: string;
  severity: "warning" | "critical";
  title: string;
  message: string;
  first_seen_at: string | null;
};

export type SystemHealthEvent = {
  id: number;
  kind: "problem" | "resolved" | "container_restart";
  subject: string;
  reason: string | null;
  severity: "info" | "warning" | "critical";
  title: string;
  message: string;
  created_at: string;
  /** Von ntfy angenommen; null = (noch) nicht zugestellt */
  notified_at?: string | null;
};

/** Abgewiesene neue Nutzer bei Überlast je Mandant (letzte 7 Tage). */
export type OverloadTenant = {
  tenant_id: string | null;
  tenant_name: string | null;
  plan_name: string | null;
  load_priority: LoadPriority;
  rejected: number;
  users: number;
  first_at: string;
  last_at: string;
};

export type SystemStatus = {
  snapshot: SystemHealthSnapshot | null;
  stale: boolean;
  problems: SystemProblem[];
  events: SystemHealthEvent[];
  overload: OverloadTenant[];
};

export type NotificationSettings = {
  ntfy_enabled: boolean;
  ntfy_server_url: string | null;
  ntfy_topic: string | null;
  ntfy_token_set: boolean;
  admin_url: string | null;
  reminder_hours: number;
  status_token: string | null;
  status_url: string | null;
  status_token_set: boolean;
  status_token_hint: string | null;
  last_sent_at: string | null;
  last_send_error: string | null;
  last_send_error_at: string | null;
};

export type NotificationSettingsWrite = {
  ntfy_enabled: boolean;
  ntfy_server_url: string | null;
  ntfy_topic: string | null;
  // null = unverändert, "" = entfernen
  ntfy_token: string | null;
  admin_url: string | null;
  reminder_hours: number;
};

export type NotificationTestResult = {
  ok: boolean;
  error: string | null;
};

export type PlatformAdminSummary = {
  id: string;
  email: string;
  display_name: string;
  is_active: boolean;
  role: "owner" | "support";
  created_at: string;
  updated_at: string;
  /** Nur in der Admin-Liste (1.5.1) */
  passkey_count?: number | null;
  last_login_at?: string | null;
};

export type TemplateSummary = {
  id: string;
  tenant_id?: string;
  name: string;
  /** Standard-Lesekreis für neue Protokolle (1.15, K2); null = bisherige Regel */
  default_reading_circle_id?: string | null;
  /** Klassifizierung (1.15, K3): Standardstufe neuer Protokolle (1 intern, 2 vertraulich) */
  classification?: number;
  /** Protokolle dürfen trotz Bussen/Personaldaten «intern» bleiben (nur mit Erlaubnis der Organisation) */
  sensitive_content_internal?: boolean;
  description?: string | null;
  next_event_id?: string | null;
  last_event_id?: string | null;
  todo_due_event_tag?: string | null;
  protocol_number_pattern?: string | null;
  title_pattern?: string | null;
  auto_create_next_protocol?: boolean;
  cycle_config_id?: string | null;
  cycle_config?: CycleConfigSummary | null;
  version: number;
  status: string;
  created_by?: string | null;
  created_at?: string;
  updated_at?: string;
};

export type CycleConfigSummary = {
  id: string;
  tenant_id: string;
  name: string;
  reset_month: number;
  reset_day: number;
  name_pattern?: string | null;
  /** Hauptzyklus des Mandanten (1.11): überall vorausgewählt, genau einer je Mandant */
  is_primary?: boolean;
  created_at?: string;
  updated_at?: string;
};

export type CycleAssignment = {
  cycle_config_id: string;
  cycle_year: number;
};

export type CycleInfo = {
  cycle_year: number;
  name: string;
};

export type TableSnapshotTableSummary = {
  table_name: string;
  row_count: number;
  created_at: string;
  is_edited: boolean;
  edited_at?: string | null;
};

export type TableSnapshotCycleSummary = {
  cycle_config_id: string;
  cycle_config_name: string;
  cycle_year: number;
  has_snapshot: boolean;
  tables: TableSnapshotTableSummary[];
};

export type TableSnapshotListReconstructDraft = {
  source: "live" | "snapshot";
  source_cycle_year: number | null;
  definition_values: Record<string, unknown>;
  entries: Record<string, unknown>[];
};

export type TableSnapshotRowsRead = {
  table_name: string;
  cycle_year: number;
  row_count: number;
  is_edited: boolean;
  rows: Record<string, unknown>[];
};

export type ParticipantSummary = {
  /** Personen ohne Login: E-Mail-Benachrichtigungen vom Admin eingeschaltet (Migration 0170) */
  notify_without_login?: boolean;
  id: string;
  tenant_id: string;
  login_enabled?: boolean;
  first_name: string | null;
  last_name: string | null;
  display_name: string;
  email: string | null;
  is_active: boolean;
  joined_at: string | null;
  left_at: string | null;
  exclude_from_attendance?: boolean;
  created_at: string;
  updated_at: string;
  /** Nur Mitgliederliste/Personenseite: Login aktiv, eingeladen oder keiner */
  login_status?: "active" | "invited" | "none";
  /** Übername (1.17), für alle mit participants.read sichtbar */
  nickname?: string | null;
  // Letzte erfolgreiche Anmeldung; nur mit access.manage
  last_login_at?: string | null;
  /** Neue Login-Adresse wartet auf Bestätigung per Link (1.10), nur für Verwaltende */
  pending_email?: string | null;
  pending_email_expires_at?: string | null;
  /** Haltefrist (1.13): bestätigt, wirksam ab */
  pending_email_effective_at?: string | null;
  roles?: RoleRef[];
  /** Bussentarif (null = Standard); nur mit finances.read gefüllt */
  tariff_id?: string | null;
  /** Von hitobito gepflegt (1.11): midata | jubla | cevi | other, sonst null */
  external_source?: string | null;
} & ExternalOwnership;

/** Datenhoheit hitobito (1.12): verknüpfte Person - diese Felder führt hitobito (in hocX nur
 * lesend), Link zur Person in hitobito, offene Login-Adresse stammt aus hitobito. */
export type ExternalOwnership = {
  external_source?: string | null;
  /** Name der Datenbank (MiData, jubla.db, cevi.db bzw. Verbindungsname) für sichtbare Texte statt «hitobito» */
  external_source_name?: string | null;
  external_managed_fields?: string[];
  external_url?: string | null;
  external_pending_email?: boolean;
  /** Abweichende Login-Adresse aus hitobito (1.12): nur ein Vorschlag, nie automatisch übernommen */
  external_email_suggestion?: string | null;
  /** «Ignorieren»: Hinweis ausgeblendet, die Adresse bleibt über eine dezente Aktion übernehmbar */
  external_email_suggestion_hidden?: boolean;
};

export type ParticipantBulkResult = {
  done: string[];
  skipped: { participant_id: string; reason: string }[];
};

export type EventSummary = {
  id: string;
  tenant_id: string;
  event_date: string;
  event_end_date: string | null;
  // Lookup-table code, deliberately kept as a small numeric id - not migrated to public_id.
  event_category_id: number;
  tag: string | null;
  title: string;
  description: string | null;
  participant_count: number;
  is_cancelled: boolean;
  organizer_ids: string[] | null;
  leadership_ids: string[] | null;
  participant_ids: string[] | null;
  spezial1_ids: string[] | null;
  spezial2_ids: string[] | null;
  spezial3_ids: string[] | null;
  location: string | null;
  spezial_text1: string | null;
  spezial_text2: string | null;
  spezial_text3: string | null;
  /** Uhrzeiten als «HH:MM:SS» (API) bzw. «HH:MM» beim Speichern; null = keine Angabe. */
  start_time?: string | null;
  end_time?: string | null;
  spezial_time1?: string | null;
  spezial_time2?: string | null;
  /** Frei benennbare Zahlen (1.12, Alias/Ausblenden wie die übrigen Spezialfelder); null = keine Angabe. */
  spezial_count1?: number | null;
  spezial_count2?: number | null;
  spezial_count3?: number | null;
  /** Programm (Markdown), wie Beschreibung und Spezial-Texte. */
  program?: string | null;
  cycle_assignments: CycleAssignment[];
  /** Aus einer externen Quelle verwaltet (OpenHolidays bzw. hitobito-Anlass); managed false = von Hand
   * geändert bzw. Verknüpfung aufgehoben. Nur hitobito: gesperrte Felder, Zustand, Zahlen. */
  integration_source?: EventIntegrationSource | null;
  /** Anwesenheit pro Termin (1.16): Schalter, Einladungskreis (null = Vorgabe), Frist, abgeschlossen. */
  attendance_enabled?: boolean;
  invitation_circle_id?: string | null;
  rsvp_deadline_hours?: number | null;
  attendance_closed_at?: string | null;
  // Klassifizierung (1.16, K6): gewählte Stufe und Mindeststufe; wirksam ist das Maximum
  classification?: number;
  classification_min?: number;
  // Herkunft (1.17): im Protokoll-Editor angelegt; Details über GET /events/{id}/origin
  has_origin_protocol?: boolean;
  created_at: string;
  updated_at: string;
};

export type EventOrigin = {
  from_protocol: boolean;
  protocol_id: string | null;
  title: string | null;
  protocol_date: string | null;
};

export type EventIntegrationSource = {
  provider: string;
  managed: boolean;
  locked_fields?: string[];
  link_id?: string | null;
  link_state?: "linked" | "unlinked" | null;
  remote_state?: "active" | "cancelled" | "deleted" | null;
  connection_name?: string | null;
  /** Name der Datenbank (MiData, jubla.db, cevi.db bzw. Verbindungsname) für sichtbare Texte */
  source_name?: string | null;
  counts?: Record<string, number>;
  unlinked_people?: number;
};

export type EventRoleField = "organizer_ids" | "leadership_ids" | "participant_ids" | "spezial1_ids" | "spezial2_ids" | "spezial3_ids";

/**
 * Body von PATCH /api/events/{id}. `role_ids_base` nennt je Rollenfeld den Stand, von dem die
 * Änderung ausging: der Server übernimmt dann nur hinzugefügte/entfernte Personen, statt die ganze
 * Liste zu ersetzen (sonst überschreiben sich zwei gleichzeitige Änderungen).
 */
export type EventPatch = Partial<EventSummary> & {
  role_ids_base?: Partial<Record<EventRoleField, string[]>>;
};

export type EventImportPreviewRow = {
  row_number: number;
  event_date: string | null;
  event_end_date: string | null;
  tag: string | null;
  title: string | null;
  description: string | null;
  participant_count: number | null;
  start_time?: string | null;
  end_time?: string | null;
  location?: string | null;
  is_cancelled?: boolean;
  /** Zugeordnete Personen je Personenfeld (Anzeigenamen, nur mit participants.read). */
  people?: Record<string, string[]>;
  /** Weitere ausgefüllte Felder (Programm, Spezialfelder). */
  extra_fields?: string[];
  /** Hinweise ohne Abbruch (events.csvWarnings.<code>), z. B. Person nicht eindeutig. */
  warnings?: { code: string; params: Record<string, string | number> }[];
  error: string | null;
  /** Übersetzbarer Fehler-Code (events.csvErrors.<code>) mit Parametern. */
  error_code?: string | null;
  error_params?: Record<string, string | number> | null;
  /** 1.19 I1: ready | error | duplicate (Standard-Auswahl: nur ready). */
  status?: "ready" | "error" | "duplicate";
  /** Gibt es schon: bestehender Termin oder frühere Zeile derselben Datei. */
  duplicate?: { kind: "existing"; event_id: string; title: string; event_date: string } | { kind: "file"; row_number: number } | null;
  /** Schreibweise eines bestehenden Orts (Vorschlag). */
  location_suggestion?: string | null;
  /** Tag gibt es noch nicht: braucht eine Entscheidung beim Übernehmen. */
  tag_new?: boolean;
  /** Schlüssel der Entscheidung (new_tags[].key). */
  tag_key?: string | null;
  /** Freie Liste (1.19 I2): Zeile der Quelle, Originaltext, Wiederholung, Gründe für «unsicher». */
  source_row?: number | null;
  raw?: string | null;
  series_id?: string | null;
  notes?: { code: string; params: Record<string, string | number> }[];
  /** KI-Deutung Form B (1.19 I5): Zeile der Quelle, aus der die KI den Termin gelesen hat (Text in `raw`). */
  evidence_line?: number | null;
};

export type EventImportPreview = {
  detected_columns: string[];
  resolved_map: Record<string, string>;
  rows: EventImportPreviewRow[];
  valid_count: number;
  error_count: number;
  duplicate_count?: number;
  /** Unbekannte Tags (key = Vergleichsform, Schlüssel der Entscheidung). */
  new_tags?: { key: string; value: string; count: number }[];
  /** Bestehende Tags für «Zuordnen zu …». */
  known_tags?: string[];
};

/** Vorschlag aus einer freien Liste (POST /api/events/import-free/analyze-text|analyze-file, 1.19 I2). */
export type EventFreeImportSeries = {
  id: string;
  label: string;
  source_row: number;
  weekday: number | null;
  interval_weeks: number;
  nth: number | null;
  start: string | null;
  end: string | null;
  count: number;
  problem: "missing_start" | "missing_end" | "end_before_start" | "too_many" | null;
  has_exception: boolean;
};

export type EventFreeImportAnalysis = {
  headers: string[];
  rows: string[][];
  column_map: Record<string, string>;
  preview: EventImportPreview;
  year: number | null;
  year_source: "heading" | "weekday" | "next" | "answer" | "question" | null;
  assumptions: { code: string; params: Record<string, string | number> }[];
  questions: { kind: "year" | "series"; options?: number[]; rows?: number | null; series_id?: string | null; problem?: string | null; max?: number | null }[];
  series: EventFreeImportSeries[];
  columns: { index: number; header: string; role: string; source?: "rules" | "ai" }[];
  ignored_rows: number;
  /** Bild/PDF (1.19 I3): was die lokale Texterkennung gelesen hat. */
  reading?: { words: number; mean_confidence: number; pages: number; cropped: boolean; is_table: boolean; few_words: boolean } | null;
  /** KI-Deutung (1.19 I5, nur im Assistenten): Angebot, Ergebnis oder Grund. */
  ai?: EventFreeImportAi | null;
};

/** Ergebnis einer KI-Deutung zum erneuten Deuten ohne neuen Aufruf (wird vom Server wie eine Eingabe geprüft). */
export type EventFreeImportAiReplay = { form: "columns" | "text"; header_row: number | null; roles: Record<string, string>; rows: string[][] };

export type EventFreeImportAi = {
  form: "columns" | "text" | null;
  offered: boolean;
  blocked: "personal_data" | "too_large" | "not_needed" | "quota" | "rate_limited" | null;
  used: boolean;
  error: "unavailable" | "busy" | "bad_response" | "no_result" | null;
  dropped: number;
  provider: string | null;
  tariff: number;
  replay: EventFreeImportAiReplay | null;
};

/** Antworten auf Rückfragen der Deutung (zustandslos, mit der nächsten Deutung gesendet). */
export type EventFreeImportAnswers = {
  year: number | null;
  series: Record<string, { start: string | null; end: string | null }>;
};

/** Entscheidung zu einem neuen Tag beim Übernehmen (E10). */
export type EventImportTagDecision = { action: "create" | "clear" } | { action: "map"; tag: string };

/** Auswahl und Entscheidungen beim Übernehmen (POST /api/events/import-csv, Feld options). */
export type EventImportOptions = {
  selected_rows: number[];
  allow_duplicate_rows: number[];
  tag_decisions: Record<string, EventImportTagDecision>;
  apply_location_suggestions: boolean;
};

/** Ergebnis eines Termin-Imports (1.19 I1). */
export type EventImportResult = {
  batch_id: string | null;
  created_count: number;
  skipped_count: number;
  skipped_duplicate_rows: number[];
  events: EventSummary[];
};

/** Import-Stapel (GET /api/events/import-batches). */
export type EventImportBatch = {
  id: string;
  created_at: string;
  created_by_name: string | null;
  source: "file" | "text" | "assistant" | "image";
  created_count: number;
  skipped_count: number;
  status: "active" | "undone" | "expired";
  undone_at: string | null;
  undone_count: number | null;
  kept_count: number | null;
  undo_until: string;
};

export type EventImportKeptEvent = { id: string; title: string; event_date: string; reason: "changed" | "linked" };

export type EventImportUndoPreview = {
  status: "active" | "undone" | "expired";
  created_at: string;
  delete_count: number;
  kept_count: number;
  kept: EventImportKeptEvent[];
  kept_hidden_count: number;
};

export type EventImportUndoResult = {
  deleted_count: number;
  deleted_ids: string[];
  kept_count: number;
  kept: EventImportKeptEvent[];
  kept_hidden_count: number;
};

/** Vorschau des Personen-Imports (POST /api/participants/import/preview, CSV oder XLSX). */
export type ParticipantImportPreviewRow = {
  row_number: number;
  /** new = wird angelegt, duplicate = Name/E-Mail gibt es schon, skipped = kein Name, error = ungültiger Wert */
  status: "new" | "duplicate" | "skipped" | "error";
  display_name: string;
  first_name: string | null;
  last_name: string | null;
  email: string | null;
  joined_at: string | null;
  /** participants.importModal.rowErrors.<code> */
  error_code: string | null;
};

export type ParticipantImportPreview = {
  format: "csv" | "xlsx";
  detected_columns: string[];
  /** Spaltenkopf -> erster Beispielwert aus der Datei (Zuordnungsschritt). */
  samples: Record<string, string>;
  resolved_map: Record<string, string>;
  rows: ParticipantImportPreviewRow[];
  new_count: number;
  duplicate_count: number;
  error_count: number;
  skipped_count: number;
};

// ── Mitgliederliste, Server-seitig (1.18, P8) ──────────────────────────────────────────────

export type TableColumnType = "text" | "date" | "age" | "roles" | "tariff" | "list" | "dues";

export type TableColumnInfo = {
  key: string;
  type: TableColumnType;
  /** Listenname bei `list:`-Spalten, sonst null */
  label: string | null;
};

export type TableRow = {
  participant_id: string;
  display_name: string;
  is_active: boolean;
  left_at: string | null;
  cells: Record<string, unknown>;
};

export type TableGroup = {
  /** null = Gruppe «ohne» */
  label: string | null;
  count: number;
  participant_ids: string[];
};

export type ParticipantTable = {
  at: string;
  columns: TableColumnInfo[];
  rows: TableRow[];
  total: number;
  truncated: boolean;
  group_by: string | null;
  groups: TableGroup[] | null;
};

export type TableFilterSpec = {
  column: string;
  op: "has" | "empty" | "contains" | "date";
  value?: string | null;
  date_from?: string | null;
  date_to?: string | null;
};

export type ParticipantUpdateFieldChange = { field: string; old: string | null; new: string | null };

export type ParticipantUpdatePreviewRow = {
  row_number: number;
  status: "new" | "updated" | "unchanged" | "unclear" | "error";
  display_name: string;
  email: string | null;
  changes: ParticipantUpdateFieldChange[];
  skipped_managed: string[];
  error_code: string | null;
};

export type ParticipantUpdatePreview = {
  format: "csv" | "xlsx";
  detected_columns: string[];
  resolved_map: Record<string, string>;
  rows: ParticipantUpdatePreviewRow[];
  new_count: number;
  updated_count: number;
  unchanged_count: number;
  unclear_count: number;
  error_count: number;
  managed_fields_skipped: string[];
};

export type ParticipantUpdateResult = {
  created: ParticipantSummary[];
  updated_count: number;
  unchanged_count: number;
  unclear: string[];
  errors: string[];
  managed_fields_skipped: string[];
};

export type StructuredListValueType = "text" | "participant" | "participants" | "event" | "number" | "date" | "choice" | "boolean";

/** Option einer Auswahl-Spalte; `id` vergibt der Server (nie der Text). */
export type ListChoiceOption = { id: string; label: string };

/** Einstellungen einer Spalte (1.17): Zahl `decimals`/`unit`, Auswahl `options`. */
export type ListColumnConfig = { decimals?: number | null; unit?: string; options?: ListChoiceOption[] };

export type StructuredListDefinition = {
  id: string;
  tenant_id: string;
  name: string;
  description: string | null;
  /** Spalten in Reihenfolge (Migration 0186); `id` ist der Spalten-Key in `values`. */
  columns: ListColumn[];
  /** Rolle «Bezeichnung»: Spalte, die einen Eintrag benennt (Abgabe-Label, Matrix-Titel, Gruppe). */
  label_column_id: string | null;
  /** Rolle «Verantwortliche»: Personen-Spalte mit den Verantwortlichen. */
  responsible_column_id: string | null;
  is_active: boolean;
  /** Einträge zählen in der Statistik als Gruppen (Termin-Tags), Migration 0176. */
  is_group_source?: boolean;
  /** Profil aus Listen (1.17, P3): Liste erscheint im Profil der zugewiesenen Personen. */
  show_in_profile?: boolean;
  /** Bezeichnung im Profil (z. B. «Kommission»), sonst der Listenname. */
  profile_label?: string | null;
  /** Personenspalten (Keys), die fürs Profil zählen; leer = Spalte «Verantwortliche». */
  profile_person_columns?: string[];
  /** Datumsspalte (Key) mit der Rolle «gültig seit». */
  since_column_id?: string | null;
  /** "function" = Funktions-Liste (nicht löschbar, immer im Profil). */
  system_key?: "function" | null;
  /** Kernspalten der Funktions-Liste (Keys): nicht löschbar, Typ fest. */
  protected_column_ids?: string[];
  /** Klassifizierung (1.18, P5): wirksame Stufe (1 intern, 2 vertraulich). */
  classification?: number;
  /** Person darf die Stufe senken (settings.manage); nur in GET /api/lists und nach dem Ändern. */
  can_lower?: boolean;
  /** Hinweis «Prüfen, ob vertraulich»: interne Liste mit heiklem Spaltentitel (Telefon, Adresse …). */
  review_hint?: boolean;
  content_version: number;
  created_at: string;
  updated_at: string;
};

/** Zeile «Funktionen und Zuweisungen» (1.17, P3): nur Bezeichnung des Eintrags und Zeitraum;
 * `list_id` nur für Personen, die Listen bearbeiten dürfen. */
export type ProfileAssignment = {
  list_id: string | null;
  /** Journal-Zeile (1.18, P10): nur für Personen mit `meetings.edit`, sonst null. */
  assignment_id: string | null;
  list_name: string;
  label: string;
  is_function: boolean;
  value: string;
  column_title: string | null;
  valid_from: string | null;
  valid_to: string | null;
  current: boolean;
  /** `sync` = abgeglichen, `manual` = von Hand nachgetragen (nur diese löschbar). */
  origin: "sync" | "manual";
  /** Eintrag aus der Mitgliederdatenbank (hitobito): in hocX gesperrt. */
  managed: boolean;
  can_edit: boolean;
};

/** Verlauf-Zeile eines Listen-Eintrags (Seitenbereich «Verlauf», 1.18, P10). */
export type EntryAssignmentRow = {
  assignment_id: string;
  person: string;
  person_id: string | null;
  valid_from: string | null;
  valid_to: string | null;
  current: boolean;
  origin: "sync" | "manual";
  note: string | null;
};

export type FunctionListOption = { id: string; name: string; entries: number };

/** Einstellungen › Personen: welche Liste die Funktions-Liste ist (settings.manage). */
/** Zahlen für die Rückfrage beim Wechsel der Funktions-Liste (1.18) */
export type FunctionListPreview = { list_id: string; name: string; entries: number; people: number; circles: number };
export type FunctionListSettings = { current: FunctionListOption | null; candidates: FunctionListOption[] };

/** Spalte einer Liste. `id` ist ein undurchsichtiger Spalten-Key - nie auf einen Wert prüfen. */
export type ListColumn = {
  id: string;
  title: string;
  value_type: StructuredListValueType;
  sort_index: number;
  /** Einstellungen des Typs (1.17); fehlt in älteren Snapshots */
  config?: ListColumnConfig;
  /** Pflichtfeld (1.17) */
  is_required?: boolean;
  /** Pflichtspalte: Anzahl Einträge ohne Wert (Bestand) */
  missing_count?: number;
  /** Zahlspalte: exakte Summe aller Einträge als Dezimaltext */
  total?: string | null;
};

/** Werte eines Eintrags je Spalten-Key ({text_value} | {participant_id} | {participant_ids} | {event_id}
 * | {number_value} | {date_value} | {option_id} | {bool_value}; lib/fields/field-values.ts). */
export type ListValues = Record<string, Record<string, unknown>>;

/** Eingefrorene Liste in einem Protokoll-Block (Format v2; ältere stuft das Backend hoch). */
export type ListSnapshot = {
  snapshot_version?: number;
  synced_version: number;
  columns: ListColumn[];
  label_column_id: string | null;
  responsible_column_id: string | null;
  previous: ListSnapshot | null;
};

export type TrackedListValues = { values: ListValues };

export type WholeListSnapshot = ListSnapshot & {
  entries: {
    id: string;
    sort_index: number;
    values: ListValues;
    _tracked?: "added" | "changed" | "removed";
    _tracked_before?: TrackedListValues;
  }[];
};

export type RowListSnapshot =
  | { synced_version: number; entry_exists: false; _tracked?: undefined; _tracked_before?: undefined }
  | (ListSnapshot & {
      entry_exists: true;
      values: ListValues;
      _tracked?: "changed" | "removed";
      _tracked_before?: TrackedListValues;
    });

export type StructuredListEntry = {
  id: string;
  list_definition_id: string;
  sort_index: number;
  values: ListValues;
  /** Keys der Pflichtspalten ohne Wert (Bestand, 1.17) */
  missing_required?: string[];
  created_at: string;
  updated_at: string;
};

/** Zyklus eines Protokolls für die Gruppierung der Liste (nur GET /api/protocols). */
export type ProtocolListCycle = {
  key: string;
  /** null = Vorlage ohne Zyklus, gruppiert nach Kalenderjahr. */
  name: string | null;
  cycle_year: number;
  start_date: string;
  end_date: string;
  is_current: boolean;
};

// POST /api/protocols/{id}/sync-template (mit ?dry_run=true nur Vorschau).
export type ProtocolTemplateSyncResult = {
  applied: boolean;
  added_elements: string[];
  updated_elements: string[];
  removed_elements: string[];
  kept_elements: string[];
  added_blocks: number;
  removed_blocks: number;
  kept_blocks: number;
};

export type ProtocolSummary = {
  id: string;
  tenant_id?: string;
  /** Lesekreis (1.15, K2): nur Mitglieder lesen, und erst abgeschlossen; null = bisherige Regel */
  reading_circle_id?: string | null;
  /** 1.16 (L2): Stand der eingefrorenen Listen-Mitglieder beim Abschluss (nur wenn das Backend es liefert) */
  reading_circle_frozen_at?: string | null;
  /** 1.16 (L2): Name des Lesekreises (auch eines eingefrorenen Stands; nur wer Kreise zur Auswahl sieht) */
  reading_circle_name?: string | null;
  /** Klassifizierung (1.15, K3): gewählte Stufe und Mindeststufe aus dem Inhalt; wirksam = Maximum */
  classification?: number;
  classification_min?: number;
  template_id?: string;
  template_version?: number;
  /** Aktuelle Version der Vorlage; höher als template_version = Vorlage seither geändert. */
  template_latest_version?: number | null;
  protocol_number: string;
  title: string | null;
  protocol_date?: string;
  event_id?: string | null;
  status: string;
  version_major?: number;
  version_minor?: number;
  version_final_minor?: number;
  session_notes?: string | null;
  track_changes_enabled?: boolean;
  created_by?: string | null;
  created_at?: string;
  updated_at?: string;
  latest_pdf_url?: string | null;
  cycle?: ProtocolListCycle | null;
  /** Revision des Inhalts (nur GET /api/protocols/{id}, Collaboration 1.7) */
  revision?: number | null;
};

export type NextSessionAttendanceEntry = {
  participant_id: string;
  participant_name: string;
  status: string;
};

/** Kommende Sitzung als reiner Termin (ohne «Entwürfe ansehen», 1.12.2) */
export type NextSessionSlot = {
  date: string;
  start_time: string | null;
  end_time: string | null;
  location: string | null;
};

export type NextSessionInfo = {
  protocol: ProtocolSummary | null;
  attendance_block_id: string | null;
  /** Ohne Protokoll-Daten: höchstens die eigene An-/Abmeldung */
  entries: NextSessionAttendanceEntry[];
  slot?: NextSessionSlot | null;
  /** Anwesenheit pro Termin (1.16): eigene Rückmeldung zum Termin der Sitzung */
  event_id?: string | null;
  invited?: boolean;
  my_rsvp?: "accepted" | "declined" | null;
  my_rsvp_late?: boolean;
  can_respond?: boolean;
};

export type ElementDefinitionBlock = {
  // Client-owned opaque id living inside ElementDefinition.configuration_json["blocks"][].id -
  // not a database row/FK, deliberately left as plain number (unaffected by the public_id migration).
  id: number;
  title: string;
  description: string | null;
  block_title: string | null;
  default_content: string | null;
  copy_from_last_protocol?: boolean;
  /** Blocktitel im Export als Untertitel setzen (bis 0113 in configuration_json). */
  title_as_subtitle?: boolean;
  // Lookup-table codes, deliberately kept as small numeric ids.
  element_type_id: number;
  render_type_id: number;
  is_editable: boolean;
  allows_multiple_values: boolean;
  export_visible: boolean;
  is_visible: boolean;
  sort_index: number;
  render_order: number | null;
  configuration_json: Record<string, unknown>;
};

export type ElementDefinition = {
  id: string;
  tenant_id: string;
  title: string;
  description: string | null;
  is_active: boolean;
  // Wiederverwendbarer Baustein (Bibliothek) oder Einzelstück einer Vorlage
  is_library?: boolean;
  // In wie vielen Traktanden von Sitzungsvorlagen verwendet
  usage_count?: number;
  // In wie vielen verschiedenen Sitzungsvorlagen (Bausteinliste «Verwendet»)
  template_count?: number;
  blocks: ElementDefinitionBlock[];
  created_at: string;
  updated_at: string;
};

export type TemplateElementBlock = {
  // Client-owned opaque ids (see ElementDefinitionBlock.id) - deliberately left as plain number.
  id: number;
  template_element_id: string;
  element_definition_block_id: number | null;
  title: string;
  description: string | null;
  block_title: string | null;
  default_content: string | null;
  copy_from_last_protocol: boolean;
  // Lookup-table codes, deliberately kept as small numeric ids.
  element_type_id: number;
  render_type_id: number;
  is_editable: boolean;
  allows_multiple_values: boolean;
  export_visible: boolean;
  is_visible: boolean;
  title_as_subtitle: boolean;
  /** Werte der Elementdefinition vor jedem Vorlagen-Override (für «weicht vom Default ab»). */
  behavior_defaults?: Partial<Record<TemplateElementBehaviorField, boolean>>;
  sort_index: number;
  render_order: number | null;
  configuration_json: Record<string, unknown>;
  created_at: string;
};

export type FineTariff = {
  account_id: string | null;
  amount_late: number;
  amount_absent: number;
};

// Bussentarif einer Protokollvorlage (0137): override=false -> tenant_tariff gilt.
export type TemplateFineTariff = FineTariff & {
  override: boolean;
  tenant_tariff: FineTariff;
};

export type TemplateElementBehaviorField = "is_editable" | "is_visible" | "export_visible" | "copy_from_last_protocol" | "title_as_subtitle";

export type TemplateElement = {
  id: string;
  template_id: string;
  element_definition_id: string;
  sort_index: number;
  title: string;
  description: string | null;
  configuration_json: Record<string, unknown>;
  created_at: string;
  blocks: TemplateElementBlock[];
  behavior: Record<TemplateElementBehaviorField, boolean>;
  // Inhalt stammt aus einem Bibliotheks-Baustein bzw. steckt in mehreren Traktanden
  definition_is_library?: boolean;
  definition_usage_count?: number;
};

export type ProtocolTodo = {
  id: string;
  protocol_element_block_id: string;
  sort_index: number;
  task: string;
  assigned_user_id: string | null;
  assigned_participant_id: string | null;
  assigned_participant_name: string | null;
  // Lookup-table code, deliberately kept as a small numeric id.
  todo_status_id: number;
  todo_status_code: string | null;
  due_date: string | null;
  due_event_id: string | null;
  due_event_title?: string | null;
  due_event_date?: string | null;
  due_marker?: string | null;
  resolved_due_date?: string | null;
  resolved_due_label?: string | null;
  completed_at: string | null;
  reference_link: string | null;
  tags: string[];
  created_by: string | null;
  created_at: string;
  updated_at: string;
  closed_in_protocol_id: string | null;
  tracked_change?: "added" | "changed" | null;
  tracked_change_before_json?: { task?: string; tags?: string[] } | null;
  pending_delete?: boolean;
  /** Alle Verantwortlichen (z. B. mehrere Personen eines Ämtlis). Leer = nur assigned_participant_id. */
  assigned_participant_ids?: string[];
  /** Herkunft aus einem Aufgabenpaket. */
  task_package_id?: string | null;
  task_package_name?: string | null;
  cycle_year?: number | null;
  overridden_fields?: string[];
  /** Abgabe, die die Pendenz führt (Abgabebox, auch «Als Abgabe einsammeln»). */
  submission_assignment_id?: string | null;
  /** Sammelpendenz (1.14): «individual» = Eltern-Pendenz (jede Person einzeln), sonst «shared». */
  completion_mode?: "shared" | "individual";
  /** Kind einer Sammelpendenz: die Eltern-Pendenz (nicht immer lesbar - nur die Zahlen sind es). */
  parent_id?: string | null;
  /** Personen bzw. erledigte Personen der Sammelpendenz (Eltern: ihre Kinder, Kind: mit Geschwistern). */
  collective_total?: number | null;
  collective_done?: number | null;
  /** Nur an der Eltern-Pendenz: die Personen mit Status. */
  collective_members?: TodoCollectiveMember[] | null;
  /** Nur an der Eltern-Pendenz (1.15): früheste Frist der offenen Personen (ISO-Datum). */
  collective_next_due?: string | null;
  /** Nur an der Eltern-Pendenz: offene Personen mit verpasster Frist. */
  collective_overdue?: number | null;
  /** Nur an der Eltern-Pendenz: die Personen haben Abgabefelder mit eigener Frist. */
  collective_with_submission?: boolean | null;
};

export type TodoCollectiveMember = {
  /** Pendenz der Person (Kind) */
  todo_id: string;
  participant_id: string | null;
  name: string | null;
  todo_status_code: string | null;
  completed_at: string | null;
  /** Frist der Person (bei einer Abgabe die ihres Abgabefelds, 1.15) */
  due?: string | null;
  /** Termin-/Listen-Abgabe (1.15): Termin bzw. Listeneintrag des Abgabefelds */
  occasion_title?: string | null;
  /** Einzelabgabe mit mehreren Elementen: Bezeichnung des Abgabefelds (sonst null) */
  element_label?: string | null;
  /** Termin-/Listen-Abgabe: Datum des Termins (ISO), bei Listeneinträgen null */
  occasion_date?: string | null;
  /** Zeitfenster des Abgabefelds noch nicht offen: «öffnet am» (ISO), sonst null */
  opens_on?: string | null;
  /** Laufende Busse der Person; null = Bussen-Schalter aus bzw. Modul nicht gebucht (keine Bussen-Spur) */
  fine_running?: boolean | null;
  /** Betrag der laufenden Busse in CHF; nur mit Kassen-/Berichtsrecht (finances.read, reports.personal), sonst null */
  fine_running_amount?: number | null;
  /** 1.16 T1: eigene Frist der Person statt der gemeinsamen */
  due_is_own?: boolean;
  /** 1.16 T1: zuletzt von Hand erinnert (ISO) und von wem (Name) */
  last_reminded_at?: string | null;
  last_reminded_by?: string | null;
};

/** POST /api/protocol-todos/{id}/remind (1.16 T1) */
export type TodoReminderResult = {
  reminded: number;
  too_soon: number;
  limited: number;
  retry_at: string | null;
  /** Sammelpendenz nach dem Erinnern (bei Personen einer Sammelpendenz), sonst null */
  todo: TodoListItem | null;
};

// Notizen und verknüpfte Dateien eines Todos - nur im Todo-Popup (GET/PUT
// /api/protocol-todos/{id}/details), bewusst nicht Teil von TodoListItem.
export type TodoDetailFile = {
  id: string;
  original_name: string;
  mime_type: string | null;
  file_size_bytes: number | null;
  content_url: string;
};

export type TodoDetails = {
  notes: string;
  files: TodoDetailFile[];
  /** Kind einer Sammelpendenz: Aufgabe, Notizen und Dateien «für alle» der Eltern-Pendenz. */
  collective_task?: string | null;
  collective_notes?: string | null;
  collective_files?: TodoDetailFile[];
};

/** GET /api/protocol-todos/{id}/submission: laufende Abgabe einer Pendenz (Abschnitt «Dateien»). */
export type TodoSubmissionFile = TodoDetailFile & { scan_status: string };

export type TodoSubmissionStatus = {
  assignment_id: string;
  title: string;
  created_at: string;
  element_status: "open" | "submitted" | "closed";
  submitted_at: string | null;
  /** Öffentliche Abgabebox-URL des Elements (ohne Login nutzbar) */
  element_url: string | null;
  files: TodoSubmissionFile[];
  can_stop: boolean;
  /** 1.14: «internal» = nur aus der Pendenz, «link» = auch über den Link */
  access_mode?: SubmissionAccessMode;
  window_start?: string | null;
  window_end?: string | null;
  /** Abgabefeld nimmt gerade Dateien an */
  upload_open?: boolean;
  /** Die angemeldete Person darf hier hochladen (verantwortlich oder Abgaben verwalten) */
  can_upload?: boolean;
  allowed_file_types?: string[];
  max_file_size_mb?: number | null;
  /** Noch erlaubte Dateien (null = unbegrenzt) */
  remaining_files?: number | null;
  /** Nur an einer Sammelpendenz: Abgabefelder nach Zustand */
  collective?: { total: number; open: number; submitted: number; closed: number } | null;
};

export type TodoListItem = ProtocolTodo & {
  protocol_id: string | null;
  protocol_number: string | null;
  protocol_date: string | null;
  protocol_title: string | null;
  protocol_status: string | null;
  block_title: string | null;
  submission_assignment_id: string | null;
  element_ref: string | null;
  /** Namen zu assigned_participant_ids (gleiche Reihenfolge), für Avatare und Board-Spalten. */
  assigned_participant_names?: string[];
  /** Titel der nächsten Sitzung bei Fälligkeit «nächste Sitzung». */
  due_session_title?: string | null;
  /** Titel der Abgabe, die die Pendenz automatisch schliesst. */
  submission_title?: string | null;
  /** 1.18: Termin dieser Pendenz (Gruppenkopf der Liste); nur über todoLinkedEvent lesen. */
  linked_event?: TodoLinkedEvent | null;
};

/** Termin einer Pendenz (backend services/todo_event_link.py). Titel/Datum nur, wenn sichtbar. */
export type TodoLinkedEvent = {
  id: string;
  visible: boolean;
  title: string | null;
  event_date: string | null;
  /** «due_event» (Frist = Termin, 1.18); ab 1.19 die Verknüpfung */
  via: string;
};

/** GET /api/protocol-todos/{id}/reminder (1.18): Stand für «Erinnern» im Pendenz-Popup. */
export type TodoReminderRecipient = {
  participant_id: string;
  name: string;
  is_self: boolean;
  /** «email»/«app» nach den Benachrichtigungs-Einstellungen der Person; leer = erhielte nichts */
  channels: string[];
  last_reminded_at: string | null;
  available: boolean;
  retry_at: string | null;
};

export type TodoReminderStatus = {
  released: boolean;
  recipients: TodoReminderRecipient[];
  last_reminded_at: string | null;
  last_reminded_by: string | null;
  last_reminded_by_self: boolean;
  last_reminded_names: string[];
};

export type TodoBlock = {
  block_id: string;
  block_title: string | null;
  protocol_id: string;
  protocol_number: string;
  protocol_title: string | null;
  protocol_date: string;
};

export type ProtocolImage = {
  id: string;
  protocol_element_block_id: string;
  stored_file_id: string;
  sort_index: number;
  title: string | null;
  caption: string | null;
  original_name: string;
  mime_type: string | null;
  file_size_bytes: number | null;
  content_url: string;
  duplicate_warning?: string | null;
};

export type LinkedTodo = {
  task: string;
  description: string | null;
  participant: string | null;
  due_date: string | null;
  due_marker: string | null;
  status_code: string | null;
  origin: string;
};

export type ProtocolElementBlock = {
  id: string;
  protocol_element_id: string;
  template_element_block_id: string | null;
  element_definition_id: string | null;
  // Lookup-table codes, deliberately kept as small numeric ids.
  element_type_id: number;
  render_type_id: number;
  element_type_code: string | null;
  render_type_code: string | null;
  title_snapshot: string;
  display_title_snapshot: string | null;
  description_snapshot: string | null;
  block_title_snapshot: string | null;
  copy_from_last_protocol?: boolean;
  is_editable_snapshot: boolean;
  allows_multiple_values_snapshot: boolean;
  sort_index: number;
  render_order: number | null;
  is_required_snapshot: boolean;
  is_visible_snapshot: boolean;
  export_visible_snapshot: boolean;
  public_reference_ids?: { lists?: Record<string, string>; finance_accounts?: Record<string, string>; events?: Record<string, string>; list_entries?: Record<string, string> };
  /** «Pro Pendenz»: Pendenz des Blocks für die Zeilen «aus der Pendenz» im Tabellenblock (nur lesend). */
  linked_todo?: LinkedTodo | null;
  /** Gespeicherter Personenwert (UUID oder interne Zahl) -> Name, auch für Personen ausserhalb von Vorlage und Verzeichnis. */
  participant_names?: Record<string, string>;
  configuration_snapshot_json: Record<string, unknown>;
  /** Optimistische Sperre der Blockkonfiguration (409 config_conflict bei veraltetem Stand). */
  config_version?: number;
  text_content: string | null;
  display_compiled_text: string | null;
  display_snapshot_json: Record<string, unknown> | null;
  tracked_dirty?: boolean;
  tracked_baseline_content?: string | null;
  /** Blöcke im Editor (1.16): Herkunft und ob ein Vorlagen-Block hier angepasst ist */
  origin?: "template" | "protocol";
  config_customized?: boolean;
};

export type ProtocolElement = {
  id: string;
  protocol_id: string;
  template_element_id: string | null;
  sort_index: number;
  section_name_snapshot: string;
  section_order_snapshot: number | null;
  is_required_snapshot: boolean;
  is_visible_snapshot: boolean;
  export_visible_snapshot: boolean;
  show_when_empty: boolean;
  blocks: ProtocolElementBlock[];
  /** Herkunft: aus der Vorlage, im Protokoll hinzugefügt, «Sitzungsnotizen» oder importiert (Altbestand des früheren Word-Imports) */
  origin?: "template" | "protocol" | "session" | "import";
  /** Titel laut Vorlage, wenn im Protokoll umbenannt (sonst null) */
  template_title?: string | null;
  /** Sichtbarkeit im Protokoll geändert */
  visibility_customized?: boolean;
};

/** Finanzdaten eines abgeschlossenen Protokolls für Leser ohne finances.read (1.12.2) */
export type ProtocolFinanceView = {
  accounts: FinanceAccount[];
  transactions: Record<string, FinanceTransaction[]>;
  balances_at_protocol_date: Record<string, number>;
};

/** Finanzbuch (FB, 1.18): mehrere unabhängige Bücher/Kassen je Organisation. */
export type FinanceBook = {
  id: string;
  name: string;
  method: "cashbook" | "double";
  chart: "jugendverein" | "verein" | null;
  currency: string;
  is_default: boolean;
  is_archived: boolean;
  created_at: string;
  /** Rückweg doppelt -> Kassenbuch (1.19): erster Tag im Kassenbuch. */
  cashbook_since?: string | null;
};

export type MethodBackCheck = {
  book_id: string;
  effective_from: string;
  effective_label: string;
  immediate: boolean;
  allowed: boolean;
  blockers: { code: "year_started" | "open_years" | "receivables" | "fees" | "payables" | "credits" | "balances" | "future_entries"; count: number; amount_rappen: number; details: string[] }[];
  closed_years: number;
  open_years_before: number;
};

// Rechnungen mit QR (F4, 1.18). Alle Beträge als Ganzzahl in Rappen (Grundsatz F0).
export type InvoiceStatus = "draft" | "issued" | "partially_paid" | "paid" | "cancelled" | "credited" | "written_off";
export type InvoiceReferenceType = "QRR" | "SCOR" | "NON";

export type InvoiceAddress = {
  name: string;
  street: string;
  building_number: string;
  postal_code: string;
  town: string;
  country: string;
};

export type InvoiceDeliveryChannel = "email" | "print" | "app";

export type InvoiceListItem = {
  id: string;
  number: string | null;
  status: InvoiceStatus;
  recipient_name: string;
  currency: string;
  total_rappen: number;
  open_rappen: number;
  issue_date: string | null;
  due_date: string | null;
  overdue: boolean;
  delivery_channel: InvoiceDeliveryChannel | null;
};

export type InvoiceSummary = {
  open_count: number;
  open_rappen: number;
  overdue_count: number;
  overdue_rappen: number;
  paid_count: number;
  paid_rappen: number;
  all_count: number;
  status_counts: Partial<Record<InvoiceStatus, number>>;
  /** MWST-Auswertung anbieten (1.19): Buch MWST-pflichtig oder mit ausgestellten MWST-Rechnungen. */
  vat_report_available?: boolean;
};

/** MWST je Satz im Zeitraum (1.19): Rechnungen nach Rechnungsdatum, Gutschriften/Storno nach ihrem Datum. */
export type VatReportRow = {
  rate_bp: number | null;
  invoiced_net_rappen: number;
  invoiced_vat_rappen: number;
  credited_net_rappen: number;
  credited_vat_rappen: number;
  net_rappen: number;
  vat_rappen: number;
};

export type VatReport = {
  book_id: string;
  currency: string;
  date_from: string;
  date_to: string;
  rows: VatReportRow[];
  net_rappen: number;
  vat_rappen: number;
  total_rappen: number;
  invoice_count: number;
  credit_count: number;
  /** «MWST abgerechnet bis» des Buchs (2230). */
  settled_until?: string | null;
  /** Vorsteuer aus Lieferantenrechnungen im Zeitraum; null ohne Feature Geschäftspartner (1.19 Design Nr. 126). */
  input_vat_rappen?: number | null;
};

/** Wählbare Empfängerperson im Rechnungs-Editor (nur Name + Ja/Nein-Merkmale, keine Kontaktdaten). */
export type InvoiceRecipientOption = {
  id: string;
  display_name: string;
  has_address: boolean;
  has_email: boolean;
};

export type InvoiceListResponse = {
  invoices: InvoiceListItem[];
  summary: InvoiceSummary;
};

// Zahlungsaufträge (pain.001-Export, Paket 9, 1.18)
export type PaymentReferenceType = "QRR" | "SCOR" | "NON";
export type PaymentOrderStatus = "draft" | "exported";

export type PaymentOrderLine = {
  id: string;
  position: number;
  creditor_name: string;
  creditor_street: string | null;
  creditor_building: string | null;
  creditor_postal_code: string;
  creditor_town: string;
  creditor_country: string;
  creditor_iban: string;
  amount_rappen: number;
  reference_type: PaymentReferenceType;
  reference: string | null;
  message: string | null;
  /** Zeile aus einer Lieferantenrechnung (1.19 GP6): gesperrt, nur löschbar */
  supplier_invoice_id?: string | null;
  supplier_invoice_number?: string | null;
  /** Privatperson ohne Kontaktdaten-Recht: Adresse/IBAN ausgeblendet */
  address_hidden?: boolean;
  /** beim Übernehmen abgezogenes Skonto (1.19 GP6b) */
  supplier_discount_rappen?: number | null;
};

export type PaymentOrderLineWrite = {
  creditor_name: string;
  creditor_street?: string;
  creditor_building?: string;
  creditor_postal_code: string;
  creditor_town: string;
  creditor_country?: string;
  creditor_iban: string;
  amount_rappen: number;
  reference_type: PaymentReferenceType;
  reference?: string | null;
  message?: string | null;
};

export type PaymentOrderRead = {
  id: string;
  book_id: string;
  title: string;
  debtor_name: string;
  debtor_iban: string;
  account_id: string | null;
  execution_date: string | null;
  currency: string;
  status: PaymentOrderStatus;
  exported_at: string | null;
  total_rappen: number;
  line_count: number;
  lines: PaymentOrderLine[];
};

export type PaymentOrderListItem = {
  id: string;
  title: string;
  status: PaymentOrderStatus;
  execution_date: string | null;
  exported_at: string | null;
  total_rappen: number;
  line_count: number;
};

export type PaymentOrderListResponse = {
  orders: PaymentOrderListItem[];
};

export type InvoiceLine = {
  id: string;
  position: number;
  description: string;
  quantity: number;
  unit_rappen: number;
  amount_rappen: number;
  income_account_id: string | null;
  event_id: string | null;
  /** MWST (1.19): gewählter Satz-Code und Satz in Basispunkten (8.1 % = 810); null = ohne MWST. */
  vat_code?: string | null;
  vat_rate_bp?: number | null;
  /** Leistungs-Zeile aus der Verrechnung (1.19 P8): Menge, Satz und Betrag gesperrt. */
  billing_key?: string | null;
  billing_source?: "time" | "charge" | null;
};

/** Leistungen einer Rechnung aus der Verrechnung (1.19 P8, GET /finance/invoices/{id}/billing). */
export type InvoiceBilling = {
  project_id: string | null;
  project_number: number | null;
  project_title: string | null;
  timesheet_mode: "full" | "no_persons" | null;
  lines: {
    billing_key: string;
    source: "time" | "charge";
    minutes: number;
    released: boolean;
    entries: { id: string; work_date: string; rounded_minutes: number; person_name: string | null; description: string | null }[];
    charge_ids: string[];
  }[];
};

/** MWST-Ausweis einer Rechnung (1.19): Total = Netto + Steuer, Aufstellung je Satz (vom Server gerechnet). */
export type InvoiceVat = {
  vat_number: string;
  rounding_rappen: number;
  net_rappen: number;
  vat_rappen: number;
  groups: { rate_bp: number | null; net_rappen: number; vat_rappen: number }[];
  /** Rundung des Zahlbetrags auf 5 Rappen (1.19, −2…+2): Total = Netto + Steuer + Rundung. */
  payable_rounding_rappen?: number;
};

export type InvoicePayment = {
  id: string;
  amount_rappen: number;
  paid_on: string;
  source: string;
  auto: boolean;
  note: string | null;
  created_at: string;
  /** Mahngebühren (1.19): davon an Gebühren (zuerst, OR 85); Geldbetrag = amount_rappen + fee_rappen. */
  fee_rappen?: number;
};

/** Mahngebühr (charge) bzw. Erlass (waiver, negativ, mit Grund) einer Rechnung (1.19). */
export type InvoiceFee = {
  id: string;
  kind: "charge" | "waiver";
  amount_rappen: number;
  fee_on: string;
  level: number | null;
  reason: string | null;
  created_at: string;
};

export type InvoiceDelivery = {
  id: string;
  channel: string;
  status: string;
  to_address: string;
  attempts: number;
  sent_at: string | null;
  error_code: string | null;
  created_at: string;
};

export type InvoiceRead = {
  id: string;
  book_id: string;
  number: string | null;
  status: InvoiceStatus;
  recipient: InvoiceAddress;
  recipient_address_visible: boolean;
  recipient_has_address: boolean;
  creditor: InvoiceAddress;
  account: string;
  account_type: string;
  currency: string;
  total_rappen: number;
  paid_rappen: number;
  open_rappen: number;
  issue_date: string | null;
  due_date: string | null;
  draft_issue_date: string | null;
  /** Leistungsdatum (1.19): bestimmt bei MWST den Satz; null = Rechnungsdatum. */
  service_date?: string | null;
  /** Rundung des Zahlbetrags auf 5 Rappen (1.19, alle Rechnungen): Total = Positionen/Netto+MWST + Rundung. */
  payable_rounding_rappen?: number;
  reference: string | null;
  reference_type: InvoiceReferenceType;
  message: string | null;
  event_id: string | null;
  reminder_level: number;
  vat?: InvoiceVat | null;
  /** Mahngebühren (1.19): belastet − erlassen, davon bezahlt; offene Gebühren sind in open_rappen enthalten. */
  fees_rappen?: number;
  fees_paid_rappen?: number;
  fees?: InvoiceFee[];
  /** «Als Verlust ausbuchen» möglich (1.19): offen und letzte Mahnstufe versendet. */
  write_off_allowed?: boolean;
  /** Offene Guthaben desselben Zahlers (1.19 Ü2, Vorschlag «Guthaben verrechnen»). */
  credit_suggestions?: { id: string; amount_rappen: number }[];
  lines: InvoiceLine[];
  payments: InvoicePayment[];
  deliveries: InvoiceDelivery[];
  /** Empfängerart (1.19 GP3): member | partner_person | partner_organization | third_party. */
  recipient_kind?: string;
  recipient_partner_id?: string | null;
  /** «Betrifft Mitglied» einer Zahler-Rechnung (1.19 Design Nr. 54) */
  subject_user_id?: string | null;
  subject_name?: string | null;
  /** Projekt der Rechnung (1.19 P3). */
  project_id?: string | null;
  project_title?: string | null;
  /** Beilage «Stundennachweis» (1.19 P8): null = keine, full = mit Personen, no_persons = ohne Namen. */
  timesheet_mode?: "full" | "no_persons" | null;
  reminder_block_reason?: string | null;
  reminder_block_until?: string | null;
  partner_reminder_block_reason?: string | null;
  partner_reminder_block_until?: string | null;
};

/** Eingabe einer Rechnungsposition (POST/PATCH). Betrag als Ganzzahl in Rappen. */
export type InvoiceLineInput = {
  description: string;
  quantity: number;
  unit_rappen: number;
  income_account_id: string;
  event_id?: string | null;
  vat_code?: string | null;
  /** Leistungs-Zeile aus der Verrechnung (1.19 P8): Menge und Satz setzt der Server aus den Leistungen. */
  billing_key?: string | null;
};

/** Dritt-Adresse (Empfänger ohne Konto) für POST/PATCH. */
export type InvoiceThirdParty = {
  name: string;
  street?: string;
  building_number?: string;
  postal_code: string;
  town: string;
  country?: string;
  email?: string | null;
  language?: "de" | "en" | "fr" | "it";
};

export type InvoiceSettings = {
  qr_iban: string | null;
  qr_iban_type: "qr_iban" | "iban" | "none";
  /** Wirksame IBAN beim Ausstellen: Buch-IBAN, sonst IBAN der Organisationsangaben. */
  effective_iban?: string | null;
  effective_iban_source?: "book" | "organization" | "none";
  effective_iban_type?: "qr_iban" | "iban" | "invalid" | "none";
  effective_iban_error?: string | null;
  invoice_prefix: string | null;
  payment_terms_days: number;
  reminder_after_days: number[];
  vat?: VatSettings | null;
};

export type VatRate = { code: string; label: string; rate_bp: number; valid_from: string };

/** MWST-Einstellungen je Buch (1.19): Ausweis auf Rechnungen, keine MWST-Abrechnung. */
export type VatSettings = {
  enabled: boolean;
  vat_number: string | null;
  vat_account_id: string | null;
  rounding_rappen: 1 | 5;
  rates: VatRate[];
  current_rates: VatRate[];
  suggestions: { code: string; rate_bp: number; valid_from: string }[];
  /** «MWST abgerechnet bis» (2230): bis zu diesem Tag keine neuen MWST-wirksamen Belege. */
  settled_until?: string | null;
};

export type MyInvoice = {
  id: string;
  number: string | null;
  status: InvoiceStatus;
  currency: string;
  /** Leer, wenn die Rechnung die Person nur betrifft (ein Zahler erhält sie, `concerns_only`). */
  total_rappen: number | null;
  open_rappen: number | null;
  issue_date: string | null;
  due_date: string | null;
  paid_on: string | null;
  /** Nur «betrifft mich» (1.19 GP4): Stand offen/bezahlt, ohne Nummer, Betrag und PDF. */
  concerns_only?: boolean;
  /** Bezeichnung (1.19): Titel des Beitragslaufs oder erste Position */
  label?: string | null;
};

/** Kontenplan-Knoten (Buchhaltung F1, GET /api/finance/ledger-accounts): Ertragskonto an einer
 * Rechnungsposition (kind "income"). Das Geldkonto einer Zahlung kommt aus /api/finance/accounts. */
export type LedgerAccountBalance = {
  currency: string;
  debit_rappen: number;
  credit_rappen: number;
  balance_rappen: number;
};

export type LedgerAccountNode = {
  id: string;
  parent_id: string | null;
  kind: AccountKind;
  number: string | null;
  name: string | null;
  template_key: string | null;
  description?: string | null;
  is_group: boolean;
  /** Systemkonto (Debitoren, Kreditoren, Eigenkapital, Eröffnung, Umbuchung …): nicht löschbar. */
  is_system?: boolean;
  is_archived: boolean;
  is_money_account: boolean;
  finance_account_name: string | null;
  sort_index?: number;
  /** Anzahl Buchungszeilen auf diesem Konto (Löschen nur bei 0). */
  usage_count?: number;
  balances?: LedgerAccountBalance[];
};

/** Konto, das beim Update auf 1.18 seine doppelte Nummer verloren hat (noch ohne neue Nummer). */
export type LedgerNumberHint = {
  account_id: string;
  lost_number: string;
};

export type LedgerAccountChart = {
  accounts: LedgerAccountNode[];
  fiscal_year_id?: string | null;
  start_date?: string | null;
  end_date?: string | null;
  number_hints?: LedgerNumberHint[];
};

// Journal (Buchhaltung F2/F-Journal, 1.18): freie Soll/Haben-Buchungen. Beträge in Rappen (F0).
export type JournalSource = "journal" | "opening" | "reversal" | "simple" | "invoice" | "payment" | "bank";

export type JournalLine = {
  account_id: string;
  account_number: string | null;
  account_name: string | null;
  is_group: boolean;
  debit_rappen: number;
  credit_rappen: number;
  currency: string;
  text: string | null;
  event_id: string | null;
  event_title: string | null;
  task_package_id?: string | null;
  task_package_name?: string | null;
  /** Projekt als Kostenstelle (1.19 P3); Titel nur, wenn die Person das Projekt sieht. */
  project_id?: string | null;
  project_title?: string | null;
};

export type JournalEntry = {
  id: string;
  entry_number: number | null;
  entry_date: string;
  description: string;
  source: JournalSource;
  currency: string;
  total_rappen: number;
  reversal_of_id: string | null;
  reversal_of_number: number | null;
  reversed_by_id: string | null;
  reversal_reason: string | null;
  is_reversal: boolean;
  is_reversed: boolean;
  fiscal_year_closed: boolean;
  affects_cashbook: boolean;
  created_at: string;
  created_by_name: string | null;
  receipt_count: number;
  lines: JournalLine[];
  /** Innentransfer (1.19, Design Nr. 90): Buch der Gegenseite derselben Umbuchung, sonst null */
  transfer_counterpart_book_id?: string | null;
  transfer_counterpart_book_name?: string | null;
};

export type JournalList = {
  items: JournalEntry[];
  has_more: boolean;
};

export type JournalTemplateLine = {
  account_id: string;
  account_number: string | null;
  account_name: string | null;
  side: "debit" | "credit";
  amount_rappen: number | null;
  text: string | null;
};

export type JournalTemplate = {
  id: string;
  name: string;
  sort_index: number;
  lines: JournalTemplateLine[];
};

// Abschreibungen (Anlagegüter, Paket 4, 1.18): nur in doppischen Büchern. Beträge in Rappen (F0).
export type FinanceAssetFirstYearMode = "full" | "prorata";

export type FinanceAssetAccountRef = {
  id: string;
  number: string | null;
  name: string | null;
};

export type FinanceAsset = {
  id: string;
  name: string;
  description: string | null;
  acquisition_value_rappen: number;
  acquisition_date: string;
  useful_life_years: number;
  method: string;
  first_year_mode: FinanceAssetFirstYearMode;
  currency: string;
  asset_account: FinanceAssetAccountRef;
  depreciation_account: FinanceAssetAccountRef;
  is_archived: boolean;
  booked_total_rappen: number;
  residual_rappen: number;
  fully_depreciated: boolean;
  next_bookable_year: number | null;
  created_at: string;
  lock_version: number;
};

export type FinanceAssetPeriod = {
  year: number;
  depreciation_rappen: number;
  opening_rappen: number;
  closing_rappen: number;
  booked: boolean;
  booked_rappen: number;
  booked_entry_id: string | null;
  booked_entry_number: number | null;
  year_closed: boolean;
  can_book: boolean;
};

export type FinanceAssetPlan = {
  asset: FinanceAsset;
  periods: FinanceAssetPeriod[];
};

// Buchhaltung einschalten (F1, 1.18): Schalter + Vorschau für den zweistufigen Dialog.
export type AccountingMoneyAccount = {
  account_id: string;
  finance_account_name: string;
  number: string | null;
  suggested_number: string | null;
};

export type AccountingChartKey = "jugendverein" | "verein";

// Methode umstellen Kassenbuch -> doppelt (1.19 C3): Vorschau der Eröffnungsbuchungen (Beträge in Rappen)
export type BookMethodPreview = {
  book_id: string;
  chart: "jugendverein" | "verein";
  accounts_added: number;
  receivables: number;
  receivables_rappen: number;
  payables: number;
  payables_rappen: number;
  skipped: string[];
  entries: {
    entry_date: string;
    description: string;
    kind: "receivable" | "payable";
    document_number: string | null;
    lines: { account_number: string | null; account_name: string; debit_rappen: number; credit_rappen: number; currency: string }[];
  }[];
};

export type AccountingSettings = {
  enabled: boolean;
  chart: AccountingChartKey | null;
  enabled_at: string | null;
  /** Buchungsstand des Abo-Features accounting ('full', 'read_only' oder null = nicht im Abo). */
  feature: "full" | "read_only" | null;
  charts: AccountingChartKey[];
  money_accounts: AccountingMoneyAccount[];
  preview_chart: AccountingChartKey;
};

// Buchhaltungs-Berichte (F3, 1.18): Bilanz, Erfolgsrechnung, Gruppe, Konsolidierung, Liquidität.
export type AccountKind = "asset" | "liability" | "equity" | "income" | "expense" | "clearing";

export type ReportRow = {
  account_id: string | null;
  number: string | null;
  name: string;
  kind: AccountKind;
  is_group: boolean;
  is_virtual: boolean;
  is_archived: boolean;
  amount_rappen: number;
  prior_rappen: number | null;
};

export type ReportSection = {
  rows: ReportRow[];
  total_rappen: number;
  prior_total_rappen: number | null;
};

export type BalanceSheet = {
  book_id: string | null;
  book_name: string | null;
  currency: string;
  as_of: string;
  fiscal_year_label: string | null;
  is_closed: boolean;
  assets: ReportSection;
  liabilities: ReportSection;
  assets_total_rappen: number;
  liabilities_total_rappen: number;
  result_current_rappen: number;
  carryforward_rappen: number;
  clearing_rappen: number;
  difference_rappen: number;
  balanced: boolean;
};

export type IncomeStatement = {
  book_id: string | null;
  book_name: string | null;
  currency: string;
  fiscal_year_label: string | null;
  prior_label: string | null;
  is_closed: boolean;
  income: ReportSection;
  expense: ReportSection;
  result_rappen: number;
  prior_result_rappen: number | null;
};

export type GroupReport = {
  book_id: string | null;
  book_name: string | null;
  currency: string;
  fiscal_year_label: string | null;
  event_id: string | null;
  group: ReportRow;
  rows: ReportRow[];
  total_rappen: number;
};

// Jahresbudget (Budget-Kern, 1.18): Budget und Ist je Ertrags-/Aufwandkonto bzw. -Gruppe.
export type BudgetLine = {
  line_id: string;
  account_id: string;
  number: string | null;
  name: string | null;
  kind: "income" | "expense";
  is_group: boolean;
  parent_id: string | null;
  budget_rappen: number;
  actual_rappen: number;
  remaining_rappen: number;
  over_budget: boolean;
  /** Ausnutzung in Promille (Ist/Budget · 1000); null ohne Budget > 0. */
  usage_permille: number | null;
  /** true, wenn ein übergeordnetes Konto ebenfalls budgetiert ist (zählt nicht in die Summen). */
  subsumed: boolean;
  /** true, wenn die Budgetzeile aus einem Finanzbeschluss stammt (1.18, Paket 2): im manuellen
   * Budget schreibgeschützt (Änderung nur über den Beschluss). */
  from_decision?: boolean;
  /** Anzahl Beschlüsse, die in diese Zeile summiert sind (1.18, Paket 2b): > 1 = mit Nachträgen. */
  decision_count?: number;
  /** Ein Beschluss hat hier ein ehemals manuelles Budget übernommen (Hinweis «ersetzt»). */
  replaced_manual_budget?: boolean;
  note: string | null;
  lock_version: number;
};

export type Budget = {
  book_id: string | null;
  currency: string;
  fiscal_year_label: string | null;
  fiscal_year_closed: boolean;
  has_budget: boolean;
  lines: BudgetLine[];
  income_budget_rappen: number;
  income_actual_rappen: number;
  expense_budget_rappen: number;
  expense_actual_rappen: number;
  over_count: number;
};

// Projekt-/Lagerbudget je Termin (Anlass) (Paket 3, 1.18): Budget und Ist je Konto/Gruppe eines
// Termins; das Ist kommt aus den Hauptbuch-Zeilen dieses Anlasses (buch-/jahr-scoped).
export type ProjectBudgetLine = {
  line_id: string;
  account_id: string;
  number: string | null;
  name: string | null;
  kind: "income" | "expense";
  is_group: boolean;
  parent_id: string | null;
  budget_rappen: number;
  actual_rappen: number;
  remaining_rappen: number;
  over_budget: boolean;
  /** Ausnutzung in Promille (Ist/Budget · 1000); null ohne Budget > 0. */
  usage_permille: number | null;
  /** true, wenn ein übergeordnetes Konto ebenfalls budgetiert ist (zählt nicht in die Summen). */
  subsumed: boolean;
  note: string | null;
  lock_version: number;
};

export type ProjectBudgetDetail = {
  event_id: string;
  event_title: string;
  event_date: string;
  event_end_date: string | null;
  is_cancelled: boolean;
  book_id: string | null;
  currency: string;
  fiscal_year_label: string | null;
  fiscal_year_closed: boolean;
  has_budget: boolean;
  note: string | null;
  lines: ProjectBudgetLine[];
  income_budget_rappen: number;
  income_actual_rappen: number;
  expense_budget_rappen: number;
  expense_actual_rappen: number;
  /** Rest zum Aufwandbudget (Budget − Ist); negativ = über dem Budget. */
  expense_remaining_rappen: number;
  over_count: number;
};

export type ProjectBudgetSummary = {
  event_id: string;
  event_title: string;
  event_date: string;
  event_end_date: string | null;
  is_cancelled: boolean;
  income_budget_rappen: number;
  income_actual_rappen: number;
  expense_budget_rappen: number;
  expense_actual_rappen: number;
  /** Rest zum Aufwandbudget (Budget − Ist); negativ = über dem Budget. */
  expense_remaining_rappen: number;
  over_count: number;
};

export type ProjectBudgetOverview = {
  book_id: string | null;
  currency: string;
  fiscal_year_label: string | null;
  fiscal_year_closed: boolean;
  items: ProjectBudgetSummary[];
  income_budget_rappen: number;
  income_actual_rappen: number;
  expense_budget_rappen: number;
  expense_actual_rappen: number;
  over_count: number;
};

// Aufgabenpaket-Budget je Aufgabenpaket (Kostenstelle) (Paket 3b, 1.18): Budget und Ist je
// Konto/Gruppe eines Aufgabenpakets; das Ist kommt aus den Hauptbuch-Zeilen dieses Aufgabenpakets
// (buch-/jahr-scoped). Zum Termin orthogonale Achse; Aufgabenpakete haben kein Datum.
export type TaskPackageBudgetLine = {
  line_id: string;
  account_id: string;
  number: string | null;
  name: string | null;
  kind: "income" | "expense";
  is_group: boolean;
  parent_id: string | null;
  budget_rappen: number;
  actual_rappen: number;
  remaining_rappen: number;
  over_budget: boolean;
  /** Ausnutzung in Promille (Ist/Budget · 1000); null ohne Budget > 0. */
  usage_permille: number | null;
  /** true, wenn ein übergeordnetes Konto ebenfalls budgetiert ist (zählt nicht in die Summen). */
  subsumed: boolean;
  note: string | null;
  lock_version: number;
};

export type TaskPackageBudgetDetail = {
  task_package_id: string;
  task_package_name: string;
  is_active: boolean;
  book_id: string | null;
  currency: string;
  fiscal_year_label: string | null;
  fiscal_year_closed: boolean;
  has_budget: boolean;
  note: string | null;
  lines: TaskPackageBudgetLine[];
  income_budget_rappen: number;
  income_actual_rappen: number;
  expense_budget_rappen: number;
  expense_actual_rappen: number;
  /** Rest zum Aufwandbudget (Budget − Ist); negativ = über dem Budget. */
  expense_remaining_rappen: number;
  over_count: number;
};

export type TaskPackageBudgetSummary = {
  task_package_id: string;
  task_package_name: string;
  is_active: boolean;
  income_budget_rappen: number;
  income_actual_rappen: number;
  expense_budget_rappen: number;
  expense_actual_rappen: number;
  /** Rest zum Aufwandbudget (Budget − Ist); negativ = über dem Budget. */
  expense_remaining_rappen: number;
  over_count: number;
};

export type TaskPackageBudgetOverview = {
  book_id: string | null;
  currency: string;
  fiscal_year_label: string | null;
  fiscal_year_closed: boolean;
  items: TaskPackageBudgetSummary[];
  income_budget_rappen: number;
  income_actual_rappen: number;
  expense_budget_rappen: number;
  expense_actual_rappen: number;
  over_count: number;
};

export type BookBalanceSummary = {
  book_id: string;
  book_name: string;
  assets_rappen: number;
  liabilities_rappen: number;
  difference_rappen: number;
};

export type CashbookSummary = {
  book_id: string;
  book_name: string;
  income_rappen: number;
  expense_rappen: number;
  net_rappen: number;
};

export type ConsolidatedBalanceSheet = {
  currency: string;
  as_of: string;
  books: BookBalanceSummary[];
  cashbooks: CashbookSummary[];
  assets_total_rappen: number;
  liabilities_total_rappen: number;
  difference_rappen: number;
  balanced: boolean;
  /** Eliminiertes Brutto-Volumen der Innentransfers im Kreis (1.18, Paket 5), bis zum Stichtag. */
  internal_transfer_rappen?: number;
};

/** Konsolidierte Erfolgsrechnung über die doppische Bücher einer Währung im Zeitraum (1.18, Paket 5
 * in der UI; Endpunkt aus F3). Kassenbücher als E/A-Summe daneben. Keine testierte Rechnung. */
export type ConsolidatedIncomeStatement = {
  currency: string;
  start: string;
  end: string;
  books: CashbookSummary[];
  cashbooks: CashbookSummary[];
  income_total_rappen: number;
  expense_total_rappen: number;
  result_total_rappen: number;
  /** Eliminiertes Brutto-Volumen der Innentransfers im Zeitraum (1.18, Paket 5). */
  internal_transfer_rappen?: number;
};

/** Buchübergreifende Umbuchung / Innentransfer (1.18, Paket 5): Antwort beim Anlegen. */
export type Transfer = {
  transfer_group: string;
  out_transaction_id: string;
  in_transaction_id: string;
  amount_rappen: number;
  transaction_date: string;
};

// Kassenübergabe-Assistent (Paket 6, 1.18): eingefrorener Stand je Geldkonto zum Stichtag, von beiden
// Seiten bestätigt. Beträge in Rappen (Ganzzahl). Funktioniert für Kassenbuch und doppisches Buch.
export type HandoverLine = {
  line_id: string;
  account_id: string;
  account_name: string;
  currency: string;
  balance_rappen: number;
  live_balance_rappen: number;
  drift_rappen: number;
};

export type HandoverTotal = {
  currency: string;
  total_rappen: number;
};

export type HandoverConfirmation = {
  confirmed: boolean;
  confirmed_at: string | null;
  confirmed_by_name: string | null;
};

export type CashHandover = {
  id: string;
  book_id: string;
  as_of_date: string;
  status: "open" | "confirmed" | "cancelled";
  outgoing_name: string | null;
  incoming_name: string | null;
  note: string | null;
  outgoing: HandoverConfirmation;
  incoming: HandoverConfirmation;
  both_confirmed: boolean;
  confirmed_at: string | null;
  lines: HandoverLine[];
  totals: HandoverTotal[];
  has_drift: boolean;
  created_at: string;
};

export type CashHandoverSummary = {
  id: string;
  book_id: string;
  as_of_date: string;
  status: "open" | "confirmed" | "cancelled";
  outgoing_name: string | null;
  incoming_name: string | null;
  both_confirmed: boolean;
  confirmed_at: string | null;
  account_count: number;
  created_at: string;
};

export type BookLiquidity = {
  book_id: string;
  book_name: string;
  method: "cashbook" | "double";
  balance_rappen: number;
};

export type LiquidityTotal = {
  currency: string;
  as_of: string;
  books: BookLiquidity[];
  total_rappen: number;
};

/** Kennzahlen oben auf der Berichtsseite (Berichte-PDF, 1.18): Kacheln + «Jahr abgeschlossen». */
export type ReportKpis = {
  currency: string;
  as_of: string;
  fiscal_year_label: string | null;
  fiscal_year_is_closed: boolean;
  assets_total_rappen: number;
  result_rappen: number;
  prior_result_rappen: number | null;
  prior_label: string | null;
  liquidity_total_rappen: number;
};

export type FinanceAccount = {
  /** Fremdwährungskonto (1.13): andere Währung als die Organisation, nicht für Bussen wählbar. */
  is_foreign_currency?: boolean;
  id: string;
  name: string;
  currency_label: string;
  description: string | null;
  balance: number;
  provisional_balance: number;
  transaction_count: number;
  created_at: string;
};

export type AttendanceFine = {
  id: string;
  protocol_id: string;
  participant_id: string | null;
  participant_name_snapshot: string;
  fine_type: "late" | "absent";
  amount: number;
  account_id: string;
  status: "pending" | "collected" | "deleted" | "refunded";
  collected_at: string | null;
  collected_transaction_id: string | null;
  closed_in_protocol_id: string | null;
  collected_by_user_id: string | null;
  collected_by_display_name: string | null;
  can_reopen: boolean;
  /** Löschen mit Begründung (Busse aus abgeschlossenem Protokoll). */
  delete_comment?: string | null;
  deleted_at?: string | null;
  deleted_by_display_name?: string | null;
  delete_requires_reason?: boolean;
  can_restore?: boolean;
  /** Zurückerstattet (1.13): Begründung, Zeitpunkt; can_refund = einkassiert, Rückerstattung möglich. */
  refunded_at?: string | null;
  refund_reason?: string | null;
  can_refund?: boolean;
  created_at: string;
};

export type AttendanceFineListItem = Omit<AttendanceFine, "protocol_id"> & {
  /** Eigene Bussen (ohne reports.personal): null, wenn das Protokoll nicht lesbar ist (B-10),
   * dann auch Nummer und Datum null. */
  protocol_id: string | null;
  protocol_number: string | null;
  protocol_date: string | null;
  currency_label: string | null;
  /** Herkunftsprotokoll ist ein Entwurf: im Editor sichtbar, im PDF nicht (1.15, E5-Nachtrag). */
  origin_draft?: boolean;
};

export type FinanceTransaction = {
  id: string;
  account_id: string;
  amount: number;
  description: string;
  transaction_date: string;
  protocol_id: string | null;
  created_at: string;
  running_balance: number | null;
  /** Gesperrt (nicht direkt änderbar): Busse, Pendenzen-Busse, abgeschlossenes Protokoll,
   * abgeschlossenes Geschäftsjahr (1.13, nur noch Storno), storniert bzw. selbst ein Storno. */
  locked_reason?: "fine_transaction" | "todo_fine_transaction" | "protocol_finalized" | "fiscal_year_closed" | "reversed" | "reversal" | "journal_entry" | "transfer_leg" | "supplier_invoice_payment" | "invoice_payment" | "credit_balance" | null;
  /** Person der Busse, Protokollnummer bzw. Geschäftsjahr. */
  locked_detail?: string | null;
  /** 1.13: Betrag in Rappen (ganzzahlig). */
  amount_rappen?: number;
  category_id?: string | null;
  reversal_of_id?: string | null;
  reversed_by_id?: string | null;
  reversal_reason?: string | null;
  fiscal_year_closed?: boolean;
  /** Versionsprüfung beim Ändern (1.15, E12): mit PATCH zurücksenden. */
  lock_version?: number;
  /** Termin der Buchung (1.16). Titel/Datum nur, wenn die Person den Termin sieht. */
  event_id?: string | null;
  event_title?: string | null;
  event_date?: string | null;
  /** Aufgabenpaket der Buchung (Kostenstelle, 1.18, Paket 3b). Name nur, wenn die Person das
   * Aufgabenpaket sieht (templates.manage). Orthogonal zum Termin. */
  task_package_id?: string | null;
  task_package_name?: string | null;
  /** Projekt als Kostenstelle (1.19 P3). Titel/Nummer nur, wenn die Person das Projekt sieht. */
  project_id?: string | null;
  project_title?: string | null;
  project_number?: number | null;
  /** Anzahl der für die Person sichtbaren Belege (1.16). */
  receipt_count?: number;
  /** Finanzbeschluss (1.18, Paket 2): Bezug der Ausgabe zum Beschluss (public_id). */
  decision_id?: string | null;
  /** Buchübergreifende Umbuchung (1.18, Paket 5): beide Beine teilen diese Gruppe. Gesetzt =
   * über die Umbuchung stornieren (beide Beine), nicht einzeln. */
  transfer_group?: string | null;
  transfer_counterpart_book_id?: string | null;
  transfer_counterpart_book_name?: string | null;
  transfer_counterpart_id?: string | null;
  /** Budget-Warnung (1.18): gesetzt, wenn die soeben gebuchte Ausgabe das (Beschluss-)Budget
   * ihres Aufwandkontos übersteigt. Nur ein Hinweis - die Buchung ist gültig. */
  budget_warning?: BudgetWarning | null;
};

/** Budget-Warnung beim Buchen (1.18, Paket 2). Beträge in Rappen; remaining_rappen negativ = über. */
export type BudgetWarning = {
  account_id: string;
  account_number: string | null;
  account_name: string | null;
  currency: string;
  budget_rappen: number;
  actual_rappen: number;
  remaining_rappen: number;
  from_decision: boolean;
};

/** Finanzbeschluss im Protokoll (1.18, Paket 2): schafft ein Budget und zeigt Ist gegen den
 * beschlossenen Betrag. Beträge in Rappen. */
/** Ein Beschluss in der Nachtrags-Liste eines Kontos (Verlauf, 1.18 Paket 2b). */
export type FinanceDecisionSupplement = {
  id: string;
  title: string;
  amount_rappen: number;
  status: "draft" | "decided";
  decided_at: string | null;
  /** Dieser Eintrag ist der gerade angezeigte Beschluss. */
  is_current: boolean;
};

export type FinanceDecisionRead = {
  id: string;
  element_id: string;
  status: "draft" | "decided";
  decided_at: string | null;
  editable: boolean;
  title: string;
  note: string | null;
  /** Eigener Betrag dieses Beschlusses. */
  amount_rappen: number;
  account_id: string;
  account_number: string | null;
  account_name: string | null;
  account_kind: "income" | "expense";
  account_is_group: boolean;
  book_id: string | null;
  currency: string;
  fiscal_year_label: string | null;
  fiscal_year_closed: boolean;
  /** Beschlossenes Gesamtbudget des Kontos = Summe aller Beschlüsse (Nachtragskredit). Ist/Rest/
   * Ausnutzung/Überschreitung beziehen sich auf diese Gesamtsumme. */
  budget_total_rappen: number;
  actual_rappen: number;
  remaining_rappen: number;
  over_budget: boolean;
  usage_permille: number | null;
  /** Dieser Beschluss hat beim Anlegen ein manuelles Budget übernommen (Hinweis «ersetzt»). */
  replaced_manual_budget: boolean;
  /** Alle Beschlüsse desselben Kontos (Nachträge) in Anlagereihenfolge, inkl. diesem. */
  supplements: FinanceDecisionSupplement[];
  lock_version: number;
};

/** Beleg einer Buchung (GET /api/finance/transactions/{id}/receipts, 1.16). */
export type FinanceReceipt = {
  id: string;
  transaction_id: string;
  file_name: string;
  mime_type: string | null;
  size_bytes: number | null;
  /** pending (Virenprüfung läuft), clean, infected, error - nur «clean» ist abrufbar */
  scan_status: string;
  is_image: boolean;
  /** Klassifizierung (K5): 1 intern, 2 vertraulich */
  classification: number;
  created_at: string;
  created_by_name: string | null;
  /** false an abgeschlossenen/stornierten Buchungen (nur ergänzen) */
  deletable: boolean;
};

export type FinanceReceiptUploadResult = {
  created: FinanceReceipt[];
  rejected: { name: string; code: string | null; params: Record<string, string | number> }[];
};

/** Vorschläge der lokalen Beleg-OCR (1.18, POST /api/finance/receipts/scan). Reine Vorbefüllung,
 * nichts gespeichert; available=false = lokale Engine fehlt. Jedes Feld kann null sein. */
export type ReceiptScanResult = {
  available: boolean;
  amount_rappen: number | null;
  date: string | null;
  vendor: string | null;
};

/** Termin in der Auswahl an der Buchung (GET /api/finance/event-options, 1.16). */
export type FinanceEventOption = {
  id: string;
  title: string;
  event_date: string;
  event_end_date: string | null;
  is_cancelled: boolean;
  /** Projekt des Termins als Vorschlag für die Kostenstelle (1.19 P3), nur sichtbare, nicht beendete Projekte. */
  project_id?: string | null;
};

/** Projekt-Auswahl an einer Buchung (Kostenstelle, 1.19 P3): nur sichtbare Projekte. */
export type FinanceProjectOption = {
  id: string;
  number: number;
  title: string;
  status: string;
};

/** Aufgabenpaket-Auswahl an einer Buchung (Kostenstelle, Paket 3b, 1.18); nur Name + Aktiv-Status. */
export type FinanceTaskPackageOption = {
  id: string;
  name: string;
  is_active: boolean;
};

/** Abrechnung je Termin (GET /api/finance/events/{id}/settlement, 1.16). */
export type EventSettlement = {
  event: FinanceEventOption;
  accounts: {
    account_id: string;
    account_name: string;
    currency_label: string;
    income: number;
    expenses: number;
    net: number;
    transactions: FinanceTransaction[];
  }[];
  /** Summen je Währung (keine Umrechnung) */
  totals: { currency_label: string; income: number; expenses: number; net: number }[];
  transaction_count: number;
};

/** Kategorie = Ertrags-/Aufwandkonto des Hauptbuchs (GET /api/finance/categories, 1.13). Ohne
 * `name` zeigt die Oberfläche die Übersetzung `finances.categories.templates.<template_key>`. */
export type LedgerCategory = {
  id: string;
  kind: "income" | "expense" | "clearing";
  number: string | null;
  name: string | null;
  template_key: string | null;
  is_system: boolean;
  is_archived: boolean;
  usage_count: number;
};

/** Geschäftsjahr am Hauptzyklus (GET /api/finance/fiscal-years, 1.13). */
export type FiscalYear = {
  id: string;
  label: string;
  start_date: string;
  end_date: string;
  status: "open" | "closed";
  closed_at: string | null;
  reopened_at: string | null;
  reopen_reason: string | null;
  is_current: boolean;
  can_close: boolean;
  /** Rückwirkend mit heutigem Stichtag angelegt («angenommen»); offen = Beginn/Ende korrigierbar. */
  assumed?: boolean;
  can_edit_range?: boolean;
  /** Vor dem letzten Tag abgeschlossen. */
  closed_early?: boolean;
};

export type LedgerBalanceRow = {
  account_id: string;
  kind: "asset" | "liability" | "equity" | "income" | "expense" | "clearing";
  number: string | null;
  name: string | null;
  template_key: string | null;
  finance_account_name: string | null;
  debit_rappen: number;
  credit_rappen: number;
  balance_rappen: number;
  opening_rappen: number;
  currency?: string;
};

/** Konten in einer anderen Währung als der Organisationswährung (eigene Summen, keine Umrechnung). */
export type LedgerCurrencySection = {
  currency: string;
  rows: LedgerBalanceRow[];
  total_debit_rappen: number;
  total_credit_rappen: number;
  income_rappen: number;
  expense_rappen: number;
  result_rappen: number;
};

/** Salden je Konto in Rappen (GET /api/finance/ledger/balances). */
export type LedgerBalances = {
  fiscal_year_id: string | null;
  start_date: string | null;
  end_date: string | null;
  /** Organisationswährung: rows und Summen gelten nur für sie. */
  currency?: string;
  rows: LedgerBalanceRow[];
  total_debit_rappen: number;
  total_credit_rappen: number;
  income_rappen: number;
  expense_rappen: number;
  result_rappen: number;
  foreign?: LedgerCurrencySection[];
  /** Abgeschlossenes Jahr: Namen/Nummern wie beim Abschluss. */
  names_frozen?: boolean;
};

/** Jahressicht eines Kontos (GET /api/finance/accounts/{id}/summary). */
export type FinancePeriodSummary = {
  year: number | null;
  income: number;
  expenses: number;
  net: number;
  opening_balance: number;
  closing_balance: number;
  transaction_count: number;
  years: number[];
  /** 1.13: Geschäftsjahre mit Buchungen dieses Kontos (neueste zuerst). */
  fiscal_years?: { id: string; label: string; start_date: string; end_date: string; status: "open" | "closed" }[];
};

/** Offene Bussen je Währung über alle Bussen (GET /api/fines/open-summary). */
export type OpenFinesSummary = {
  totals: { currency_label: string; amount: number; count: number }[];
  count: number;
  people: number;
  own_only: boolean;
};

export type StatisticsAttendanceMonth = { month: string; present: number; late?: number; absent: number; excused: number; total: number };
export type StatisticsFineByType = { fine_type: string; label: string; count: number; amount: number; currency?: string };
export type StatisticsFineByPerson = {
  name: string;
  count: number;
  amount: number;
  currency?: string;
  participant_key?: string;
  absent_count?: number;
  late_count?: number;
  absent_amount?: number;
  late_amount?: number;
};

/** Gleicher Zeitraum im Vorjahr (GET /statistics/overview?year=…&compare=1). */
export type StatisticsComparison = {
  period_start: string;
  period_end: string;
  protocols_total: number;
  attendance_over_time: StatisticsAttendanceMonth[];
  todos: { open: number; done: number; total: number };
  todo_avg_days_to_done?: number | null;
  fines_by_type: StatisticsFineByType[];
  /** Nur die eigene Person, wenn per_person_scope == "own". */
  own_fines: StatisticsFineByPerson[];
  finance_by_account: { account_id: string; account_name: string; currency?: string; income: number; expenses: number }[];
};

export type StatisticsOverview = {
  attendance_by_participant: { name: string; present: number; late?: number; absent: number; excused: number; total: number }[];
  attendance_over_time: StatisticsAttendanceMonth[];
  todos: { open: number; done: number; total: number };
  /** Pro Person und Währung eine Zeile (MAIN-BE-019); participant_key fasst eine Person zusammen. */
  fines_by_participant: StatisticsFineByPerson[];
  fines_by_type: StatisticsFineByType[];
  /** Gewählter Zeitraum (year=…), sonst null. */
  period_start?: string | null;
  period_end?: string | null;
  /** Jahre mit durchgeführten Protokollen plus das laufende Jahr. */
  available_years?: number[];
  /** Bussen nur mit gebuchtem Finanzmodul; false = alle Bussenfelder leer. */
  fines_visible?: boolean;
  fines_status?: { currency?: string; paid_count: number; paid_amount: number; open_count: number; open_amount: number }[];
  todo_insights?: {
    overdue: number;
    /** davon seit über 30 Tagen überfällig */
    overdue_long: number;
    avg_days_to_done: number | null;
    open_by_person: { name: string; participant_key: string; open: number; overdue: number }[];
  };
  comparison?: StatisticsComparison | null;
  finance_by_month: { month: string; account_id: string; account_name: string; currency?: string; income: number; expenses: number; net: number }[];
  participants_total: number;
  participants_active: number;
  protocols_total: number;
  cycles: { cycle_config_id: string; cycle_config_name: string; cycle_year: number; label: string }[];
  groups_stats: { group_name: string; cycle_config_id: string | null; cycle_year: number | null; session_count: number; session_count_with_participants: number; avg_participants: number }[];
  /** Ob eine Stammliste als Quelle der Gruppenstatistik markiert ist (Audit 07, U5). */
  groups_source_configured?: boolean;
  /** "own": Bussen/Anwesenheit je Person enthalten nur die eigene Zeile (Leser, PRIV-001). */
  per_person_scope?: "all" | "own";
};

// ── Finanz-Diagramme (FD, 1.18): GET /statistics/finance-charts ───────────
// Eine Datenquelle für Statistikseite, Protokoll-Block und PDF; Beträge in Rappen, nur Aggregate.

export type FinanceChartsBook = { id: string; name: string; method: string; is_default: boolean };
export type FinanceGroupPoint = { name: string; number?: string | null; current_rappen: number; prior_rappen: number };
export type FinanceMonthTrendPoint = { month: string; current_net_rappen: number; prior_net_rappen?: number | null };
export type FinanceProjection = {
  fiscal_year_label?: string | null;
  income_to_date_rappen: number;
  expense_to_date_rappen: number;
  result_to_date_rappen: number;
  income_projected_rappen: number;
  expense_projected_rappen: number;
  result_projected_rappen: number;
  elapsed_days: number;
  total_days: number;
};
export type FinanceOpenItemsPoint = { month: string; overdue_rappen: number; open_rappen: number };
export type FinanceAccountBalance = { account_name: string; book_name?: string | null; balance_rappen: number };
export type FinanceChartsGroup = { id: string; number?: string | null; name: string; kind: string; depth: number };

export type FinanceCharts = {
  currency: string;
  consolidated: boolean;
  book_id?: string | null;
  book_name?: string | null;
  books: FinanceChartsBook[];
  group_year: { current_label?: string | null; prior_label?: string | null; income: FinanceGroupPoint[]; expense: FinanceGroupPoint[] };
  month_trend: FinanceMonthTrendPoint[];
  projection?: FinanceProjection | null;
  open_items: FinanceOpenItemsPoint[];
  account_balances: FinanceAccountBalance[];
  // Filter (nur Einzelbuch): verfügbare Gruppen, aktive Gruppe/Zeitraum.
  groups: FinanceChartsGroup[];
  group_id?: string | null;
  period: string;
};

// ── Aufgabenpakete ───────────────────────────────────────────────────────

export type TaskPackageResponsible = {
  list_definition_id?: string | null;
  list_entry_id?: string | null;
  participant_id?: string | null;
};

export type TaskPackageRecurrenceType = "once" | "monthly" | "weekly" | "events";

export type TaskPackageRecurrence = {
  type: TaskPackageRecurrenceType;
  day_of_month?: number | null;
  /** 0 = Montag ... 6 = Sonntag */
  weekday?: number | null;
  /** events: Termine mit einem dieser Tags (einer genügt, jeder Termin zählt einmal) */
  event_tags?: string[] | null;
  /** Altformat (vor 1.10): ein einzelner Tag. Wird beim Lesen in event_tags umgewandelt. */
  event_tag?: string | null;
  /** events: Pendenz erst so viele Tage vor dem Termin anlegen (null = sofort) */
  create_days_before?: number | null;
};

export type TaskPackageDueRuleType = "none" | "fixed" | "offset";

export type TaskPackageDueRule = {
  type: TaskPackageDueRuleType;
  month?: number | null;
  day?: number | null;
  offset_days?: number | null;
};

export type TaskPackageItem = {
  id: string;
  sort_index: number;
  task: string;
  reference_link: string | null;
  tags: string[];
  responsible: TaskPackageResponsible[];
  recurrence: TaskPackageRecurrence;
  due_rule: TaskPackageDueRule;
};

export type TaskPackageCycle = {
  id: string;
  cycle_config_id: string;
  cycle_config_name: string;
  start_cycle_year: number;
  current_cycle_year: number;
  current_cycle_label: string;
};

export type TaskPackage = {
  id: string;
  name: string;
  description: string | null;
  is_active: boolean;
  cycles: TaskPackageCycle[];
  items: TaskPackageItem[];
  open_todo_count: number;
  todo_count: number;
  /** Früheste Fälligkeit (ab heute) unter den offenen Pendenzen des Pakets */
  next_due?: TaskPackageNextDue | null;
  created_at: string;
  updated_at: string;
};

export type TaskPackageNextDue = {
  due_date: string;
  task: string;
};

/** Termin-Tag mit Anzahl Termine (ohne abgesagte und Feiertage) und nächstem Datum ab heute */
export type TaskPackageEventTag = {
  tag: string;
  event_count: number;
  next_date: string | null;
};

export type TaskPackageRemovalCounts = { deleted: number; kept: number };

export type TaskPackageRemovalImpact = Record<TaskPackageTodoDeleteMode, TaskPackageRemovalCounts>;

export type TaskPackagePreviewEntry = {
  item_id: string;
  task: string;
  occurrence_key: string;
  occurrence_date: string;
  due_date: string | null;
  assignee_names: string[];
  exists: boolean;
  /** Nur bei «Pro Termin» mit Vorlauf: ab diesem Tag entsteht die Pendenz */
  create_date?: string | null;
  /** Noch nicht angelegt, weil create_date in der Zukunft liegt */
  scheduled?: boolean;
};

export type TaskPackagePreview = {
  cycle_config_id: string;
  cycle_year: number;
  cycle_label: string;
  entries: TaskPackagePreviewEntry[];
};

export type TaskPackageTodoDeleteMode = "all" | "future" | "none";


// --- Wartung (backend/app/schemas/maintenance.py) ---------------------------------------------

export type PublicMaintenanceStatus = {
  active: boolean;
  partial: boolean;
  /** update = nur das Deploy-Fenster sperrt (Update-Seite), maintenance = jede andere Sperre. */
  kind?: "update" | "maintenance" | null;
  from_version?: string | null;
  to_version?: string | null;
  block_scope: "all" | "writes" | "uploads" | null;
  reason_code: string | null;
  messages: Record<string, string>;
  affected_features: string[];
  started_at: string | null;
  estimate_state: "estimating" | "estimated" | "overdue" | null;
  estimated_end_at: string | null;
  remaining_low_seconds: number | null;
  remaining_high_seconds: number | null;
  upcoming: { starts_at: string | null; ends_at: string | null; kind: string; reason_code: string; messages: Record<string, string> }[];
  updated_at: string;
};

export type MaintenanceState = "scheduled" | "preparing" | "active" | "verifying" | "completed" | "failed" | "overdue" | "cancelled";

export type MaintenanceCondition = { key: string; satisfied: boolean; reason: string; params: Record<string, unknown> };

export type MaintenanceEvent = {
  id: number;
  created_at: string;
  kind: string;
  actor_email: string | null;
  from_state: string | null;
  to_state: string | null;
  details: Record<string, unknown>;
};

export type MaintenanceEstimate = {
  scope?: string;
  remaining_low_seconds: number;
  remaining_high_seconds: number;
  safety_margin_seconds: number;
  components?: Record<string, number>;
  rate_bytes_per_second?: number;
  rate_basis?: string;
  reserve_basis?: string;
  confidence?: string;
};

export type MaintenanceWindow = {
  id: string;
  kind: "full" | "partial";
  block_scope: "all" | "writes" | "uploads";
  state: MaintenanceState;
  reason_code: string;
  affected_features: string[];
  public_message: Record<string, string>;
  internal_note: string | null;
  source_job_type: string | null;
  source_job_id: string | null;
  scheduled_start_at: string | null;
  scheduled_end_at: string | null;
  started_at: string | null;
  ended_at: string | null;
  estimate: MaintenanceEstimate | null;
  estimated_end_at: string | null;
  original_estimated_end_at: string | null;
  safety_margin_seconds: number | null;
  estimate_updated_at: string | null;
  progress: Record<string, number | string>;
  release_conditions: { key: string; params?: Record<string, unknown> }[];
  warnings: unknown[];
  last_error: string | null;
  created_by_email: string | null;
  created_at: string;
  updated_at: string;
  conditions: MaintenanceCondition[];
  events: MaintenanceEvent[];
};

export type MaintenanceOverview = {
  blocking: boolean;
  full_active: boolean;
  current: MaintenanceWindow[];
  scheduled: MaintenanceWindow[];
  history: MaintenanceWindow[];
  history_total: number;
};

// --- Storage (backend/app/schemas/storage_admin.py) -------------------------------------------

// "filesystem" nur noch als deaktivierte Historie (Speicher bis 1.2, siehe Migration 0168_s3_only).
export type StorageProvider = "filesystem" | "garage_local" | "aws_s3" | "hetzner" | "s3_compatible";

export type StorageDataLocation = "ch" | "eu_eea" | "adequate" | "third_country";

export type StorageProfile = {
  id: string;
  name: string;
  provider: StorageProvider;
  endpoint_url: string | null;
  region: string | null;
  bucket: string | null;
  abgabebox_bucket: string | null;
  prefix: string;
  addressing_style: "auto" | "path" | "virtual";
  access_key_masked: string | null;
  has_secret_key: boolean;
  has_restricted_credentials: boolean;
  has_readonly_credentials: boolean;
  tls_verify: boolean;
  has_ca_bundle: boolean;
  is_enabled: boolean;
  is_builtin: boolean;
  is_active: boolean;
  in_use_by_migration: boolean;
  pinned_generations: number[];
  config_version: number;
  last_test_at: string | null;
  last_test_ok: boolean | null;
  last_test_error: string | null;
  data_location: StorageDataLocation | null;
  transfer_basis: string | null;
  location_confirmed_by: string | null;
  location_confirmed_at: string | null;
  server_side_encryption: boolean;
  created_at: string;
  updated_at: string;
};

export type StorageConnectionTest = {
  ok: boolean;
  main: Record<string, boolean | number> | null;
  abgabebox: Record<string, boolean | number> | null;
  error: string | null;
  restricted_credentials: boolean;
  readonly_credentials?: boolean;
};

export type StorageMigrationState =
  | "pending" | "preflight" | "awaiting_confirmation" | "inventory" | "copying" | "catching_up" | "verifying"
  | "ready_for_cutover" | "cutting_over" | "observing" | "completed" | "paused" | "retrying" | "failed" | "cancelled"
  | "rollback_required";

export type StorageMigrationEvent = {
  id: number;
  created_at: string;
  level: "info" | "warning" | "error";
  kind: string;
  actor_email: string | null;
  from_state: string | null;
  to_state: string | null;
  message: string | null;
  details: Record<string, unknown>;
};

export type StorageMigration = {
  id: string;
  kind: "initial" | "live"; // "initial" (Dateisystem → S3) nur noch in der Historie, neu entstehen nur Live-Migrationen
  state: StorageMigrationState;
  resume_state: string | null;
  source_profile_name: string;
  source_provider: StorageProvider;
  source_generation: number;
  target_profile_name: string;
  target_provider: StorageProvider;
  target_generation: number;
  requested_by_email: string | null;
  options: Record<string, unknown>;
  created_at: string;
  started_at: string | null;
  finished_at: string | null;
  phase_started_at: string | null;
  heartbeat_at: string | null;
  checkpoint_at: string | null;
  worker_active: boolean;
  total_objects: number;
  total_bytes: number;
  copied_objects: number;
  copied_bytes: number;
  verified_objects: number;
  failed_objects: number;
  status_counts: Record<string, { objects: number; bytes: number }>;
  current_bps: number | null;
  average_bps: number | null;
  eta_seconds: number | null;
  estimate: { full?: MaintenanceEstimate | null; cutover?: MaintenanceEstimate | null } | null;
  live_estimate: MaintenanceEstimate | null;
  last_error: string | null;
  attempt: number;
  pause_requested: boolean;
  cancel_requested: boolean;
  cutover_confirmed_at: string | null;
  cutover_committed_at: string | null;
  needs_cutover_confirmation: boolean;
  reference_check: { references: number; missing_count: number; unreferenced_count: number } | null;
  maintenance_window_id: string | null;
  final_integrity_ok: boolean;
  events: StorageMigrationEvent[];
};

export type StorageGeneration = {
  id: number;
  profile_id: string;
  profile_name: string;
  generation: number;
  status: "preparing" | "active" | "retained" | "abandoned" | "purge_requested" | "purging" | "purged";
  object_count: number | null;
  total_bytes: number | null;
  created_at: string;
  activated_at: string | null;
  deactivated_at: string | null;
  retain_until: string | null;
  purge_requested_by: string | null;
  purged_at: string | null;
  purge_error: string | null;
};

export type StorageOverview = {
  active_profile: StorageProfile;
  active_generation: number;
  write_fenced: boolean;
  fence_reason: string | null;
  credentials_key_configured: boolean;
  /** PARSER_NETWORK_INTERNAL des Backends: true = Parser-Worker ohne Internet, externe Migrationsziele gesperrt. */
  parser_network_internal: boolean;
  local_s3: { needed: boolean; reason: string; configured: boolean; requested_until: string | null };
  open_migration: StorageMigration | null;
  generations: StorageGeneration[];
  profiles: StorageProfile[];
};

// --- Backups (Plattform-Admin, /api/admin/backups, /api/admin/restores) ---------------------------

export type BackupJobState = "queued" | "preparing" | "running" | "verifying" | "completed" | "partial" | "failed" | "cancelled" | "interrupted";
export type BackupJobKind = "backup" | "verify" | "restore_test" | "retention";
export type BackupTrigger = "schedule" | "manual" | "pre_restore" | "pre_deploy" | "cli";
export type RestoreJobState = "queued" | "preparing" | "running" | "verifying" | "cutover" | "completed" | "failed" | "cancelled" | "interrupted" | "rolled_back";

export type BackupProblem = { code: string; severity: "warning" | "critical"; params: Record<string, string | number | null> };

export type BackupSetWarning = { code: string; count: number | null; items: Array<Record<string, string>> };

export type BackupSet = {
  id: string;
  /** Backup-Ziel, in dessen Repository der Punkt liegt (1.14) */
  target_id?: number;
  archive_name: string;
  state: "completed" | "partial" | "failed" | "invalid" | "pruned";
  trigger: BackupTrigger;
  protected: boolean;
  protected_reason: string | null;
  /** Ablauf des Schutzes; danach gelten die normalen Aufbewahrungsregeln. */
  protected_until?: string | null;
  snapshot_at: string;
  finished_at: string | null;
  app_version: string | null;
  alembic_revision: string | null;
  generation: number | null;
  profile_name: string | null;
  profile_provider: string | null;
  db_dump_bytes: number | null;
  object_count: number;
  object_bytes: number;
  new_object_count: number;
  new_object_bytes: number;
  deduplicated_bytes: number | null;
  duration_seconds: number | null;
  verify_state: "unverified" | "verified" | "failed";
  verified_at: string | null;
  restore_test_state: "untested" | "passed" | "failed";
  restore_tested_at: string | null;
  warnings: BackupSetWarning[];
  tenant_count: number;
  reconstructed: boolean;
  /** Backup-Auftrag, der den Punkt geschrieben hat (null bei rekonstruierten Punkten) */
  job_id?: string | null;
};

export type BackupTenant = { id: number; public_id: string | null; name: string; users: number; objects: number; bytes: number };

export type BackupJob = {
  id: string;
  target_id?: number;
  kind: BackupJobKind;
  trigger: BackupTrigger;
  state: BackupJobState;
  requested_by_email: string | null;
  created_at: string;
  started_at: string | null;
  finished_at: string | null;
  heartbeat_at: string | null;
  worker_active: boolean;
  attempt: number;
  cancel_requested: boolean;
  progress: Record<string, string | number | null>;
  error_code: string | null;
  error_message: string | null;
  warning_count: number;
  duration_seconds: number | null;
  backup_set: BackupSet | null;
  /** Kurzfassung des Ergebnisses (nur Zahlen/Flags) */
  summary?: Record<string, number | boolean | string>;
};

export type BackupEvent = {
  id: number;
  created_at: string;
  level: "info" | "warning" | "error";
  kind: string;
  actor_email: string | null;
  message: string | null;
  details: Record<string, unknown>;
};

export type BackupJobDetail = BackupJob & { result: Record<string, unknown> | null; events: BackupEvent[]; tenants: BackupTenant[] };

export type BackupJobPage = { items: BackupJob[]; total: number; offset: number; limit: number; counts?: Partial<Record<BackupJobState, number>> };

export type BackupRepositoryStatus = {
  ok: boolean | null;
  checked_at: string | null;
  last_ok_at: string | null;
  error_code: string | null;
  error: string | null;
  repository_id: string | null;
  encryption: string | null;
  borg_version: string | null;
  stored_bytes: number | null;
  original_bytes: number | null;
  deduplicated_bytes: number | null;
  quota_bytes: number | null;
  used_percent: number | null;
  staging_free_bytes: number | null;
  staging_total_bytes: number | null;
  last_gc_at: string | null;
  last_verify_at: string | null;
  last_verify_ok: boolean | null;
  last_restore_test_at: string | null;
  last_restore_test_ok: boolean | null;
};

export type RestoreJob = {
  id: string;
  target_id?: number;
  kind: "full" | "tenant_copy";
  state: RestoreJobState;
  archive_name: string;
  backup_set_id: string | null;
  options: Record<string, unknown>;
  plan: Record<string, unknown>;
  requested_by_email: string | null;
  created_at: string;
  started_at: string | null;
  finished_at: string | null;
  heartbeat_at: string | null;
  worker_active: boolean;
  progress: Record<string, string | number | null>;
  error_code: string | null;
  error_message: string | null;
  result: Record<string, unknown> | null;
  cancel_requested: boolean;
  events: BackupEvent[];
};

export type BackupStatus = {
  enabled: boolean;
  overall: "ok" | "warning" | "critical" | "disabled";
  problems: BackupProblem[];
  last_success: BackupSet | null;
  last_failure: BackupJob | null;
  next_backup_at: string | null;
  restore_point_count: number;
  protected_count: number;
  latest_object_bytes: number | null;
  latest_db_bytes: number | null;
  repository: BackupRepositoryStatus;
  last_verified_at: string | null;
  last_verified_archive: string | null;
  last_restore_test_at: string | null;
  last_restore_test_archive: string | null;
  current_job: BackupJob | null;
  current_restore: RestoreJob | null;
  worker_heartbeat_at: string | null;
  worker_alive: boolean;
  /** Alle Backup-Ziele als Karten (1.14); overall gilt über alle Ziele */
  targets?: BackupTarget[];
};

/** Backup-Ziel (1.14): eingerichtet nur auf dem Server, im Adminportal nur Anzeige, Prüfung, Backup jetzt. */
export type BackupTarget = {
  id: number;
  name: string | null;
  configured: boolean;
  immutable: boolean;
  overall: "ok" | "warning" | "critical" | "disabled";
  problems: BackupProblem[];
  interval_hours: number;
  schedule_offset_minutes: number;
  keep_within_days: number;
  keep_daily: number;
  keep_weekly: number;
  keep_monthly: number;
  next_backup_at: string | null;
  last_success_at: string | null;
  last_success_archive: string | null;
  last_failure_at: string | null;
  last_failure_code: string | null;
  restore_point_count: number;
  last_verified_at: string | null;
  last_restore_test_at: string | null;
  /** null für Support-Admins */
  repository_url: string | null;
  repository: BackupRepositoryStatus;
  probe: BackupProbe;
  first_seen_at: string | null;
  removed_at: string | null;
};

export type BackupSettings = {
  schedule_enabled: boolean;
  interval_hours: number;
  schedule_offset_minutes: number;
  keep_within_days: number;
  keep_daily: number;
  keep_weekly: number;
  keep_monthly: number;
  verify_interval_hours: number;
  verify_sample_objects: number;
  restore_test_interval_days: number;
  success_notification: "off" | "daily" | "each";
  worker_config: Record<string, string | number | boolean | null>;
  repository: BackupRepositoryStatus;
  ntfy_configured: boolean;
  updated_at: string;
  updated_by_email: string | null;
  /** «Verbindung jetzt prüfen» (1.7, Migration 0291) */
  probe: BackupProbe;
};

/** Notfallmappe (1.9.1, Backups › Notfallmappe): nur Namen und Zeitpunkte, nie Werte. */
export type RecoveryKitStatus = {
  confirmed_at: string | null;
  confirmed_by_email: string | null;
  confirmed_version: string | null;
  current_version: string | null;
  keys_changed: boolean;
  added_keys: string[];
  removed_keys: string[];
  key_fingerprint: string;
  env_key_count: number;
  secret_file_count: number;
};

export type RecoveryKitScript = {
  script: string;
  file_name: string;
  key_fingerprint: string;
  generated_at: string;
  environment: "prod" | "test";
};

export type BackupProbeStepName = "read" | "write" | "lock";
export type BackupProbe = {
  state: "idle" | "pending" | "done";
  requested_at: string | null;
  requested_by_email: string | null;
  finished_at: string | null;
  ok: boolean | null;
  /** nur bei pending: Art des laufenden Auftrags, auf dessen Ende die Prüfung wartet */
  waiting_for?: "backup" | "verify" | "restore_test" | "retention" | "restore" | "job" | null;
  steps: Partial<Record<BackupProbeStepName, { state: "ok" | "failed" | "skipped"; code: string | null }>>;
};

export type RestorePreview = {
  kind: "full" | "tenant_copy";
  target_id?: number;
  target_name?: string | null;
  backup_set: BackupSet;
  schema_state: "same" | "upgrade" | "newer" | "unknown";
  schema_revision: string | null;
  schema_head: string | null;
  target_profile_name: string | null;
  target_profile_provider: string | null;
  tenant: BackupTenant | null;
  new_name: string | null;
  name_conflict: boolean;
  steps: string[];
  risks: string[];
  blockers: string[];
  confirmation_phrase: string;
  requires_passkey: boolean;
  estimated_bytes: number;
};

// Cashflow im Plattform-Adminportal (/admin/cashflow), Beträge in Rappen.
export type CashflowCostKind = "fixed" | "percent";
export type CashflowCostStatus = "active" | "planned";
export type CashflowCostInterval = "monthly" | "yearly" | "once";
export type TenantChargeStatus = "open" | "paid" | "waived";

export type CashflowCost = {
  id: string;
  name: string;
  kind: CashflowCostKind;
  amount_rp: number | null;
  percent_bp: number | null;
  interval: CashflowCostInterval | null;
  start_date: string;
  end_date: string | null;
  status: CashflowCostStatus;
  note: string | null;
  next_due_on: string | null;
  monthly_equivalent_rp: number;
  created_at: string;
  updated_at: string;
};

export type CashflowCostWrite = {
  name: string;
  kind: CashflowCostKind;
  amount_rp: number | null;
  percent_bp: number | null;
  interval: CashflowCostInterval | null;
  start_date: string;
  end_date: string | null;
  status: CashflowCostStatus;
  note: string | null;
};

export type TenantChargeLine = {
  kind: "plan" | "feature" | "storage_package" | "discount";
  label: string;
  amount_rp: number;
  quantity?: number | null;
  percent?: number | null;
};

export type TenantCharge = {
  id: string;
  tenant_id: string | null;
  tenant_name: string;
  period_start: string;
  period_end: string;
  billing_cycle: "monthly" | "yearly";
  amount_rp: number;
  lines: TenantChargeLine[];
  status: TenantChargeStatus;
  paid_on: string | null;
  note: string | null;
  updated_at: string;
  due_on: string;
  is_overdue: boolean;
  /** Mahnung von Hand (1.10): letzte Stufe (0 = keine) */
  reminder_level?: number;
  reminder_sent_at?: string | null;
};

export type TenantChargeStatusTotals = { count: number; amount_rp: number };

export type TenantChargePage = {
  items: TenantCharge[];
  total: number;
  totals: Record<TenantChargeStatus | "overdue", TenantChargeStatusTotals>;
};

export type CashflowMonth = {
  month: string;
  income_rp: number;
  fixed_rp: number;
  percent_rp: number;
  planned_fixed_rp: number;
  planned_percent_rp: number;
  open_rp: number;
  is_future: boolean;
};

export type CashflowBalance = { income_rp: number; expenses_rp: number; planned_expenses_rp: number };

export type CashflowOverview = {
  year: number;
  years: number[];
  today: string;
  months: CashflowMonth[];
  year_to_date: CashflowBalance;
  all_time: CashflowBalance;
  run_rate: {
    income_rp: number;
    fixed_rp: number;
    percent_rp: number;
    planned_fixed_rp: number;
    planned_percent_rp: number;
    paying_tenants: number;
  };
  open: TenantChargeStatusTotals;
  waived: TenantChargeStatusTotals;
  overdue: TenantChargeStatusTotals;
};

// Forderungen aus Sicht des Mandanten (Abo & Nutzung), ohne interne Notiz.
export type TenantPortalChargeStatus = "open" | "overdue" | "paid" | "waived";

export type TenantPortalCharge = {
  id: string;
  period_start: string;
  period_end: string;
  billing_cycle: "monthly" | "yearly";
  amount_rp: number;
  lines: TenantChargeLine[];
  status: TenantPortalChargeStatus;
  due_on: string;
  paid_on: string | null;
};

export type TenantPortalCharges = {
  items: TenantPortalCharge[];
  open: TenantChargeStatusTotals;
  overdue: TenantChargeStatusTotals;
  payment_term_days: number;
};

// ── Audit-Log / Verlauf (Datenschutz-Audit PRIV-013) ─────────────────────

export type ActivityEntry = {
  created_at: string;
  action: string;
  category: string;
  outcome: "success" | "failure";
  actor_kind: "user" | "platform" | "system" | "deleted";
  actor_name: string | null;
  entity_type: string | null;
};

export type ActivityActor = { key: string; kind: ActivityEntry["actor_kind"]; name: string | null };

export type ActivityPage = {
  items: ActivityEntry[];
  total: number;
  categories: string[];
  /** Auswahllisten der Spaltenfilter (alles, was im Verlauf vorkommt) */
  actions?: string[];
  actors?: ActivityActor[];
};

export type AuditLogEntry = {
  id: number;
  created_at: string;
  action: string;
  outcome: "success" | "failure";
  tenant_id: string | null;
  tenant_name: string | null;
  actor_email: string | null;
  actor_name: string | null;
  /** 1.5.1: Art und öffentliche ID des Akteurs (für «Alle von …») */
  actor_kind?: "user" | "admin" | "system" | null;
  actor_id?: string | null;
  ip_hash: string | null;
  entity_type: string | null;
  entity_id: number | null;
  details: Record<string, unknown>;
};

export type AuditLogPage = {
  items: AuditLogEntry[];
  total: number;
  retention_days?: number | null;
  // Hash-Kette (1.14): Zeitpunkt des letzten Siegels, Altbestand von vor 1.14 noch in Arbeit
  sealed_until?: string | null;
  seal_legacy_pending?: boolean;
};

// Anliegen (backend app/schemas/agenda.py)
export type AgendaScheduleKind = "next_meeting" | "month";
export type AgendaSchedule = { kind: AgendaScheduleKind; month?: string | null };
export type AgendaItemState = "waiting" | "scheduled" | "treated";
export type AgendaProtocolRef = {
  id: string;
  protocol_number: string;
  title?: string | null;
  protocol_date: string;
  status: string;
};
export type AgendaItem = {
  id: string;
  title: string;
  body?: string | null;
  template_id: string;
  template_name: string;
  template_element_id?: string | null;
  template_element_name?: string | null;
  schedule_kind: AgendaScheduleKind;
  scheduled_month?: string | null;
  earliest_date: string;
  postponed_count: number;
  state: AgendaItemState;
  protocol?: AgendaProtocolRef | null;
  is_bound: boolean;
  can_edit: boolean;
  created_by_name?: string | null;
  created_at: string;
  updated_at: string;
};
export type ProtocolAgendaItem = {
  id: string;
  title: string;
  body?: string | null;
  protocol_element_id?: string | null;
  postponed_count: number;
  can_edit: boolean;
};
export type AgendaTemplateOption = { id: string; name: string; points: { id: string; name: string }[] };

// ── Pendenzen-Bussen (backend/app/schemas/todo_fines.py) ─────────────

export type FineSplitMode = "each" | "split";
export type TodoFineMode = "auto" | "rule" | "fixed" | "none";

export type FineTariffGroup = {
  id: string;
  name: string;
  sort_index: number;
  is_default: boolean;
  member_count: number;
  /** Anwesenheitsbussen je Tarif (Migration 0172); null = Vereinstarif */
  amount_late: number | null;
  amount_absent: number | null;
};

export type FineTariffMember = {
  participant_id: string;
  display_name: string;
  tariff_group_id: string | null;
  is_active: boolean;
};

export type TodoFineRuleRate = {
  tariff_group_id: string;
  base_amount: number;
  interval_amount: number;
};

export type TodoFineRuleFilter = {
  tags: string[];
  task_package_ids: string[];
  participant_ids: string[];
  role_ids: string[];
};

export type TodoFineRule = {
  id: string;
  name: string;
  sort_index: number;
  is_active: boolean;
  applies_from: string;
  interval_days: number;
  split_mode: FineSplitMode;
  account_id: string | null;
  filter: TodoFineRuleFilter;
  rates: TodoFineRuleRate[];
};

export type TodoFineRuleRef = { id: string; name: string };

export type TodoFineStatus = "running" | "conflict" | "pending" | "collected" | "deleted" | "refunded";

export type TodoFineListItem = {
  id: string | null;
  status: TodoFineStatus;
  todo_id: string | null;
  task: string;
  participant_id: string | null;
  participant_name: string | null;
  tariff_name: string | null;
  rule_name: string | null;
  matching_rules: TodoFineRuleRef[];
  due_date: string | null;
  completed_on: string | null;
  days_late: number;
  amount: number;
  account_id: string | null;
  currency_label: string | null;
  collected_at: string | null;
  collected_by_display_name: string | null;
  delete_comment: string | null;
  deleted_at: string | null;
  deleted_by_display_name: string | null;
  can_reopen: boolean;
  refunded_at?: string | null;
  refund_reason?: string | null;
  can_refund?: boolean;
};

export type TodoFineEvaluationState =
  | "ok" | "conflict" | "no_rule" | "rule_missing" | "none" | "cancelled" | "no_due_date" | "on_time" | "no_assignee";

export type TodoFineEvaluation = {
  state: TodoFineEvaluationState;
  fine_mode: TodoFineMode;
  fine_rule_id: string | null;
  fine_fixed_amount: number | null;
  fine_split_mode: FineSplitMode | null;
  rule_id: string | null;
  rule_name: string | null;
  matching_rules: TodoFineRuleRef[];
  due_date: string | null;
  days_late: number;
  running: boolean;
  frozen: boolean;
  split_mode: FineSplitMode | null;
  lines: { participant_id: string | null; participant_name: string; tariff_name: string | null; amount: number }[];
  total: number;
  can_manage: boolean;
  /** Nur für die Kasse: Regeln, die im Modus «automatisch» passen würden («passt» im Menü). */
  auto_rules?: TodoFineRuleRef[];
  /** Vereinswährung (Mandanten-Einstellungen). */
  currency?: string;
  /** Bussen-Vorschau mit Stufen (Karte im Pendenz-Dialog), aus derselben Rechnung wie das Einfrieren. */
  fine_preview?: TodoFinePreview | null;
};

export type TodoFinePreviewStep = { day: string; days_late: number; amount: number; past: boolean; next: boolean };

export type TodoFinePreview = {
  state: "upcoming" | "running" | "frozen";
  kind: "rule" | "fixed";
  day: string;
  days_late: number;
  amount: number;
  people: number;
  participant_name: string | null;
  tariff_name: string | null;
  rate: { base_amount: number; interval_amount: number; interval_days: number } | null;
  steps: TodoFinePreviewStep[];
};

// ── E-Mail-Benachrichtigungen (backend/app/notifications, Migration 0170) ──

export type SmtpSecurity = "starttls" | "ssl" | "none";

export type EmailSettings = {
  email_enabled: boolean;
  smtp_host: string | null;
  smtp_port: number;
  smtp_security: SmtpSecurity;
  smtp_username: string | null;
  smtp_password_set: boolean;
  email_from_address: string | null;
  email_from_name: string;
  email_link_base_url: string | null;
  effective_link_base_url: string | null;
  email_last_sent_at: string | null;
  email_last_error: string | null;
  email_last_error_at: string | null;
  pending_count: number;
  failed_count: number;
};

export type EmailSettingsWrite = {
  email_enabled: boolean;
  smtp_host: string | null;
  smtp_port: number;
  smtp_security: SmtpSecurity;
  smtp_username: string | null;
  /** null = unverändert, "" = entfernen */
  smtp_password: string | null;
  email_from_address: string | null;
  email_from_name: string;
  email_link_base_url: string | null;
};

export type NotificationCategory = "todo_new" | "todo_reminders" | "todo_submissions" | "fines" | "submission_changes" | "exports" | "security_logins" | "imports" | "integrations" | "platform_announcements" | "claude_access" | "setup_reminders" | "account" | "platform_notices" | "storage_alerts" | "circle_changes" | "publication" | "events" | "event_reminders" | "meeting_mail" | "submission_arrivals" | "time_reminders";

export type NotificationPreference = {
  /** Katalog-Schlüssel (backend/app/notifications/catalog.py), auch Kategorien anderer Pakete */
  category: NotificationCategory | (string & {});
  /** Kanal E-Mail */
  enabled: boolean;
  /** Kanal «In hocX» (1.11) */
  app_enabled: boolean;
  /** Mail kommt immer (Konto und Sicherheit, Mitteilungen des Betreibers) */
  mail_locked: boolean;
  mail_available: boolean;
  app_available: boolean;
};

export type NotificationPreferences = {
  preferences: NotificationPreference[];
  has_email: boolean;
  email_enabled: boolean;
};

// ── Benachrichtigungen in der App (1.11, backend/app/notifications/inbox.py) ──

export type InboxItem = {
  id: string;
  category: string;
  /** Art aus dem Katalog, z. B. "todo.assigned" */
  kind: string;
  /** Subjekt: todo, fine, submission_assignment, export, import_job, integration, account, claude_connection, dpa, charge, storage, notice */
  subject_type: string;
  subject_ref: string;
  /** Titel des Subjekts (z. B. Pendenz), nie Namen anderer Personen */
  title: string;
  params: Record<string, string | number>;
  /** Gebündelte Ereignisse («3 neue Abgaben») */
  count: number;
  created_at: string;
  updated_at: string;
  read: boolean;
  /** Gegenstandslos (von jemand anderem erledigt, gelöscht, storniert) */
  resolved: boolean;
};

export type InboxList = {
  items: InboxItem[];
  unread: number;
  unread_by_category: Record<string, number>;
  has_more: boolean;
};

// ── Konto: «Passwort vergessen» und Einladung (backend/app/notifications/account.py) ──

export type AccountLinkPreview = {
  purpose: "password_reset" | "invite" | "email_change" | "login_confirm";
  display_name: string;
  /** email_change: die neue Adresse, an die der Link ging */
  email: string;
  tenant_name: string;
  /** Nur für die Person mit dem Link (1.10): false, wenn die Adresse auf hocX schon einen Login hat */
  email_available?: boolean;
};

/** POST /api/auth/account-link/confirm: neue Login-Adresse bzw. eingerichteten Login bestätigen (1.10). */
export type AccountLinkConfirm = {
  /** email_change_held (1.13): bestätigt, wirksam erst ab effective_at (Konto ohne zweiten Faktor) */
  purpose: "email_change" | "email_change_held" | "login_confirm";
  email: string;
  effective_at?: string | null;
};

/** POST /api/auth/account-link/complete: Einladung liefert das Login-Ticket für den zweiten Faktor. */
export type AccountLinkComplete = {
  purpose: "password_reset" | "invite";
  mfa: PendingMfaLogin | null;
  mfa_required: boolean | null;
};

export type ParticipantInvite = {
  participant_id: string;
  created_at: string;
  sent_at: string | null;
  expires_at: string | null;
};

/** POST /api/search (routes/search.py): Treffer der globalen Suche aus der Datenbank. */
export type GlobalSearchResult = {
  people: { id: string; name: string; email: string | null; is_active: boolean }[];
  files: { id: string; name: string; is_image: boolean; is_video?: boolean; context: string }[];
  /** Treffer im Dateiinhalt (1.19): extrahierter bzw. erkannter Text, mit kurzem Auszug */
  file_texts?: { id: string; name: string; is_image: boolean; is_video?: boolean; context: string; excerpt: string; created_at?: string | null; classification?: number; ocr?: boolean }[];
  /** Elemente der Bibliothek und ihre Blöcke (nur mit templates.edit) */
  elements?: { id: string; title: string; description: string | null }[];
  blocks?: { element_id: string; element_title: string; block_id: number; title: string }[];
  /** Strukturierte Listen nach Namen (nur mit meetings.edit), ohne Einträge */
  lists?: { id: string; name: string; description: string | null }[];
};

/** Zuschnitt-Vorschlag eines Bildes mit Texterkennung (1.19 B+, GET/POST /api/documents/{id}/crop) */
export type DocumentCrop = {
  status: "proposed" | "accepted" | "rejected" | "adjusted";
  corners: number[][] | null;
  confidence: number | null;
  preview_url: string | null;
  processing: boolean;
};

/** GET /api/public-links (app/public_links): gerade gültige Zugangswege ohne Anmeldung. */
export type PublicLinkItem = {
  kind: string;
  id: string;
  label: string;
  params: Record<string, string | number>;
  created_at: string | null;
  created_by: string | null;
  expiry: "date" | "never" | "single_use" | "window";
  expires_at: string | null;
  last_used_at: string | null;
  manage_href: string | null;
};

/** GET /api/public-links/partner-history: Verlauf der Partner-Organisationen (nur eigene Alben). */
export type PartnerHistoryEntry = {
  at: string;
  event: "invited" | "accepted" | "declined" | "public_link_created";
  actor: "partner" | "own";
  /** null: kein Trust mit dieser Organisation (Name erst nach angenommener Freigabe) */
  partner: string | null;
  person: string | null;
  album: string;
  link_name: string | null;
  expires_at: string | null;
};

/** POST /api/public/submission-access/view: eigene Abgabe über den persönlichen Link. */
export type SubmissionAccessView = {
  tenant_name: string;
  person_name: string;
  title: string;
  description: string | null;
  element_label: string;
  window_start: string | null;
  window_end: string | null;
  status: "open" | "submitted" | "closed";
  submitted_at: string | null;
  files: { id: string; name: string; size: number | null; scan_status: string }[];
  can_withdraw: boolean;
  can_upload: boolean;
  allowed_file_types: string[];
  max_file_size_mb: number;
  remaining_files: number | null;
};

// ── Anmeldeschutz (Auth-Audit 2026-11-20): Step-up und angemeldete Geräte ──

export type StepUpMethod = "totp" | "passkey" | "password";

export type StepUpOptions = {
  methods: StepUpMethod[];
  /** Passkey-Pflicht (1.13): nur noch Passkey */
  passkey_required?: boolean;
  preferred?: StepUpMethod | null;
  auth_time: string | null;
};

export type SessionDevice = {
  id: string;
  current: boolean;
  user_agent_family: string | null;
  host: string | null;
  created_at: string;
  last_seen_at: string;
  mfa: boolean;
  via_bridge: boolean;
  /** Ländercode (ISO 3166-1 alpha-2) aus der lokalen GeoIP-Datenbank, nie die IP */
  country?: string | null;
};

export type SessionDeviceList = {
  sessions: SessionDevice[];
  legacy_session: boolean;
};

/** «Mein Profil › Sicherheitsaktivität» (GET /api/users/me/security-activity) */
export type SecurityActivityItem = {
  at: string;
  kind: "login.success" | "login.mfa.incomplete" | "password.change" | "reset.complete" | "mfa.enroll" | "mfa.remove";
  reason: "wrong_code" | "passkey_failed" | "abandoned" | null;
  device: string | null;
  country: string | null;
};

export type KnownDevice = {
  id: string;
  user_agent_family: string | null;
  created_at: string;
  last_seen_at: string;
  current: boolean;
  country?: string | null;
};

// ── Admin-Handaktionen 1.10 (Sammelaktionen, Notizen, Mahnungen) ─────────────────────────────

export type TenantAdminNote = {
  id: string;
  body: string;
  author_name: string | null;
  author_email: string | null;
  edited_by_name: string | null;
  created_at: string;
  updated_at: string;
};

export type BulkResultItem = { id: string; name: string | null; outcome: "ok" | "unchanged" | "not_found" | "error"; detail: string | null };
export type BulkResult = { items: BulkResultItem[]; succeeded: number; failed: number };
export type BulkAnnouncementResult = BulkResult & { recipients: number };

export type BulkSubscriptionPreviewItem = {
  id: string;
  name: string | null;
  found: boolean;
  current_plan_code: string | null;
  current_plan_name: string | null;
  unchanged: boolean;
  billing_cycle: "monthly" | "yearly" | null;
  new_price_rp: number | null;
  discount_percent: number;
  read_only_features: string[];
  removed_features: string[];
  user_count: number;
  new_user_limit: number | null;
  exceeds_user_limit: boolean;
  storage_used_bytes: number;
  new_storage_quota_bytes: number | null;
  exceeds_storage: boolean;
};

export type BulkSubscriptionPreview = { plan_code: string; plan_name: string; items: BulkSubscriptionPreviewItem[] };

export type BulkAnnouncementPreview = {
  items: { id: string; name: string | null; found: boolean; recipients: number }[];
  total_recipients: number;
  max_recipients: number;
  sample_subject: string;
  sample_text: string;
};

export type ChargeReminderPreview = {
  charge_id: string;
  tenant_name: string;
  level: number;
  recipients: number;
  amount_rp: number;
  due_on: string;
  last_reminder_at: string | null;
};

/** Verlauf der Abgleiche einer externen Quelle (eCamp, Feiertage): GET
 * /api/integrations/connections/{id}/runs?limit=1..50 (Recht integrations.manage), neueste zuerst,
 * je Verbindung die letzten 50 (Migration 0425_integration_sync_run). Nur Codes und Zähler. */
export type SyncRunTrigger = "auto" | "manual" | "setup" | "upload";

export type SyncRun = {
  id: number;
  trigger: SyncRunTrigger;
  outcome: "ok" | "failed";
  /** kuratierter Fehlercode (Übersetzung im Frontend), nie ein Fehlertext */
  error_code: string | null;
  sources: number | null;
  created: number | null;
  updated: number | null;
  deleted: number | null;
  unchanged: number | null;
  kept: number | null;
  started_at: string | null;
  finished_at: string;
};

// ── Einrichtungs-Assistent (backend/app/api/routes/setup.py, hocX 1.11) ──

export type SetupMode = "wizard" | "card" | "off";
export type SetupStepStatus = "open" | "done" | "skipped" | "not_needed";
export type SetupStepKey =
  | "profil" | "brand" | "avv" | "members" | "roles" | "invite" | "cycle" | "template" | "events" | "packages"
  | "files" | "photos" | "finance" | "abgabebox" | "domain" | "claude"
  | "security" | "mobile" | "mprofile" | "work" | "kasse" | "notify";
export type SetupGroup = "org" | "people" | "meet" | "files" | "modules" | "safe" | "me";
export type SetupFeatureState = "included" | "locked" | "new";

/** Ein Schritt aus dem Katalog des Backends (services/setup/catalog.py) samt Zustand. */
export type SetupStep = {
  key: SetupStepKey;
  group: SetupGroup;
  scope: "tenant" | "person";
  status: SetupStepStatus;
  /** derived = aus den Daten, manual = von Hand, legacy = Bestandsverein ohne Ableitung */
  source: "derived" | "manual" | "legacy" | null;
  /** Zahlen für die Anzeige, z. B. { count: 42 } Mitglieder */
  detail: Record<string, number> | null;
  set_by: string | null;
  set_at: string | null;
  choice: Record<string, string | number | boolean>;
  feature: string | null;
  feature_state: SetupFeatureState;
  required: boolean;
  can_skip: boolean;
  can_mark_not_needed: boolean;
  blocked_by: SetupStepKey[];
  /** Im Modus «wizard» noch gesperrt (z. B. Mitglieder vor dem AVV) */
  blocked: boolean;
  /** Darf das Konto den Schritt erledigen? Sonst fehlen missing_permissions */
  permitted: boolean;
  missing_permissions: string[];
  desktop_preferred: boolean;
  minutes: number;
  /** false = nur von Hand erledigt */
  derivable: boolean;
};

export type SetupProgress = { done: number; total: number; open: number };
export type SetupCardState = { visible: boolean; hidden: boolean; reminder_due: boolean };

/** GET /api/setup */
export type SetupState = {
  mode: SetupMode;
  started_at: string;
  steps: SetupStep[];
  progress: SetupProgress;
  next: SetupStepKey[];
  card: SetupCardState;
  welcome_pending: boolean;
  wizard_finished: boolean;
  can_manage: boolean;
};

/** GET /api/setup/summary */
export type SetupSummary = {
  mode: SetupMode;
  progress: SetupProgress;
  card: SetupCardState;
  welcome_pending: boolean;
  next: { key: SetupStepKey; group: SetupGroup; feature_state: SetupFeatureState }[];
};

/** PUT /api/setup/steps/{key} */
export type SetupStepUpdate = { status: SetupStepStatus; choice?: Record<string, string | number | boolean> | null };

/** GET /api/setup/team */
export type SetupTeamMember = {
  person_id: string;
  display_name: string;
  invite: "accepted" | "pending";
  mfa: boolean;
  calendar: boolean;
  steps_done: number;
  steps_total: number;
  can_remind_from: string | null;
  is_self: boolean;
};
export type SetupTeam = { people: SetupTeamMember[]; pending_invites: number };

/** POST /api/setup/team/remind */
export type SetupRemindResult = { person_id: string; result: "sent" | "too_soon" | "not_eligible" };
export type SetupRemindResponse = { results: SetupRemindResult[] };

/** Stufe eines Protokolls (GET/PUT /api/protocols/{id}/classification, 1.15 K3). */
export type ProtocolClassification = {
  classification: number;
  classification_min: number;
  level: number;
  reasons: ("fines" | "personnel" | "images" | "person_contacts" | "confidential_list")[];
  projected_minimum: number | null;
  exception_active: boolean;
  final: boolean;
  can_raise: boolean;
  can_lower: boolean;
};

/** Übersicht «Klassifizierungs-Abweichungen» (GET /api/classification/deviations, 1.15 K3). */
export type ClassificationDeviation = {
  protocol_id: string;
  protocol_number: string;
  title: string | null;
  protocol_date: string;
  level: number;
  content_level: number;
  cause: "exception" | "legacy" | "lowered";
};

/** Organisationseinstellung der Klassifizierung (GET/PUT /api/classification/policy). */
export type ClassificationPolicy = {
  levels: string[];
  default_level: number;
  max_stored_level: number;
  sensitive_internal_allowed: boolean;
};

// Beiträge / Rechnungslauf (F5, 1.18). Alle Beträge als Ganzzahl in Rappen (Grundsatz F0).
export type DuesRunStatus = "draft" | "ready" | "issuing" | "issued" | "cancelled";
export type DuesDelivery = "email" | "print";
export type DuesMemberStatus = "open" | "paid" | "overdue";

export type DuesType = {
  id: string;
  name: string;
  amount_rappen: number;
  income_account_id: string;
  income_account_name: string | null;
  assign_list_id: string | null;
  assign_role_id: string | null;
  assign_label: string;
  priority: number;
  is_archived: boolean;
};

export type DuesTypeListResponse = { dues_types: DuesType[] };

export type DuesTypeWrite = {
  name: string;
  amount_rappen: number;
  income_account_id: string;
  assign_list_id?: string | null;
  assign_role_id?: string | null;
  priority: number;
};

export type DuesPreview = {
  count: number;
  sum_rappen: number;
  email: number;
  print: number;
  without_address_email: number;
  excluded: number;
  total_members: number;
  /** Rechnungen an einen Zahler statt an das Mitglied (1.19 GP4). */
  payer_routed?: number;
};

export type DuesRunItem = {
  id: string;
  member_name: string;
  dues_type_id: string;
  dues_type_name: string;
  amount_rappen: number;
  excluded: boolean;
  exclude_reason: string | null;
  delivery: DuesDelivery | null;
  has_email: boolean;
  has_address: boolean;
  /** «Rechnung an» (1.19 GP4): Zahler oder Mitglied; has_email/has_address gelten für diesen Empfänger. */
  bill_to_name?: string;
  bill_to_payer?: boolean;
  invoice_id: string | null;
  invoice_number: string | null;
  invoice_status: string | null;
};

export type DuesRunRead = {
  id: string;
  book_id: string;
  title: string;
  status: DuesRunStatus;
  fiscal_year_id: string;
  issue_date: string | null;
  due_date: string | null;
  is_followup: boolean;
  preview: DuesPreview | null;
  preview_hash: string | null;
  issued_count: number;
  total_count: number;
  created_at: string;
  issued_at: string | null;
  items: DuesRunItem[];
};

export type DuesRunListItem = {
  id: string;
  title: string;
  status: DuesRunStatus;
  is_followup: boolean;
  issue_date: string | null;
  due_date: string | null;
  total_count: number;
  issued_count: number;
  sum_rappen: number;
  created_at: string;
};

export type DuesRunListResponse = { runs: DuesRunListItem[] };

// ── Bankabgleich (camt) und Erinnerungen (F6, 1.18) ──────────────────────────────

export type BankMatchMode = "suggest" | "auto";
export type BankLineStatus = "new" | "suggested" | "matched" | "booked" | "ignored";
export type BankBucket = "clear" | "review" | "unassigned" | "booked" | "ignored";

export type BankSettings = {
  bank_match_mode: BankMatchMode;
  reminder_mode: BankMatchMode;
  reminder_after_days: number[];
  // 1.19 M-a: neue Frist je Mahnung (Tage)
  reminder_deadline_days?: number;
  // 1.19 M2: Mahngebühr je Stufe in Rappen (Index 0 = Stufe 1), leer = keine
  reminder_fees_rappen?: number[];
  // 1.19 Ü4: Überzahlung bis zu diesem Betrag automatisch als Einnahme (0 = aus)
  overpayment_threshold_rappen?: number;
};

/** Guthaben eines Zahlers aus einer Überzahlung (1.19 Ü1-Ü5). */
export type CreditBalance = {
  id: string;
  status: "open" | "refund_pending" | "applied" | "refunded" | "kept" | "voided";
  amount_rappen: number;
  currency: string;
  payer_name: string;
  source_invoice_id: string | null;
  source_invoice_number: string | null;
  applied_invoice_number: string | null;
  refund_possible: boolean;
  suggested_invoices: { id: string; number: string | null; open_rappen: number }[];
  created_at: string;
};
export type CreditBalanceList = { credits: CreditBalance[]; open_rappen: number };

export type BankMoneyAccount = { id: string; name: string; open_lines: number };
export type BankMoneyAccountList = { accounts: BankMoneyAccount[] };

export type BankBucketCounts = {
  clear: number;
  review: number;
  unassigned: number;
  booked: number;
  ignored: number;
};

export type BankImport = {
  id: string;
  format: string;
  message_id: string | null;
  period_from: string | null;
  period_to: string | null;
  line_count: number;
  auto_booked_count: number;
  status: string;
  imported_at: string;
  account_id: string | null;
  account_name: string | null;
  buckets: BankBucketCounts;
};

export type BankImportList = { imports: BankImport[] };

export type BankLineSuggestion = {
  type: "invoice_payment" | "simple_booking" | string;
  confidence: "exact" | "probable" | "unclear" | string;
  reason: string;
  cross_book: boolean;
  invoice_id: string | null;
  invoice_number: string | null;
  open_rappen: number | null;
  category_id: string | null;
  category_name: string | null;
  /** Belastung gegen eine Lieferantenrechnung (1.19 GP6, type «supplier_payment») */
  supplier_invoice_id?: string | null;
  supplier_invoice_number?: string | null;
  /** Vorschlag für einen Überzahlungs-Rest (1.19 Ü1/Ü4): credit | keep */
  overpayment_default?: string | null;
  /** Buchübergreifend (1.19 C2, Design Nr. 90): Buch der Rechnung, sonst null */
  invoice_book_id?: string | null;
  invoice_book_name?: string | null;
};

export type BankLine = {
  id: string;
  booking_date: string | null;
  value_date: string | null;
  amount_rappen: number;
  currency: string;
  reference: string | null;
  remittance: string | null;
  counterparty_name: string | null;
  counterparty_iban: string | null;
  status: BankLineStatus;
  bucket: BankBucket;
  auto: boolean;
  suggestion: BankLineSuggestion | null;
};

export type BankImportDetail = { import: BankImport; lines: BankLine[] };

// CSV-/Excel-Kontoauszug (1.19 C4): Vorschau mit Spaltenzuordnung (Beträge in Rappen)
export type BankCsvPreview = {
  detected_columns: string[];
  resolved_map: Record<string, string>;
  samples: Record<string, string>;
  remembered: boolean;
  date_format: string;
  decimal: string;
  rows: {
    row_number: number; booking_date: string | null; value_date: string | null; amount_rappen: number | null;
    balance_rappen: number | null; text: string; reference: string; counterparty: string; errors: string[];
  }[];
  valid_count: number;
  error_count: number;
  known_count: number;
  similar_count: number;
  credits_rappen: number;
  debits_rappen: number;
  balance_check: "ok" | "mismatch" | "incomplete" | "unavailable";
  opening_rappen: number | null;
  closing_rappen: number | null;
  /** Datum ohne Jahr ohne eindeutigen Wochentag: Jahr wählen (undated_options). */
  undated_rows: number;
  undated_options: number[];
};

export type BankActionResult = { booked: number; skipped: number; failed: number };

export type BankInvoiceCandidate = {
  id: string;
  number: string | null;
  recipient_name: string;
  open_rappen: number;
  book_id: string | null;
};
export type BankInvoiceCandidateList = { candidates: BankInvoiceCandidate[] };

export type InvoiceReminder = {
  id: string;
  invoice_id: string;
  invoice_number: string | null;
  recipient_name: string;
  amount_rappen: number;
  open_rappen: number;
  due_date: string | null;
  level: number;
  status: "proposed" | "sent" | "cancelled" | string;
  mode: "manual" | "auto" | string;
  created_at: string;
  // 1.19 M-a: reminder | dunning_first | dunning_last
  kind?: "reminder" | "dunning_first" | "dunning_last";
  blocked?: boolean;
  due_on?: string | null;
  /** Mahngebühr, die beim Versand belastet wird (1.19; in open_rappen schon enthalten), 0 = keine */
  fee_rappen?: number;
  /** Grund der geltenden Mahnsperre (Tooltip «gesperrt»), sonst null */
  block_reason?: string | null;
  /** Empfänger mit E-Mail; ohne geht die Erinnerung per Post («Briefe drucken») */
  has_email?: boolean;
};
export type ReminderListResponse = { reminders: InvoiceReminder[]; pending: number };
export type SkippedReminder = { invoice_number: string | null; recipient_name: string; reason: "blocked" | "no_email" | "closed" | "fee_failed" | "not_found" | string };
export type SendRemindersResult = { sent: number; skipped: number; skipped_items?: SkippedReminder[] };


// --- Lieferantenrechnungen (Kreditoren, 1.19 GP6) ---------------------------------------------

export type SupplierInvoiceStatus = "draft" | "open" | "partially_paid" | "paid" | "cancelled";

export type SupplierInvoiceLineWrite = {
  description: string;
  amount_rappen: number;
  expense_account_id: string;
  vat_code?: string | null;
  event_id?: string | null;
  project_id?: string | null;
};

export type SupplierInvoiceWrite = {
  partner_id: string;
  supplier_reference?: string | null;
  invoice_date?: string | null;
  due_date?: string | null;
  iban?: string | null;
  reference_type: PaymentReferenceType;
  reference?: string | null;
  message?: string | null;
  note?: string | null;
  lines: SupplierInvoiceLineWrite[];
  /** «Vorsteuer laut Beleg» je Satz-Code (1.19 GP6b); leer = berechnet */
  vat_declared?: { vat_code: string; vat_rappen: number }[];
  /** Skonto-Bedingung: Satz in Basispunkten und letzter Tag */
  discount_bp?: number | null;
  discount_until?: string | null;
  lock_version?: number | null;
};

export type SupplierInvoiceLine = {
  id: string;
  position: number;
  description: string;
  amount_rappen: number;
  net_rappen: number;
  vat_rappen: number;
  vat_code: string | null;
  vat_rate_bp: number | null;
  expense_account_id: string | null;
  expense_account_label: string | null;
  event_id: string | null;
  project_id: string | null;
};

export type SupplierInvoicePayment = {
  id: string;
  kind: "payment" | "discount" | "write_off";
  vat_rappen: number;
  amount_rappen: number;
  paid_on: string;
  source: "manual" | "bank";
  reversed: boolean;
  is_reversal: boolean;
  note: string | null;
  created_at: string;
};

export type SupplierInvoice = {
  id: string;
  book_id: string;
  number: string | null;
  status: SupplierInvoiceStatus;
  partner_id: string;
  partner_name: string | null;
  supplier_reference: string | null;
  invoice_date: string | null;
  due_date: string | null;
  /** MWST-Datum (2260): erfasst gespeichert, im Entwurf Vorschau; shifted = Rechnungsdatum lag in einer gesperrten Periode. */
  vat_date?: string | null;
  vat_date_shifted?: boolean;
  currency: string;
  total_rappen: number;
  net_rappen: number;
  vat_rappen: number;
  paid_rappen: number;
  open_rappen: number;
  vat_breakdown: { rate_bp: number; gross_rappen: number; net_rappen: number; vat_rappen: number; vat_computed_rappen?: number }[] | null;
  vat_declared: { code: string; rate_bp: number | null; vat_rappen: number }[] | null;
  discount_bp: number | null;
  discount_until: string | null;
  skonto_today_rappen: number;
  discount_total_rappen: number;
  write_off_rappen: number;
  address_hidden: boolean;
  address_protected: boolean;
  creditor_name: string | null;
  creditor_street: string | null;
  creditor_building: string | null;
  creditor_postal_code: string | null;
  creditor_town: string | null;
  creditor_country: string | null;
  creditor_iban: string | null;
  partner_iban_differs: boolean;
  reference_type: PaymentReferenceType;
  reference: string | null;
  message: string | null;
  note: string | null;
  approved: boolean;
  needs_approval: boolean;
  can_approve: boolean;
  captured_at: string | null;
  approved_at: string | null;
  cancelled_on: string | null;
  cancel_reason: string | null;
  payment_order: { id: string; title: string; status: PaymentOrderStatus } | null;
  receipt_count: number;
  lock_version: number;
  /** Dublette (nur im Entwurf): erfasste Rechnung desselben Lieferanten, mit Erfassungstag (Schweizer Datum) */
  duplicate_of: { id: string; number: string | null; captured_on?: string | null } | null;
  lines: SupplierInvoiceLine[];
  payments: SupplierInvoicePayment[];
};

export type SupplierInvoiceListItem = {
  id: string;
  number: string | null;
  status: SupplierInvoiceStatus;
  partner_id: string;
  partner_name: string | null;
  supplier_reference: string | null;
  invoice_date: string | null;
  due_date: string | null;
  total_rappen: number;
  open_rappen: number;
  approved: boolean;
  in_payment_order: boolean;
  receipt_count: number;
};

export type SupplierInvoiceSummary = {
  open_count: number;
  open_rappen: number;
  due_week_count: number;
  due_week_rappen: number;
  overdue_count: number;
  overdue_rappen: number;
  paid_year_count: number;
  paid_year_rappen: number;
  to_approve_count: number;
};

export type SupplierInvoiceListResponse = {
  items: SupplierInvoiceListItem[];
  summary: SupplierInvoiceSummary;
  four_eyes: boolean;
  total: number;
  /** Anzahl je Reiter im Buch, ohne Suche (open, in_order, paid, draft, cancelled, all) */
  filter_counts?: Partial<Record<"open" | "in_order" | "paid" | "draft" | "cancelled" | "all", number>>;
};

export type SupplierInvoiceScanResult = {
  available: boolean;
  vendor: string | null;
  partner_id: string | null;
  partner_name: string | null;
  supplier_reference: string | null;
  invoice_date: string | null;
  due_date: string | null;
  amount_rappen: number | null;
  iban: string | null;
  reference_type: PaymentReferenceType | null;
  reference: string | null;
  message: string | null;
  from_qr: boolean;
  field_count: number;
};

export type PaymentTakeoverCheck = {
  id: string;
  discount_rappen: number;
  number: string | null;
  partner_name: string | null;
  /** Geschäftspartner (Weg «Partner ergänzen» bei fehlender IBAN/Adresse) */
  partner_id?: string | null;
  due_date: string | null;
  open_rappen: number;
  issues: string[];
};

export type PaymentTakeoverResult = { order_id: string; order_title: string; added: number; total_rappen: number };

export type SupplierInvoiceSettingsRead = {
  four_eyes: boolean;
  vat_enabled: boolean;
  vat_rates: { code: string; label: string; rate_bp: number }[];
  method: string;
  /** Gesperrt bis (Jahresabschluss bzw. «MWST abgerechnet bis», 2260). */
  locked_until?: string | null;
};

export type InputVatReport = {
  date_from: string;
  date_to: string;
  rows: { rate_bp: number; captured_vat_rappen: number; reduced_vat_rappen: number; vat_rappen: number }[];
  vat_rappen: number;
};

// ── Verrechnung und Nachkalkulation (1.19 P8) ────────────────────────────

export type ProjectChargeKind = "material" | "expense" | "flat";
export type ProjectChargeUnit = "piece" | "meter" | "kilometer" | "hour" | "day" | "flat";

/** Position von Hand am Projekt; state: open | draft (im Rechnungsentwurf) | billed. */
export type ProjectCharge = {
  id: string;
  kind: ProjectChargeKind;
  charge_date: string;
  description: string;
  quantity_hundredths: number;
  unit: ProjectChargeUnit;
  unit_rappen: number;
  amount_rappen: number;
  vat_code: string | null;
  billable: boolean;
  state: "open" | "draft" | "billed";
  invoice_id: string | null;
  invoice_number: string | null;
  lock_version: number;
};

export type ProjectBillingCandidates = {
  project_id: string;
  until: string | null;
  details_visible: boolean;
  groups: { activity_id: string; activity_name: string; rate_rappen: number; minutes: number; rounded_minutes: number; amount_rappen: number; entry_ids: string[] }[];
  entries: {
    id: string;
    work_date: string;
    activity_id: string;
    minutes: number;
    rounded_minutes: number;
    rounding_unit: number;
    person_name: string | null;
    description: string | null;
    selectable: boolean;
    reason: string | null;
    invoice_id: string | null;
  }[];
  blocked: { reason: string; entries: number; minutes: number }[];
  charges: ProjectCharge[];
  has_partner: boolean;
};

export type ProjectBillingPreview = {
  preview_hash: string;
  recipient_name: string;
  recipient_has_address: boolean;
  lines: { description: string; source: "time" | "charge" | null; quantity_hundredths: number; unit_rappen: number; amount_rappen: number; vat_code: string | null; vat_rate_bp: number | null; minutes: number | null; entries: number; income_account_id?: string | null; income_account_source?: "activity" | "billing" | "other_book" | null }[];
  net_rappen: number;
  vat_rappen: number | null;
  vat_breakdown: { rate_bp: number | null; net_rappen: number; vat_rappen: number }[] | null;
  rounding_rappen: number;
  total_rappen: number;
  minutes_recorded: number;
  minutes_billed: number;
  rounding_unit: number;
};

export type ProjectBillingSummary = {
  project_id: string;
  budget_minutes: number | null;
  minutes_recorded: number;
  minutes_waiting: number;
  minutes_open: number;
  minutes_in_draft: number;
  minutes_billed: number;
  minutes_not_billable: number;
  zero_entries: number;
  open_time_rappen: number;
  charges_open: number;
  charges_open_rappen: number;
  in_draft_rappen: number;
  billed_rappen: number;
  /** Davon aus Rechnungen, die nach der Aufbewahrungsfrist gelöscht sind (Betrag aus der Verrechnung) */
  billed_retained_rappen?: number;
  retained_lines?: number;
  activities: {
    activity_id: string;
    activity_name: string;
    minutes_recorded: number;
    minutes_waiting: number;
    minutes_open: number;
    minutes_in_draft: number;
    minutes_billed: number;
    minutes_not_billable: number;
    open_rappen: number;
    rates_rappen: number[];
  }[];
  invoices: { id: string; number: string | null; status: string; issue_date: string | null; total_rappen: number; paid_rappen: number; from_billing: boolean }[];
};
