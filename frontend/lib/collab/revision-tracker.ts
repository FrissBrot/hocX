/**
 * Revision des Protokolls im Client (Collaboration 1.7, Collaboration-Audit F-03).
 *
 * Der Server zählt jede bestätigte Änderung eines Protokolls lückenlos hoch (protocol_revision) und
 * verteilt sie mit dieser Revision. Der Client merkt sich die zuletzt lückenlos gesehene Revision
 * (`known`). Fehlt eine, ist ein Ereignis verloren gegangen (Verbindung kurz weg, Redis neu
 * gestartet, Schreibweg ohne Ereignis): nach einer kurzen Wartezeit (das Ereignis kann noch
 * unterwegs sein) lädt der Editor den Stand per REST nach (`onResync`).
 *
 * Quellen:
 * - Ereignisse mit `revision` (field_update, agenda_changed, status_changed ...)
 * - `snapshot` beim (Wieder-)Verbinden: höhere Revision = während der Trennung verpasst -> sofort
 * - `revision` alle 30 s vom Server: höher als bekannt -> nach der Wartezeit
 */

export type ResyncReason = "snapshot" | "gap" | "server_revision" | "behind_after_resync" | "regression";

export type RevisionTracker = {
  /** Ereignis mit Revision; false = veraltet für diesen Schlüssel (nicht anwenden). */
  observeEvent: (revision: number | undefined, key?: string) => boolean;
  observeSnapshot: (revision: number | undefined) => void;
  observeServerRevision: (revision: number | undefined) => void;
  /** Nachladen beginnt (Ereignisse ab jetzt könnten vom geladenen Stand überschrieben werden). */
  beginResync: () => void;
  /** Nach dem Nachladen: Stand entspricht mindestens `revision`. */
  markSynced: (revision: number) => void;
  known: () => number | null;
  dispose: () => void;
};

type Timers = {
  setTimeout: (callback: () => void, ms: number) => unknown;
  clearTimeout: (handle: unknown) => void;
};

const defaultTimers: Timers = {
  setTimeout: (callback, ms) => globalThis.setTimeout(callback, ms),
  clearTimeout: (handle) => globalThis.clearTimeout(handle as ReturnType<typeof setTimeout>),
};

export const REVISION_GAP_WAIT_MS = 2500;

export function createRevisionTracker(options: {
  initial: number | null;
  onResync: (reason: ResyncReason) => void;
  gapMs?: number;
  timers?: Timers;
}): RevisionTracker {
  const gapMs = options.gapMs ?? REVISION_GAP_WAIT_MS;
  const timers = options.timers ?? defaultTimers;
  let known: number | null = options.initial;
  // Höchste vom Server genannte bzw. gesehene Revision
  let target: number | null = options.initial;
  const pending = new Set<number>();
  const lastByKey = new Map<string, number>();
  let gapTimer: unknown = null;
  let gapReason: ResyncReason = "gap";
  // Höchste Ereignis-Revision, die während eines Nachladens angewendet wurde (null = kein Nachladen)
  let seenDuringResync: number | null = null;

  function clearGap() {
    if (gapTimer !== null) timers.clearTimeout(gapTimer);
    gapTimer = null;
  }

  function behind(): boolean {
    return known !== null && target !== null && target > known;
  }

  function advance() {
    if (known === null) return;
    while (pending.has(known + 1)) {
      known += 1;
      pending.delete(known);
    }
    for (const revision of Array.from(pending)) {
      if (revision <= known) pending.delete(revision);
    }
    if (!behind()) clearGap();
  }

  function scheduleGap(reason: ResyncReason) {
    if (gapTimer !== null) return;
    gapReason = reason;
    gapTimer = timers.setTimeout(() => {
      gapTimer = null;
      if (behind()) options.onResync(gapReason);
    }, gapMs);
  }

  function raiseTarget(revision: number) {
    target = target === null ? revision : Math.max(target, revision);
  }

  return {
    observeEvent(revision, key) {
      if (typeof revision !== "number") return true;
      if (key) {
        const last = lastByKey.get(key);
        if (last !== undefined && last >= revision) return false;
        lastByKey.set(key, revision);
      }
      raiseTarget(revision);
      if (seenDuringResync !== null) seenDuringResync = Math.max(seenDuringResync, revision);
      if (known === null) {
        known = revision;
        return true;
      }
      if (revision > known) pending.add(revision);
      advance();
      if (behind()) scheduleGap("gap");
      return true;
    },
    observeSnapshot(revision) {
      if (typeof revision !== "number") return;
      if (known === null) {
        known = revision;
        target = Math.max(target ?? revision, revision);
        return;
      }
      if (revision < known) {
        // Revision rückwärts (Datenbank wiederhergestellt): alles neu laden
        options.onResync("regression");
        return;
      }
      raiseTarget(revision);
      advance();
      // Während der Trennung verpasst: sofort nachladen
      if (behind()) {
        clearGap();
        options.onResync("snapshot");
      }
    },
    observeServerRevision(revision) {
      if (typeof revision !== "number") return;
      if (known === null) {
        known = revision;
        target = revision;
        return;
      }
      if (revision < known) {
        options.onResync("regression");
        return;
      }
      raiseTarget(revision);
      advance();
      if (behind()) scheduleGap("server_revision");
    },
    beginResync() {
      seenDuringResync = 0;
    },
    markSynced(revision) {
      const seen = seenDuringResync;
      seenDuringResync = null;
      known = known === null ? revision : Math.max(known, revision);
      raiseTarget(revision);
      advance();
      // Ein Ereignis, das während des Nachladens kam, ist evtl. neuer als der geladene Stand und
      // wurde von ihm überschrieben: noch einmal nachladen (konvergiert, sobald niemand schreibt).
      if (seen !== null && seen > revision) {
        clearGap();
        gapTimer = timers.setTimeout(() => {
          gapTimer = null;
          options.onResync("behind_after_resync");
        }, gapMs);
        return;
      }
      if (behind()) scheduleGap("gap");
    },
    known: () => known,
    dispose: clearGap,
  };
}
