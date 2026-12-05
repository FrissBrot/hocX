// Galerie-Upload im Hintergrund (1.12): die Übertragung läuft hier, nicht im Dialog. Der Store
// lebt im App-Shell (BackgroundUploadProvider) und überdauert damit jeden Seitenwechsel innerhalb
// von hocX; der Dialog zeigt nur an, was hier läuft, und darf jederzeit schliessen.
//
// Speicher: der Store hält nur Referenzen auf die File-Objekte der Auswahl (keine Kopien, keine
// ArrayBuffer). Nach Abschluss oder Abbruch wird der Zustand auf null gesetzt - die Referenzen
// sind damit frei, sobald auch der Dialog sie loslässt.

import { browserApiUpload } from "@/lib/api/client";
import type { FileAnalysis } from "@/lib/image-analysis/analyze";
import { fileMetadataHints, precheckSkips, precheckToFileResult, precheckUploads } from "@/lib/image-analysis/precheck";
import { livePairName, pairLiveClips, uploadStem } from "@/lib/utils/live-photo";
import { PHOTO_MAX_FILES, PHOTO_UPLOAD_TIMEOUT_MS, PHOTO_ZIP_MAX_BYTES } from "@/lib/utils/upload-limits";
import { splitIntoBatches } from "@/lib/utils/upload-results";
import { completeUploadJob, openUploadJob, reportClientRejections, type ClientRejection } from "@/lib/uploads/upload-jobs";
import type { GalleryUploadJob, UploadFileResult } from "@/types/api";

// Status einer Datei: vor dem Upload "ready", danach je nach Vorab-Abgleich bzw. Paket.
export type FileUploadState = "ready" | "skipped" | "metadata_updated" | "waiting" | "uploading" | "uploaded" | "failed";

export type GalleryUploadSession = {
  // Alle in diesem Vorgang angelegten Upload-Aufträge (einer je Paket).
  jobIds: string[];
  // Dateien, die der Vorab-Abgleich bereits erledigt hat (nicht übertragen).
  precheckResults: UploadFileResult[];
  // Vorgang im Upload-Verlauf (null: Backend ohne Verlauf oder Öffnen fehlgeschlagen).
  uploadJobId?: string | null;
};

export type TransferOutcome = "done" | "cancelled" | "failed";

export type GalleryTransferPlan = {
  files: File[];
  analyses: (FileAnalysis | undefined)[];
  estimatedTakenOn: string | null;
  includeGps: boolean;
  // Vom Browser übergangene Dateien (Ordner-Upload) - im Upload-Verlauf gemeldet (E-14).
  ignored?: ClientRejection[];
};

export type GalleryTransfer = {
  id: string;
  // "failed": Übertragung mit Fehler beendet; bleibt stehen, bis der Dialog den Fehler übernimmt
  // (dismiss) - fertige und abgebrochene Übertragungen verschwinden sofort.
  phase: "checking" | "uploading" | "failed";
  files: File[];
  fileStates: FileUploadState[];
  // Bytes des aktuellen Pakets (null bis der Browser das erste Stück meldet).
  progress: { loaded: number; total: number } | null;
  batch: { current: number; total: number; indexes: number[] } | null;
  // Zu übertragende Dateien nach dem Vorab-Abgleich und davon in fertigen Paketen.
  uploadTotal: number;
  uploadedCount: number;
  error: string | null;
};

export type TransferEndInfo = { uploadedCount: number; uploadTotal: number; skippedCount: number };

export type TransferHandlers = {
  // Ein Paket ist gestaged und als gallery_upload_job eingereiht (Verarbeitung folgt serverseitig).
  onQueued?: (job: GalleryUploadJob) => void;
  // Einmal je Vorgang: nach dem letzten Paket, nach Abbruch oder Fehler (dann nur, wenn schon
  // etwas erledigt ist - bereits eingereihte Pakete laufen serverseitig weiter).
  onSessionEnd?: (session: GalleryUploadSession, outcome: TransferOutcome, info: TransferEndInfo) => void;
};

export function isTransferRunning(transfer: GalleryTransfer | null): boolean {
  return transfer !== null && transfer.phase !== "failed";
}

export function createGalleryTransferStore(initialHandlers: TransferHandlers = {}) {
  let state: GalleryTransfer | null = null;
  let handlers = initialHandlers;
  let controller: AbortController | null = null;
  let running: Promise<void> | null = null;
  // Offene Upload-Dialoge: solange einer offen ist, zeigt er Fortschritt und Fehler selbst.
  let attached = 0;
  const listeners = new Set<() => void>();

  function emit() {
    listeners.forEach((listener) => listener());
  }

  function patch(update: Partial<GalleryTransfer> | ((current: GalleryTransfer) => Partial<GalleryTransfer>), id: string) {
    if (!state || state.id !== id) return;
    const next = typeof update === "function" ? update(state) : update;
    state = { ...state, ...next };
    emit();
  }

  function setStates(id: string, indexes: number[], value: FileUploadState) {
    patch((current) => {
      const fileStates = [...current.fileStates];
      indexes.forEach((index) => {
        fileStates[index] = value;
      });
      return { fileStates };
    }, id);
  }

  async function run(id: string, plan: GalleryTransferPlan, signal: AbortSignal) {
    const { files, analyses, estimatedTakenOn: estimate, includeGps } = plan;
    const jobIds: string[] = [];
    const precheckResults: UploadFileResult[] = [];
    let uploadJobId: string | null = null;
    let skippedCount = 0;
    const info = () => ({ uploadedCount: state?.id === id ? state.uploadedCount : 0, uploadTotal: state?.id === id ? state.uploadTotal : 0, skippedCount });
    try {
      // Ein Vorgang im Upload-Verlauf für den ganzen Durchgang (alle Pakete, Vorab-Abgleich).
      // Bezug und Tags setzt man seit 1.12 nachträglich im Upload-Verlauf.
      uploadJobId = await openUploadJob("gallery", { estimated_taken_on: estimate, include_gps: includeGps });
      await reportClientRejections(uploadJobId, plan.ignored ?? []);

      // Vorab-Abgleich: nur Hashes und Metadaten, keine Dateibytes. Bereits gespeicherte Bilder
      // werden übersprungen - so setzt eine erneute Auswahl nach einem Abbruch fort.
      const clipOfImage = pairLiveClips(files.map(livePairName));
      const entries = files.flatMap((file, index) => {
        const analysis = analyses[index];
        return analysis?.sha256 && analysis.kind === "image" ? [{ index, file, analysis }] : [];
      });
      const precheck = entries.length
        ? await precheckUploads(entries, { context: "gallery", estimatedTakenOn: estimate, signal, includeGps, uploadJobId })
        : new Map();
      const { skip, skipped } = precheckSkips(precheck, clipOfImage);
      for (const [index, result] of skipped) precheckResults.push(precheckToFileResult(files[index].name, result));
      skippedCount = skip.size;
      setStates(id, [...skip], "skipped");
      for (const [index, result] of skipped) {
        if (result.status === "metadata_updated") setStates(id, [index], "metadata_updated");
      }
      signal.throwIfAborted();

      // Verbleibende Dateien in Paketen zu je max. 50 Dateien übertragen.
      const uploadIndexes = files.map((_, index) => index).filter((index) => !skip.has(index));
      patch({ phase: "uploading", uploadTotal: uploadIndexes.length }, id);
      if (uploadIndexes.length > 0) {
        setStates(id, uploadIndexes, "waiting");
        const uploadFiles = uploadIndexes.map((index) => files[index]);
        const batches = splitIntoBatches(uploadFiles, pairLiveClips(uploadFiles.map(livePairName)), PHOTO_MAX_FILES, PHOTO_ZIP_MAX_BYTES, (file) => file.size, (file) => uploadStem(file.name))
          .map((batch) => batch.map((position) => uploadIndexes[position]));
        for (const [batchNumber, batch] of batches.entries()) {
          patch({ batch: { current: batchNumber + 1, total: batches.length, indexes: batch }, progress: null }, id);
          setStates(id, batch, "uploading");
          const body = new FormData();
          // Vorgang vor den Dateien: bricht die Verbindung mitten im Paket ab, kennt der Server den
          // Vorgang schon und schliesst ihn im Upload-Verlauf ab (backend gallery_upload_route.py)
          if (uploadJobId) body.append("upload_job_id", uploadJobId);
          batch.forEach((index) => body.append("files", files[index]));
          if (estimate) body.append("estimated_taken_on", estimate);
          if (!includeGps) body.append("include_gps", "false");
          const hints = fileMetadataHints(batch.map((index) => analyses[index]).filter((analysis): analysis is FileAnalysis => Boolean(analysis)), includeGps);
          if (hints) body.append("file_metadata", hints);
          // Kehrt zurück, sobald das Paket gestaged und als gallery_upload_job eingereiht ist.
          const job = await browserApiUpload<GalleryUploadJob>("/api/files/gallery-uploads", body, {
            timeoutMs: PHOTO_UPLOAD_TIMEOUT_MS,
            onProgress: (loaded, total) => patch({ progress: { loaded, total } }, id),
            signal,
          });
          setStates(id, batch, "uploaded");
          patch((current) => ({ uploadedCount: current.uploadedCount + batch.length }), id);
          if (job) {
            jobIds.push(job.id);
            handlers.onQueued?.(job);
          }
        }
      }
      const end = info();
      state = null;
      emit();
      handlers.onSessionEnd?.({ jobIds, precheckResults, uploadJobId }, "done", end);
    } catch (err: unknown) {
      const aborted = signal.aborted || (err instanceof DOMException && err.name === "AbortError");
      const end = info();
      if (aborted) {
        state = null;
        emit();
      } else {
        patch(
          (current) => ({
            phase: "failed",
            progress: null,
            batch: null,
            error: err instanceof Error && err.message ? err.message : null,
            fileStates: current.fileStates.map((value) => (value === "uploading" || value === "waiting" ? "failed" : value)),
          }),
          id,
        );
      }
      // Bereits eingereihte Pakete laufen weiter - ihr Ergebnis gehört trotzdem zu diesem Vorgang.
      if (jobIds.length || precheckResults.length || aborted) handlers.onSessionEnd?.({ jobIds, precheckResults, uploadJobId }, aborted ? "cancelled" : "failed", end);
    } finally {
      // Browser ist fertig: der Vorgang schliesst, sobald der Ingest aller Pakete durch ist.
      void completeUploadJob(uploadJobId);
      controller = null;
      running = null;
    }
  }

  return {
    getState: () => state,
    subscribe(listener: () => void) {
      listeners.add(listener);
      return () => {
        listeners.delete(listener);
      };
    },
    setHandlers(next: TransferHandlers) {
      handlers = next;
    },
    isRunning: () => isTransferRunning(state),
    getAttached: () => attached,
    /** Dialog meldet sich an, solange er offen ist; Rückgabe meldet ihn ab. */
    attachDialog(): () => void {
      attached += 1;
      emit();
      let done = false;
      return () => {
        if (done) return;
        done = true;
        attached -= 1;
        emit();
      };
    },
    /** Startet eine Übertragung; eine laufende wird nie ersetzt (dann false). */
    start(plan: GalleryTransferPlan): boolean {
      if (isTransferRunning(state)) return false;
      const id = `${Date.now()}-${Math.random().toString(36).slice(2)}`;
      controller = new AbortController();
      state = {
        id,
        phase: "checking",
        files: plan.files,
        fileStates: plan.files.map((): FileUploadState => "ready"),
        progress: null,
        batch: null,
        uploadTotal: 0,
        uploadedCount: 0,
        error: null,
      };
      emit();
      running = run(id, plan, controller.signal);
      return true;
    },
    /** Bricht die laufende Übertragung ab; fertige Pakete bleiben. Wartet, bis sie beendet ist. */
    async cancel(): Promise<void> {
      const current = running;
      controller?.abort();
      if (current) await current;
    },
    /** Fehlgeschlagene Übertragung verwerfen (Dateireferenzen freigeben). */
    dismiss() {
      if (state?.phase !== "failed") return;
      state = null;
      emit();
    },
  };
}

export type GalleryTransferStore = ReturnType<typeof createGalleryTransferStore>;

/** «12 von 80 übertragen»: fertige Pakete plus vollständig gesendete Dateien des laufenden. */
export function transferredFileCount(transfer: GalleryTransfer): number {
  const { batch, progress } = transfer;
  if (!batch || !progress) return transfer.uploadedCount;
  let offset = 0;
  let complete = 0;
  for (const index of batch.indexes) {
    offset += transfer.files[index]?.size ?? 0;
    if (progress.loaded >= offset) complete += 1;
    else break;
  }
  // Das letzte Stück eines Pakets zählt erst, wenn der Server es angenommen hat.
  return transfer.uploadedCount + Math.min(complete, Math.max(0, batch.indexes.length - 1));
}
