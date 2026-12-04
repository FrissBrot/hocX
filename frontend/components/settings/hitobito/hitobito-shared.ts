// Gemeinsame Typen und Konstanten der hitobito-Anbindung (Mitglieder aus MiData, Jubla, Cevi; hocX 1.11,
// backend routes/hitobito_sources.py). Der Service-Token lebt nur im Zustand des Dialogs und wird nach
// dem Verbinden bzw. beim Schliessen verworfen; das Backend gibt ihn nie zurück.

import { ApiError } from "@/lib/api/client";

import type { ExternalConnection } from "../external-sources-shared";

export const HITOBITO_PROVIDER = "hitobito";

export type HitobitoInstance = { host: string; key: string; profile: string; known: boolean };
export type HitobitoInstances = {
  enabled: boolean;
  token_storage_available: boolean;
  instances: HitobitoInstance[];
  default_interval_minutes: number;
  min_interval_minutes: number;
  max_interval_minutes: number;
};

export type HitobitoLayer = { id: string; name: string; type: string; role_count: number };
export type HitobitoGroup = {
  id: string; name: string; type: string; parent_id: string | null; kind: "layer" | "child" | "simple" | "alumni";
  selectable: boolean; default_on: boolean;
};
export type HitobitoRoleType = { type: string; label: string; group_type: string; category: string; selectable: boolean; default_on: boolean };
export type HitobitoOptions = {
  instance: string; profile: string; layers: HitobitoLayer[]; layer_group_id: string | null; groups: HitobitoGroup[];
  role_types: HitobitoRoleType[]; warnings: string[];
};

export type HitobitoCandidate = { id: string; display_name: string; has_login: boolean };
export type MatchLevel = "sure" | "suggestion" | "ambiguous" | "new";
export type HitobitoPreviewPerson = {
  external_id: string; first_name: string | null; last_name: string | null; email: string | null; level: MatchLevel;
  shared_email: boolean; candidates: HitobitoCandidate[]; roles: string[];
};
export type HitobitoPreview = { layer_name: string; people: HitobitoPreviewPerson[]; only_in_hocx: number; warnings: string[] };

export type DecisionAction = "link" | "create" | "ignore" | "later";
export type Decision = { action: DecisionAction; participant_id: string | null };

export type HitobitoSyncResult = {
  connection: ExternalConnection; created: number; updated: number; deleted: number; unchanged: number; kept: number;
  linked: number; exited: number; pending: number; conflicts: number; errors: number;
};

export type ConflictKind = "field" | "exit" | "return" | "email_login" | "match";
export type PersonRef = { id: string; display_name: string; has_login: boolean };
export type HitobitoConflict = {
  id: string; kind: ConflictKind; field: string; person: PersonRef | null; external_name: string | null;
  hocx_value: string | null; external_value: string | null; shared_email: boolean; candidate: PersonRef | null; created_at: string;
};
export type HitobitoConflictPage = { items: HitobitoConflict[]; total: number };
// «keep» (hocX behalten) gibt es seit der Datenhoheit 1.12 nicht mehr
export type ResolveAction = "take" | "unlink" | "link" | "create" | "ignore";

/** Verknüpfte bzw. ignorierte hitobito-Person (1.12); bei «ignored» ist person das bisherige Mitglied. */
export type HitobitoPersonLink = {
  id: string; state: "linked" | "ignored"; external_id: string; person: PersonRef | null; url: string | null; updated_at: string;
  /** 1.13 «Fehlen im letzten Abruf» (state=missing) */
  last_seen_on?: string | null; missing_runs?: number | null;
  exit_status?: "next_sync" | "confirmation" | "paused" | null; exit_expected_at?: string | null;
};
export type HitobitoPersonLinkPage = { items: HitobitoPersonLink[]; total: number };
export type HitobitoLinkAction = "unlink" | "link" | "reevaluate";
export type ResolveResult = { resolved: number; failed: number; codes: string[]; connection: ExternalConnection };

/** Kategorien der Rollentypen in Anzeigereihenfolge; «never»-Kategorien sind nie wählbar. */
export const CATEGORY_ORDER = ["leaders", "children", "members", "other", "external", "escort", "passive", "alumni", "address", "never"];
export const NEVER_CATEGORIES = new Set(["alumni", "address", "never"]);
export const INTERVAL_HOURS = [6, 12, 24];
export const HITOBITO_TIMEOUT_MS = 90_000;

// Fehlercodes mit eigenem Text (hitobito.errors.<code>), Vorrang vor den allgemeinen Texten.
export const HITOBITO_ERRORS = new Set([
  "access_denied", "already_linked", "bad_request", "bad_response", "consent_required", "creator_no_permission", "creator_removed",
  "dpa_required", "duplicate_link", "email_login_manual", "email_not_configured", "host_not_allowed", "instance_changed", "instance_not_allowed", "instance_outdated", "internal", "invalid_action",
  "invalid_config", "invalid_groups", "invalid_layer", "invalid_role_types", "invalid_selection", "invalid_token", "invalid_value",
  "name_required", "network", "no_layers", "not_found", "nothing_selected", "participant_required", "provider_disabled", "secret_storage_unavailable",
  "scope_missing", "scope_missing_groups", "server_error", "sync_running", "throttled", "token_missing", "token_rejected", "token_rejected_paused", "token_required",
  "too_many_connections", "too_many_groups", "too_many_people",
]);

/** Übersetzungsschlüssel (``errors.<key>``) zu einem Fehler, sonst null. Ohne Backend-Code: Zeitüberschreitung
 * des Browsers bzw. 503 (Wartungsseite/Überlast von hocX selbst) bekommen eine eigene Meldung. */
export function hitobitoErrorKey(error: unknown): string | null {
  const code = errorCode(error);
  if (code && HITOBITO_ERRORS.has(code)) return code;
  if (!(error instanceof ApiError)) return null;
  if (error.kind === "timeout") return "timeout";
  if (error.status === 503) return "service_unavailable";
  return null;
}

export function errorCode(error: unknown): string | null {
  if (!(error instanceof ApiError)) return null;
  const detail = error.detail as { code?: unknown } | undefined;
  return detail && typeof detail.code === "string" ? detail.code : null;
}

/** Tiefe einer Gruppe im Baum (über parent_id), für die Einrückung. */
export function groupDepth(groups: HitobitoGroup[], group: HitobitoGroup): number {
  const byId = new Map(groups.map((entry) => [entry.id, entry]));
  let depth = 0;
  let current = group.parent_id ? byId.get(group.parent_id) : undefined;
  while (current && depth < 6) {
    depth += 1;
    current = current.parent_id ? byId.get(current.parent_id) : undefined;
  }
  return depth;
}

/** Gruppen in Baumreihenfolge (Eltern vor Kindern, Geschwister nach Name). */
export function groupTree(groups: HitobitoGroup[]): HitobitoGroup[] {
  const ids = new Set(groups.map((group) => group.id));
  const children = new Map<string | null, HitobitoGroup[]>();
  for (const group of groups) {
    const parent = group.parent_id && ids.has(group.parent_id) ? group.parent_id : null;
    children.set(parent, [...(children.get(parent) ?? []), group]);
  }
  const result: HitobitoGroup[] = [];
  const walk = (parent: string | null, depth: number) => {
    if (depth > 6) return;
    for (const group of (children.get(parent) ?? []).sort((a, b) => a.name.localeCompare(b.name))) {
      result.push(group);
      walk(group.id, depth + 1);
    }
  };
  walk(null, 0);
  return result;
}

export function defaultDecision(person: HitobitoPreviewPerson): Decision {
  if (person.level === "sure" && person.candidates[0]) return { action: "link", participant_id: person.candidates[0].id };
  if (person.level === "new") return { action: "create", participant_id: null };
  // Vorschläge (z. B. Geschwister mit Eltern-E-Mail) nie automatisch verknüpfen
  return { action: "later", participant_id: null };
}
