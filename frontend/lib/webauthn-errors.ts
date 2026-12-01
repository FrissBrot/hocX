// Abbruch-Erkennung für Passkey-Zeremonien, getrennt von lib/webauthn.ts, damit Tests, die
// lib/webauthn komplett mocken, die echte Erkennung behalten.

/** Der Browser hat ohne Fehler, aber auch ohne Credential zurückgegeben (Dialog geschlossen). */
export class PasskeyCancelledError extends Error {
  constructor(message: string) {
    super(message);
    this.name = "PasskeyCancelledError";
  }
}

// NotAllowedError: Nutzer hat abgebrochen, Zeitlimit, oder der Browser verlangt eine Nutzergeste
// (Safari beim automatischen Start). AbortError: Zeremonie über ein AbortSignal beendet.
const CANCELLATION_NAMES = new Set(["NotAllowedError", "AbortError", "PasskeyCancelledError"]);

/** true, wenn die Passkey-Abfrage abgebrochen/abgelehnt wurde statt echt zu scheitern. Beim
 * automatischen Start im Login fällt die Seite dann still auf den Knopf zurück. */
export function isPasskeyCancellation(error: unknown): boolean {
  if (!error || typeof error !== "object") return false;
  const name = (error as { name?: unknown }).name;
  return typeof name === "string" && CANCELLATION_NAMES.has(name);
}
