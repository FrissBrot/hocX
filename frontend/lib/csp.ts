/**
 * Content-Security-Policy mit Nonce (Audit MAIN-FE-013): proxy.ts erzeugt pro Request eine
 * Nonce, setzt diesen Header auf Request (Next liest daraus die Nonce für seine eigenen Skripte)
 * und Antwort; app/layout.tsx versieht seine zwei Inline-Skripte damit. 'strict-dynamic' lässt
 * von dort nachgeladene Chunks zu, ein eingeschleustes Inline-Skript ohne Nonce läuft nicht.
 * Styles bleiben 'unsafe-inline' (React-style-Attribute, keine Skriptausführung).
 */
import { CLAUDE_CONSENT_ROUTE } from "@/lib/claude-access/paths";

export const NONCE_HEADER = "x-nonce";

export function createNonce(): string {
  const bytes = new Uint8Array(16);
  crypto.getRandomValues(bytes);
  return btoa(String.fromCharCode(...bytes));
}

/**
 * Einzige Seite mit gelockerter CSP: der Google Picker des Datei-Imports (Google Drive mit drive.file).
 * Er lädt den API-Loader von apis.google.com (per Nonce-Skript, danach über 'strict-dynamic' - die
 * Host-Einträge in script-src ignorieren CSP3-Browser deshalb, sie bleiben nur für ältere Browser),
 * zeigt die Auswahl in einem iframe von docs.google.com und lädt Vorschaubilder.
 *
 * Seit 1.6 (Security-Review N3) gilt die Lockerung nur auf der **eigenen Origin**
 * CLOUD_IMPORT_PICKER_DOMAIN und nur für diesen Pfad (proxy.ts): dort gibt es keine hocX-Sitzung,
 * nachgeladener Fremdcode kann also nichts im Namen der angemeldeten Person tun. Auf der App-Origin
 * gibt es die Seite nicht.
 */
export const GOOGLE_PICKER_PATH = "/google-picker";

const GOOGLE_PICKER_SOURCES = {
  script: ["https://apis.google.com"],
  frame: ["https://docs.google.com", "https://drive.google.com"],
  connect: ["https://apis.google.com", "https://www.googleapis.com", "https://content.googleapis.com"],
  // Vorschaubilder/Symbole des Pickers - nur Googles Bild-Hosts, nicht ganz *.googleusercontent.com
  img: [
    "https://lh3.googleusercontent.com",
    "https://lh4.googleusercontent.com",
    "https://lh5.googleusercontent.com",
    "https://lh6.googleusercontent.com",
    "https://drive-thirdparty.googleusercontent.com",
    "https://ssl.gstatic.com",
    "https://www.gstatic.com",
  ],
};

export type CspVariant = "default" | "google-picker" | "claudeConsent";

/**
 * Gelockerte Variante nur auf der Picker-Origin (Host ohne Port) und nur für die Picker-Seite.
 * `claudeConsent`: nur die Zustimmungsseite /claude-connect auf der App-Origin, und nur, wenn ein
 * Connector-Host konfiguriert ist (`claudeConsentFormActions` nicht leer).
 */
export function cspVariantFor(
  host: string | undefined,
  pathname: string,
  pickerHost: string | undefined,
  claudeConsentConfigured = false,
): CspVariant {
  if (!!pickerHost && host === pickerHost) return pathname === GOOGLE_PICKER_PATH ? "google-picker" : "default";
  return claudeConsentConfigured && pathname === CLAUDE_CONSENT_ROUTE ? "claudeConsent" : "default";
}

// Hostname (Kleinbuchstaben, mindestens ein Punkt) mit optionalem Port - nichts, was die CSP
// aufbrechen könnte (Leerzeichen, «;», «*», Schema, Pfad).
const CSP_HOST = /^[a-z0-9]([a-z0-9-]{0,61}[a-z0-9])?(\.[a-z0-9]([a-z0-9-]{0,61}[a-z0-9])?)+(:[0-9]{1,5})?$/;

/**
 * Zusätzliche `form-action`-Quellen der Zustimmungsseite «Claude verbinden» (API-Vertrag Abschnitt 3):
 * der Rücksprung ist ein Formular-POST an https://<CLAUDE_CONNECTOR_DOMAIN>/oauth/authorize/complete,
 * der Connector antwortet mit 303 an die Redirect-URI des Clients. Chromium und Firefox prüfen
 * `form-action` auch für diese Weiterleitung, deshalb kommen die Origins der fest konfigurierten
 * Redirect-URIs (CLAUDE_ALLOWED_REDIRECT_URIS, dieselbe Liste wie im Connector) dazu. Nur https,
 * nur exakte Origins, kein Wildcard. Ohne Connector-Domain: keine Lockerung (leere Liste).
 */
export function claudeConsentFormActions(connectorDomain: string | undefined, redirectUris: string | undefined): string[] {
  const host = (connectorDomain ?? "").trim().toLowerCase();
  if (!CSP_HOST.test(host)) return [];
  const sources = [`https://${host}`];
  for (const raw of (redirectUris ?? "").split(",")) {
    try {
      const url = new URL(raw.trim());
      if (url.protocol !== "https:" || url.username || url.password || !CSP_HOST.test(url.host)) continue;
      if (!sources.includes(url.origin)) sources.push(url.origin);
    } catch {
      // ungültiger Eintrag: weglassen
    }
  }
  return sources;
}

/** Host der Picker-Origin aus CLOUD_IMPORT_PICKER_DOMAIN (ohne Port; im E2E-Stack mit Port gesetzt). */
export function pickerHostFrom(value: string | undefined): string | undefined {
  const host = (value ?? "").trim().toLowerCase().split(":")[0];
  return host || undefined;
}

export function contentSecurityPolicy(
  nonce: string,
  isDevelopment = process.env.NODE_ENV !== "production",
  variant: CspVariant = "default",
  claudeFormActions: readonly string[] = [],
): string {
  const picker = variant === "google-picker";
  const extra = (sources: string[]) => (picker ? ` ${sources.join(" ")}` : "");
  const scriptSrc = ["'self'", `'nonce-${nonce}'`, "'strict-dynamic'", isDevelopment && "'unsafe-eval'"]
    .filter(Boolean)
    .join(" ");
  return [
    "default-src 'self'",
    `script-src ${scriptSrc}${extra(GOOGLE_PICKER_SOURCES.script)}`,
    "style-src 'self' 'unsafe-inline'",
    `img-src 'self' data: blob:${extra(GOOGLE_PICKER_SOURCES.img)}`,
    "font-src 'self'",
    `connect-src 'self'${extra(GOOGLE_PICKER_SOURCES.connect)}`,
    "object-src 'none'",
    picker ? `frame-src ${GOOGLE_PICKER_SOURCES.frame.join(" ")}` : "frame-src 'none'",
    "frame-ancestors 'none'",
    "base-uri 'self'",
    variant === "claudeConsent" && claudeFormActions.length > 0 ? `form-action 'self' ${claudeFormActions.join(" ")}` : "form-action 'self'",
  ].join("; ");
}
