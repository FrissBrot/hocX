// Rücksprung auf die Zustimmungsseite nach dem Login (API-Vertrag Abschnitt 3: «bestehender Login
// inkl. MFA, Rücksprung auf dieselbe URL mit Fragment»).
//
// Die Anfrage-ID kommt im URL-Fragment (#request=<id>) und erreicht keinen Server. Ohne Sitzung
// merkt sich die Zustimmungsseite die ID im sessionStorage (nur dieser Tab, 10 Minuten wie die
// Anfrage selbst) und schickt auf /login; nach dem Login fragt die Login-Seite hier nach dem Ziel.
// Das Ziel wird aus fester Route + geprüfter ID gebaut, nie aus gespeichertem Text (kein offener
// Redirect).

import { CLAUDE_CONSENT_ROUTE } from "@/lib/claude-access/paths";

const STORAGE_KEY = "hocx.claudeConsentReturn";
const MAX_AGE_MS = 10 * 60 * 1000;
const REQUEST_ID = /^[A-Za-z0-9_-]{8,200}$/;

export function isConsentRequestId(value: string | null | undefined): value is string {
  return typeof value === "string" && REQUEST_ID.test(value);
}

/** Anfrage-ID aus einem Fragment wie «#request=abc» (sonst null). */
export function consentRequestFromHash(hash: string): string | null {
  const value = new URLSearchParams(hash.startsWith("#") ? hash.slice(1) : hash).get("request");
  return isConsentRequestId(value) ? value : null;
}

export function consentPath(requestId: string): string {
  return `${CLAUDE_CONSENT_ROUTE}#request=${encodeURIComponent(requestId)}`;
}

export function rememberConsentReturn(requestId: string, now: number = Date.now()): void {
  if (!isConsentRequestId(requestId)) return;
  try {
    window.sessionStorage.setItem(STORAGE_KEY, JSON.stringify({ id: requestId, at: now }));
  } catch {
    // Kein sessionStorage (privater Modus): nach dem Login muss die Person in Claude neu starten
  }
}

/** Gemerktes Ziel holen und löschen (einmalig); abgelaufen oder ungültig: null. */
export function takeConsentReturn(now: number = Date.now()): string | null {
  try {
    const raw = window.sessionStorage.getItem(STORAGE_KEY);
    if (!raw) return null;
    window.sessionStorage.removeItem(STORAGE_KEY);
    const parsed = JSON.parse(raw) as { id?: unknown; at?: unknown };
    if (typeof parsed.at !== "number" || now - parsed.at > MAX_AGE_MS || now < parsed.at) return null;
    return isConsentRequestId(typeof parsed.id === "string" ? parsed.id : null) ? consentPath(parsed.id as string) : null;
  } catch {
    return null;
  }
}
