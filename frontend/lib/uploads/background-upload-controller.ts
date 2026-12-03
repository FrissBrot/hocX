// Galerie-Upload im Hintergrund (1.12): ein Controller je Browser-Tab (Modulzustand, ohne React).
// Jede Seite rendert ihr eigenes <AppShell>; ein Seitenwechsel zwischen Bereichen baut den Shell
// samt Providern neu auf. Übertragung, eigene Aufträge, Verarbeitung (Polling) und noch nicht
// angezeigte Meldungen leben deshalb hier und überdauern das; der BackgroundUploadProvider zeigt
// sie nur an (Meldungen holt er beim Einhängen ab).

import { browserApiFetch } from "@/lib/api/client";
import { createGalleryTransferStore, isTransferRunning, type GalleryUploadSession, type TransferEndInfo, type TransferOutcome } from "@/lib/uploads/gallery-transfer-store";
import { resultsFromLegacyJob } from "@/lib/utils/upload-results";
import type { GalleryUploadJob, GalleryUploadJobDetail, UploadFileResult } from "@/types/api";

const POLL_INTERVAL_MS = 3000;

export type BackgroundNotice =
  | { kind: "queued" }
  | { kind: "cancelled"; done: number; total: number }
  | { kind: "failed" }
  | { kind: "summary"; results: UploadFileResult[]; uploadJobId: string | null }
  | { kind: "hints"; job: GalleryUploadJobDetail };

export type BackgroundUploadEvent =
  | { type: "queued"; jobId: string }
  | { type: "summary"; results: UploadFileResult[] }
  | { type: "open-dialog" }
  | { type: "show-results"; results: UploadFileResult[] };

type Session = { pending: Set<string>; results: UploadFileResult[]; closed: boolean; uploadJobId: string | null };

export function createBackgroundUploadController(options: { pollIntervalMs?: number } = {}) {
  const pollInterval = options.pollIntervalMs ?? POLL_INTERVAL_MS;
  const store = createGalleryTransferStore();
  const ownJobs = new Set<string>();
  // Eingereiht, Ergebnis noch nicht abgeholt (über Sitzungen hinweg).
  const pendingJobs = new Set<string>();
  let session: Session | null = null;
  let processing: GalleryUploadJob[] = [];
  let notices: BackgroundNotice[] = [];
  let openRequested = false;
  let pollTimer: ReturnType<typeof setTimeout> | null = null;
  let polling = false;
  let generation = 0;
  const listeners = new Set<() => void>();
  const eventListeners = new Set<(event: BackgroundUploadEvent) => void>();

  function changed() {
    listeners.forEach((listener) => listener());
  }

  function notify(notice: BackgroundNotice) {
    notices = [...notices, notice];
    changed();
  }

  function emit(event: BackgroundUploadEvent) {
    eventListeners.forEach((listener) => listener(event));
  }

  function finishSession(current: Session) {
    session = null;
    if (current.results.length === 0) return;
    emit({ type: "summary", results: current.results });
    notify({ kind: "summary", results: current.results, uploadJobId: current.uploadJobId });
  }

  function recordJob(job: GalleryUploadJobDetail) {
    if (!ownJobs.has(job.id)) return;
    pendingJobs.delete(job.id);
    notify({ kind: "hints", job });
    const results = job.file_results?.length ? job.file_results : resultsFromLegacyJob(job.imported_items.map((item) => item.original_name), job.errors);
    if (session && session.pending.has(job.id)) {
      session.pending.delete(job.id);
      session.results.push(...results);
      if (session.closed && session.pending.size === 0) finishSession(session);
      return;
    }
    notify({ kind: "summary", results, uploadJobId: job.upload_job_id ?? null });
  }

  // Nur solange eigene Aufträge offen sind; meldet jeden genau einmal (wie gallery-upload-progress.tsx).
  async function poll(currentGeneration: number) {
    pollTimer = null;
    if (pendingJobs.size === 0 || currentGeneration !== generation) {
      polling = false;
      return;
    }
    polling = true;
    try {
      const active = (await browserApiFetch<GalleryUploadJob[]>("/api/files/gallery-upload-jobs")) ?? [];
      if (currentGeneration !== generation) return;
      const activeIds = new Set(active.map((job) => job.id));
      processing = active.filter((job) => ownJobs.has(job.id));
      changed();
      for (const id of [...pendingJobs]) {
        if (activeIds.has(id)) continue;
        try {
          const detail = await browserApiFetch<GalleryUploadJobDetail>(`/api/files/gallery-upload-jobs/${encodeURIComponent(id)}`);
          if (currentGeneration !== generation) return;
          if (detail) recordJob(detail);
          else pendingJobs.delete(id);
        } catch {
          // Vorübergehend: im nächsten Durchgang erneut.
        }
      }
    } catch {
      // Vorübergehend: im nächsten Durchgang erneut.
    }
    if (currentGeneration !== generation) return;
    if (pendingJobs.size > 0) {
      pollTimer = setTimeout(() => void poll(currentGeneration), pollInterval);
    } else {
      polling = false;
      if (processing.length) {
        processing = [];
        changed();
      }
    }
  }

  function ensurePolling() {
    if (polling || pollTimer) return;
    polling = true;
    pollTimer = setTimeout(() => void poll(generation), 0);
  }

  store.setHandlers({
    onQueued(job) {
      ownJobs.add(job.id);
      pendingJobs.add(job.id);
      emit({ type: "queued", jobId: job.id });
      if (!session || session.closed) session = { pending: new Set([job.id]), results: [], closed: false, uploadJobId: null };
      else session.pending.add(job.id);
      ensurePolling();
    },
    onSessionEnd(info: GalleryUploadSession, outcome: TransferOutcome, end: TransferEndInfo) {
      if (!session || session.closed) session = { pending: new Set(), results: [], closed: false, uploadJobId: null };
      const current = session;
      current.results.push(...info.precheckResults);
      current.closed = true;
      current.uploadJobId = info.uploadJobId ?? null;
      if (outcome === "cancelled") notify({ kind: "cancelled", done: end.uploadedCount, total: end.uploadTotal });
      else if (outcome === "done" && current.pending.size > 0) notify({ kind: "queued" });
      if (current.pending.size === 0) finishSession(current);
    },
  });

  // Fehlgeschlagene Übertragung ohne offenen Dialog: Meldung und Dateireferenzen freigeben. Mit
  // offenem Dialog übernimmt dieser den Fehler (Auswahl bleibt für einen neuen Versuch).
  store.subscribe(() => {
    if (store.getState()?.phase === "failed" && store.getAttached() === 0) {
      notify({ kind: "failed" });
      store.dismiss();
    }
  });

  // Tab schliessen/neu laden bricht die Übertragung ab: nur solange übertragen wird, fragt der
  // Browser nach (eigener Text ist in heutigen Browsern nicht mehr möglich).
  let unloadGuard = false;
  function warnBeforeUnload(event: BeforeUnloadEvent) {
    event.preventDefault();
    // Ältere Browser zeigen die Warnung nur mit gesetztem returnValue.
    event.returnValue = "";
  }
  store.subscribe(() => {
    if (typeof window === "undefined") return;
    const running = isTransferRunning(store.getState());
    if (running && !unloadGuard) window.addEventListener("beforeunload", warnBeforeUnload);
    if (!running && unloadGuard) window.removeEventListener("beforeunload", warnBeforeUnload);
    unloadGuard = running;
  });

  return {
    store,
    isOwnJob: (jobId: string) => ownJobs.has(jobId),
    getProcessing: () => processing,
    getNotices: () => notices,
    /** Meldungen an den eingehängten Provider übergeben (einmalig). */
    takeNotices(): BackgroundNotice[] {
      const taken = notices;
      if (taken.length) {
        notices = [];
      }
      return taken;
    },
    subscribe(listener: () => void) {
      listeners.add(listener);
      return () => {
        listeners.delete(listener);
      };
    },
    subscribeEvents(listener: (event: BackgroundUploadEvent) => void) {
      eventListeners.add(listener);
      return () => {
        eventListeners.delete(listener);
      };
    },
    hasEventListeners: () => eventListeners.size > 0,
    /** «Details» in der Zusammenfassung: die Galerie zeigt die Ergebnisliste. */
    showResults(results: UploadFileResult[]) {
      emit({ type: "show-results", results });
    },
    requestOpenDialog() {
      if (eventListeners.size > 0) emit({ type: "open-dialog" });
      else openRequested = true;
    },
    consumeOpenRequest() {
      const requested = openRequested;
      openRequested = false;
      return requested;
    },
    /** Abmelden/Sitzung beendet: Übertragung abbrechen und alles vergessen (kein Rest für ein
     * anderes Konto im selben Tab). */
    async reset() {
      generation += 1;
      await store.cancel();
      store.dismiss();
      if (pollTimer) clearTimeout(pollTimer);
      pollTimer = null;
      polling = false;
      ownJobs.clear();
      pendingJobs.clear();
      session = null;
      processing = [];
      notices = [];
      openRequested = false;
      changed();
    },
  };
}

export type BackgroundUploadController = ReturnType<typeof createBackgroundUploadController>;

// Ein Controller je Tab: überdauert das Neu-Einhängen des App-Shells beim Seitenwechsel.
export const backgroundUploads = createBackgroundUploadController();

/** Abmelden mit laufendem Galerie-Upload: erst nachfragen, dann abmelden und erst nach
 * erfolgreichem Logout-Aufruf abbrechen und alles vergessen. Schlägt der Logout fehl, läuft der
 * Upload weiter ("failed", der Aufrufer zeigt die Fehlermeldung). */
export async function logoutAfterUploads(
  confirmLeave: () => Promise<boolean>,
  logoutRequest: () => Promise<unknown>,
  controller: BackgroundUploadController = backgroundUploads,
): Promise<"stayed" | "failed" | "done"> {
  if (!(await confirmLeave())) return "stayed";
  try {
    await logoutRequest();
  } catch {
    return "failed";
  }
  await controller.reset();
  return "done";
}
