"use client";

// Zähler der Glocke (1.11): ein gemeinsamer Stand für Glocke, Seite «Benachrichtigungen» und den
// Reiter «Mehr» auf dem Smartphone. Kein Dauer-Websocket: der Zähler wird abgefragt
// (GET /api/inbox/summary, eine indexgestützte Zählung) - im sichtbaren Tab, mit wachsendem Abstand
// solange sich nichts ändert (Backoff) und nach Fehlern länger. Fokus auf den Tab, eine
// Seitennavigation oder eine eigene Aktion (gelesen, Subjekt geöffnet) fragen sofort neu.

import { useEffect, useSyncExternalStore } from "react";

import { browserApiFetch } from "@/lib/api/client";
import { registerSessionCache } from "@/lib/session-caches";

export const POLL_BASE_MS = 60_000;
export const POLL_MAX_MS = 5 * 60_000;
export const POLL_ERROR_MAX_MS = 10 * 60_000;
// Seitenwechsel: höchstens so oft neu fragen
const NAVIGATION_STALE_MS = 30_000;

type State = { unread: number; loaded: boolean };

let state: State = { unread: 0, loaded: false };
const listeners = new Set<() => void>();
let subscribers = 0;
let timer: ReturnType<typeof setTimeout> | undefined;
let delay = POLL_BASE_MS;
let lastFetchAt = 0;
let inflight: Promise<void> | null = null;
const changeListeners = new Set<() => void>();
// Zählt beim Kontowechsel hoch: eine Antwort für das vorherige Konto setzt den Zähler nicht mehr.
let generation = 0;

function emit(next: State) {
  if (next.unread === state.unread && next.loaded === state.loaded) return;
  state = next;
  listeners.forEach((listener) => listener());
}

/** Nächster Abstand: unverändert → länger warten (bis POLL_MAX_MS), Änderung → wieder kurz. */
export function nextDelay(current: number, changed: boolean, failed: boolean): number {
  if (failed) return Math.min(Math.max(current, POLL_BASE_MS) * 2, POLL_ERROR_MAX_MS);
  if (changed) return POLL_BASE_MS;
  return Math.min(Math.round(current * 1.5), POLL_MAX_MS);
}

function schedule() {
  if (timer !== undefined) clearTimeout(timer);
  timer = undefined;
  if (subscribers === 0 || typeof document === "undefined" || document.hidden) return;
  timer = setTimeout(() => void refreshInboxCount(), delay);
}

export function refreshInboxCount(): Promise<void> {
  if (inflight) return inflight;
  lastFetchAt = Date.now();
  const requestGeneration = generation;
  inflight = browserApiFetch<{ unread: number }>("/api/inbox/summary")
    .then((summary) => {
      if (requestGeneration !== generation) return;
      const unread = Math.max(0, Number(summary?.unread ?? 0));
      const changed = state.loaded && unread !== state.unread;
      delay = nextDelay(delay, changed, false);
      emit({ unread, loaded: true });
    })
    .catch(() => {
      if (requestGeneration !== generation) return;
      delay = nextDelay(delay, false, true);
    })
    .finally(() => {
      if (requestGeneration !== generation) return;
      inflight = null;
      schedule();
    });
  return inflight;
}

/** Nach einer eigenen Änderung (gelesen, alle gelesen, Subjekt geöffnet): sofort neu zählen und
 * offene Listen (Glocke, Seite) neu laden lassen. */
export function notifyInboxChanged(unread?: number) {
  delay = POLL_BASE_MS;
  if (typeof unread === "number") emit({ unread: Math.max(0, unread), loaded: true });
  changeListeners.forEach((listener) => listener());
  void refreshInboxCount();
}

/** Eine frisch geladene Liste kennt den aktuellen Stand: Zähler der Glocke angleichen. */
export function syncInboxUnread(unread: number) {
  emit({ unread: Math.max(0, unread), loaded: true });
}

export function onInboxChanged(listener: () => void): () => void {
  changeListeners.add(listener);
  return () => {
    changeListeners.delete(listener);
  };
}

function onVisibility() {
  if (document.hidden) {
    schedule();
    return;
  }
  delay = POLL_BASE_MS;
  void refreshInboxCount();
}

function subscribe(listener: () => void) {
  listeners.add(listener);
  return () => {
    listeners.delete(listener);
  };
}

/** Anzahl ungelesener Benachrichtigungen; startet die Abfrage, solange eine Komponente sie zeigt. */
export function useInboxUnread(enabled = true): State {
  useEffect(() => {
    if (!enabled) return;
    subscribers += 1;
    if (subscribers === 1) document.addEventListener("visibilitychange", onVisibility);
    if (!state.loaded || Date.now() - lastFetchAt > NAVIGATION_STALE_MS) void refreshInboxCount();
    else schedule();
    return () => {
      subscribers -= 1;
      if (subscribers === 0) {
        document.removeEventListener("visibilitychange", onVisibility);
        if (timer !== undefined) clearTimeout(timer);
        timer = undefined;
      }
    };
  }, [enabled]);
  return useSyncExternalStore(subscribe, () => state, () => state);
}

/** Subjekt geöffnet (Detailansicht, Dialog): eigene ungelesene Benachrichtigungen dazu gelesen.
 * Serverseitig (POST, SECURITY-RULES 3.1); Fehler sind egal, es bleibt dann ungelesen. */
export function markInboxSubjectSeen(subjectType: string, subjectRef: string | null | undefined): void {
  if (!subjectRef) return;
  browserApiFetch<null>("/api/inbox/seen", {
    method: "POST",
    body: JSON.stringify({ subject_type: subjectType, subject_ref: String(subjectRef) }),
  })
    .then(() => notifyInboxChanged())
    .catch(() => {});
}

/** Für Detailansichten: beim Öffnen einmal melden. */
export function useInboxSubjectSeen(subjectType: string, subjectRef: string | null | undefined, enabled = true) {
  useEffect(() => {
    if (enabled && subjectRef) markInboxSubjectSeen(subjectType, subjectRef);
  }, [subjectType, subjectRef, enabled]);
}

/** Kontowechsel/Abmelden: Zähler des vorherigen Kontos verwerfen (Abonnenten bleiben). */
function resetInboxStoreForSession() {
  generation += 1;
  inflight = null;
  lastFetchAt = 0;
  delay = POLL_BASE_MS;
  emit({ unread: 0, loaded: false });
  // Eine noch sichtbare Glocke fragt gleich für das neue Konto
  if (subscribers > 0) void refreshInboxCount();
}

registerSessionCache(resetInboxStoreForSession);

/** Nur für Tests */
export function resetInboxStoreForTests() {
  state = { unread: 0, loaded: false };
  delay = POLL_BASE_MS;
  lastFetchAt = 0;
  inflight = null;
  subscribers = 0;
  if (timer !== undefined) clearTimeout(timer);
  timer = undefined;
}
