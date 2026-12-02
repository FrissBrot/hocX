import type { VerifySite } from "@/lib/verify";

export type AssignmentPublic = {
  public_slug: string;
  title: string;
  description: string | null;
};

export type AssignmentDetailPublic = {
  public_slug: string;
  title: string;
  description: string | null;
  allowed_file_types: string[];
  max_files_per_element: number | null;
  max_file_size_mb: number;
  /** Grenze je Video (.mp4/.m4v/.mov) in MB; 0 = keine Videos (Betriebsschalter). */
  max_video_size_mb?: number;
  tenant_name?: string | null;
  privacy_notice_url?: string | null;
};

export type ElementPublic = {
  element_ref: string;
  label: string;
  window_start: string | null;
  window_end: string | null;
  uploaded_count: number;
};

// Deliberately not shared with frontend/lib/api/server.ts's backendFetch: this is a
// separately deployed Next.js app (own package.json/Dockerfile, see audit finding
// E-Niedrig-4) with genuinely simpler requirements - these are unauthenticated public
// endpoints, so there's no session cookie to forward and no login-loop retry logic
// needed (see backendFetch's own comment for why that retry exists there). Pulling both
// into a shared package would need a monorepo workspace for two intentionally isolated
// services; not worth it for ~6 lines that differ in what they actually need to do.
// Voruebergehende Stoerung (Backend-Fehler, Rate-Limit, Timeout) statt "Link existiert nicht":
// geworfen, damit app/error.tsx "kurzzeitige Stoerung - erneut versuchen" zeigt. Frueher wurde
// jeder Nicht-OK-Status zu notFound(), Teilnehmende hielten gueltige Links fuer abgelaufen
// (Audit MAIN-FE-012). Netzwerkfehler (fetch wirft) landen ebenfalls dort.
export class AbgabeboxUnavailableError extends Error {
  constructor(public readonly status: number) {
    super(`Abgabebox-Backend voruebergehend nicht verfuegbar (HTTP ${status})`); // i18n-ok: nur Server-Log, error.tsx zeigt eigenen Text
  }
}

function isTransientStatus(status: number): boolean {
  return status >= 500 || status === 429 || status === 408;
}

// Abgabebox für den Verein abgeschaltet (Backend 403 FEATURE_DISABLED). Die Unterseiten zeigen
// dann denselben Hinweis wie die Abgabenliste statt «Seite nicht gefunden» - direkt geteilte
// Links auf eine Abgabe oder ein Dokument sind der Normalfall.
export class AbgabeboxFeatureDisabledError extends Error {
  constructor() {
    super("Abgabebox fuer diesen Verein deaktiviert (HTTP 403)"); // i18n-ok: nur intern, Seite zeigt eigenen Text
  }
}

async function fetchJson<T>(url: string): Promise<T | null> {
  const response = await fetch(url, { cache: "no-store" });
  if (response.status === 403) {
    throw new AbgabeboxFeatureDisabledError();
  }
  if (isTransientStatus(response.status)) {
    throw new AbgabeboxUnavailableError(response.status);
  }
  if (!response.ok) {
    return null;
  }
  return (await response.json()) as T;
}

// Ergebnis der Link-Aufloesung, das zwischen "Link existiert nicht" (echtes 404 - falscher/
// abgelaufener Link) und "Abgabebox fuer diesen Mandanten nicht gebucht" (403 - Feature-Gating,
// 0085_plan_pricing) unterscheidet, statt wie fetchJson beides auf null zu kollabieren. Nur an
// diesem einen Einstiegspunkt gebraucht: jeder externe Teilnehmer landet zuerst hier.
export type LinkResolution<T> =
  | { status: "ok"; data: T }
  | { status: "not_found" }
  | { status: "feature_disabled" };

async function fetchLinkResolution<T>(url: string): Promise<LinkResolution<T>> {
  const response = await fetch(url, { cache: "no-store" });
  if (response.status === 403) {
    return { status: "feature_disabled" };
  }
  if (isTransientStatus(response.status)) {
    throw new AbgabeboxUnavailableError(response.status);
  }
  if (!response.ok) {
    return { status: "not_found" };
  }
  return { status: "ok", data: (await response.json()) as T };
}

// Server-side (SSR) Aufrufe laufen ueber das interne Docker-Netzwerk, analog zu
// INTERNAL_API_URL im Haupt-hocX-Frontend.
const internalBase = process.env.INTERNAL_ABGABEBOX_API_URL ?? "http://abgabebox-backend:8000";

export function listAssignments(linkToken: string) {
  return fetchLinkResolution<AssignmentPublic[]>(`${internalBase}/api/public/${encodeURIComponent(linkToken)}/assignments`);
}

export function getAssignmentDetail(linkToken: string, assignmentSlug: string) {
  return fetchJson<AssignmentDetailPublic>(
    `${internalBase}/api/public/${encodeURIComponent(linkToken)}/assignments/${encodeURIComponent(assignmentSlug)}`
  );
}

export function listElements(linkToken: string, assignmentSlug: string) {
  return fetchJson<ElementPublic[]>(
    `${internalBase}/api/public/${encodeURIComponent(linkToken)}/assignments/${encodeURIComponent(assignmentSlug)}/elements`
  );
}

// Browser-seitig (Upload-Formular) wird immer same-origin (relativer Pfad) angesprochen, damit
// das auf jeder Domain (Standard- oder Mandanten-Custom-Domain) automatisch korrekt aufgeloest wird.
export function publicApiUrl(path: string): string {
  return path;
}

// Kopf der Prüfseite (SSR): Mandant hinter der Prüf-Domain, über die die Seite aufgerufen wurde.
// Fehler sind kein Grund, die Prüfung zu blockieren - die Seite fällt dann auf die zentrale
// Darstellung zurück (null).
export async function getVerifySite(host: string): Promise<VerifySite | null> {
  try {
    const response = await fetch(`${internalBase}/api/public/verify/site?domain=${encodeURIComponent(host)}`, { cache: "no-store" });
    return response.ok ? ((await response.json()) as VerifySite) : null;
  } catch {
    return null;
  }
}
