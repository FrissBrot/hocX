import generated from "./security-claims.generated.json";

// Aussagen der Sicherheitsseite (/security) mit Belegen. Quelle: website/content/security-claims.json,
// geprüft und erzeugt von scripts/check-security-claims.py (CI) - nie Aussagen fest in die Seite
// schreiben. Hier nur Zugriff und Auswahl der Sprache.

export type ClaimStatus = "vorhanden" | "geplant" | "betrieb" | "grenze";
export type Localized = Record<string, string>;
export type ClaimEvidence = { type: "code" | "test" | "runbook" | "config" | "register"; path: string; label: string; anchor?: string; line?: number | null };
export type SecurityClaim = {
  id: string;
  section: string;
  slot: string;
  status: ClaimStatus;
  group?: string;
  label?: Localized;
  title?: Localized;
  text: Localized;
  outcome?: Localized;
  tone?: "stop" | "ok" | "info";
  values?: Record<string, number>;
  planned_version?: string;
  evidence: ClaimEvidence[];
};
export type SecurityResource = { id: string; repo_path?: string; page?: string; anchor?: string; title: Localized; text: Localized };
export type SecurityClaims = {
  version: string;
  reviewed_at: string;
  /** Commit des Image-Baus (nur im gebauten Image, scripts/check-security-claims.py --release-ref). */
  source_ref?: string;
  repository_url: string;
  report_url: string;
  register: Record<"umgesetzt" | "teilweise" | "geplant" | "akzeptiert" | "offen" | "total", number>;
  repository: { path: string; is_dir: boolean; text: Localized }[];
  resources: SecurityResource[];
  claims: SecurityClaim[];
};

export const SECURITY_CLAIMS = generated as SecurityClaims;

/** Text in der UI-Sprache, sonst Deutsch (der Checker verlangt alle Sprachen, das ist nur ein Netz). */
export function pick(value: Localized | undefined, locale: string): string {
  if (!value) return "";
  return value[locale] ?? value.de ?? "";
}

export function claimsFor(data: SecurityClaims, section: string, slot: string, group?: string): SecurityClaim[] {
  return data.claims.filter((claim) => claim.section === section && claim.slot === slot && (group === undefined || claim.group === group));
}

export type SourceRef = { ref: string; exact: boolean };

/**
 * Stand, auf den die Belege verlinken (Plan 1.14 D): das Release-Tag der laufenden Version (zeigt auf
 * den Commit, aus dem das Image gebaut ist), sonst der Build-Commit, sonst der Hauptzweig. Nur bei
 * einem festen Stand («exact») passen die Zeilennummern; auf dem Hauptzweig wird die Datei verlinkt.
 */
export function sourceRef(data: SecurityClaims, runtimeVersion: string | null | undefined): SourceRef {
  const release = /^v?(\d+\.\d+\.\d+)$/.exec((runtimeVersion ?? "").trim());
  if (release && data.source_ref) return { ref: `v${release[1]}`, exact: true };
  if (data.source_ref) return { ref: data.source_ref, exact: true };
  return { ref: "main", exact: false };
}

/** Link auf eine Datei im öffentlichen Repository, mit Zeile nur bei festem Stand. */
export function repositoryHref(
  data: SecurityClaims,
  path: string,
  options: { dir?: boolean; anchor?: string; line?: number | null; source?: SourceRef } = {},
): string {
  if (!path) return data.repository_url;
  const source = options.source ?? { ref: "main", exact: false };
  const anchor = options.anchor ? `#${options.anchor}` : source.exact && options.line ? `#L${options.line}` : "";
  return `${data.repository_url}/${options.dir ? "tree" : "blob"}/${encodeURIComponent(source.ref)}/${path}${anchor}`;
}

/** Belege eines Abschnitts, je Datei einmal (Reihenfolge wie in den Aussagen). */
export function sectionEvidence(data: SecurityClaims, section: string): ClaimEvidence[] {
  const seen = new Set<string>();
  const result: ClaimEvidence[] = [];
  for (const claim of data.claims) {
    if (claim.section !== section) continue;
    for (const item of claim.evidence) {
      const key = `${item.type}:${item.path}:${item.label}`;
      if (seen.has(key)) continue;
      seen.add(key);
      result.push(item);
    }
  }
  return result;
}
