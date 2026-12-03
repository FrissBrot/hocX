"use client";

import type { Route } from "next";
import { usePathname, useRouter } from "next/navigation";
import { createContext, useCallback, useContext, useEffect, useMemo, useRef, useState, useSyncExternalStore, type ReactNode } from "react";
import { useTranslations } from "next-intl";

import { UploadResultsModal, uploadResultsSummary } from "@/components/files/upload-results-modal";
import { GalleryUploadProgress } from "@/components/photos/gallery-upload-progress";
import { useChoice, useConfirm } from "@/contexts/confirm-context";
import { useToast } from "@/contexts/toast-context";
import {
  createGalleryTransferStore,
  isTransferRunning,
  transferredFileCount,
  type GalleryTransfer,
  type GalleryTransferStore,
  type GalleryUploadSession,
  type TransferEndInfo,
  type TransferOutcome,
} from "@/lib/uploads/gallery-transfer-store";
import { countUploadResults, jobHintMessages, normalizeResult, resultsFromLegacyJob } from "@/lib/utils/upload-results";
import type { GalleryUploadJob, GalleryUploadJobDetail, UploadFileResult } from "@/types/api";

// Galerie-Upload im Hintergrund (1.12). Der Provider sitzt im App-Shell und hält die Übertragung
// (Store), die Rückfragen (abbrechen/weiterlaufen, abmelden), die beforeunload-Warnung, die
// globale Fortschrittsanzeige und die Ergebnis-Zusammenfassung eines Vorgangs - unabhängig davon,
// auf welcher Seite man gerade ist.

export type BackgroundUploadEvent =
  | { type: "queued"; jobId: string }
  | { type: "summary"; results: UploadFileResult[] }
  | { type: "open-dialog" };

type CancelChoice = "background" | "cancelled" | "stay";

type BackgroundUploadContextValue = {
  store: GalleryTransferStore;
  /** ✕/Abbrechen während der Übertragung: Rückfrage, Standard «Im Hintergrund weiter». */
  requestCancel: () => Promise<CancelChoice>;
  /** Vor Abmelden/Mandantenwechsel: läuft eine Übertragung, nachfragen und sauber abbrechen. */
  confirmLeave: () => Promise<boolean>;
  /** Auftrag stammt aus einem Vorgang dieses Tabs (Zusammenfassung zeigt der Provider). */
  isOwnJob: (jobId: string) => boolean;
  subscribe: (listener: (event: BackgroundUploadEvent) => void) => () => void;
  /** Fotos-Seite: wurde über die Anzeige «Details» verlangt, den Dialog zu öffnen? */
  consumeOpenRequest: () => boolean;
};

// Ohne Provider (Tests einzelner Komponenten, Seiten ausserhalb des App-Shells) arbeitet der Dialog
// mit einem eigenen Store ohne globale Anzeige; Rückfragen fallen dann auf «abbrechen» zurück.
const fallbackStore = createGalleryTransferStore();
const fallbackValue: BackgroundUploadContextValue = {
  store: fallbackStore,
  requestCancel: async () => {
    await fallbackStore.cancel();
    return "cancelled";
  },
  confirmLeave: async () => true,
  isOwnJob: () => false,
  subscribe: () => () => undefined,
  consumeOpenRequest: () => false,
};

const BackgroundUploadContext = createContext<BackgroundUploadContextValue>(fallbackValue);

/** Nur für Tests einzelner Komponenten: eigener Store ohne globale Anzeige. */
export function GalleryTransferStoreProvider({ store, requestCancel, children }: { store: GalleryTransferStore; requestCancel?: () => Promise<CancelChoice>; children: ReactNode }) {
  const value = useMemo<BackgroundUploadContextValue>(
    () => ({ ...fallbackValue, store, requestCancel: requestCancel ?? fallbackValue.requestCancel }),
    [store, requestCancel],
  );
  return <BackgroundUploadContext.Provider value={value}>{children}</BackgroundUploadContext.Provider>;
}

export function useBackgroundUpload() {
  return useContext(BackgroundUploadContext);
}

export function useGalleryTransfer(): GalleryTransfer | null {
  const { store } = useBackgroundUpload();
  return useSyncExternalStore(store.subscribe, store.getState, () => null);
}

type Session = { pending: Set<string>; results: UploadFileResult[]; closed: boolean; uploadJobId?: string | null };

export function BackgroundUploadProvider({ children }: { children: ReactNode }) {
  const t = useTranslations("uploads.background");
  const tView = useTranslations("photos.view");
  const tFiles = useTranslations("files");
  const showToast = useToast();
  const confirm = useConfirm();
  const choose = useChoice();
  const router = useRouter();
  const pathname = usePathname() ?? "";
  const [store] = useState(() => createGalleryTransferStore());
  const transfer = useSyncExternalStore(store.subscribe, store.getState, () => null);
  const dialogOpen = useSyncExternalStore(store.subscribe, () => store.getAttached() > 0, () => false);
  const listeners = useRef(new Set<(event: BackgroundUploadEvent) => void>());
  const ownJobs = useRef(new Set<string>());
  const sessionRef = useRef<Session | null>(null);
  const openRequest = useRef(false);
  const [queuedJobId, setQueuedJobId] = useState<string | undefined>();
  const [processing, setProcessing] = useState<GalleryUploadJob[]>([]);
  const [results, setResults] = useState<UploadFileResult[] | null>(null);
  const onPhotos = pathname === "/photos" || pathname.startsWith("/photos/");
  const onPhotosRef = useRef(onPhotos);
  onPhotosRef.current = onPhotos;

  const emit = useCallback((event: BackgroundUploadEvent) => listeners.current.forEach((listener) => listener(event)), []);

  function showSummary(raw: UploadFileResult[], uploadJobId?: string | null) {
    const normalized = raw.map(normalizeResult);
    if (normalized.length === 0) return;
    emit({ type: "summary", results: normalized });
    const counts = countUploadResults(normalized);
    const tone = counts.failed > 0 ? (counts.failed === counts.total ? "error" : "info") : "success";
    showToast(uploadResultsSummary(normalized, tFiles, "images"), tone, {
      actions: [
        // Die Ergebnisliste ist für die Fotos-Seiten gestaltet; anderswo führt der Verlauf dorthin.
        ...(onPhotosRef.current ? [{ label: tFiles("uploadResults.detailsAction"), onClick: () => setResults(normalized) }] : []),
        // Bezug und Tags setzt man nachträglich im Upload-Verlauf (Sammelaktionen des Vorgangs).
        ...(uploadJobId ? [{ label: t("assignLater"), onClick: () => router.push(`/photos/uploads/${uploadJobId}` as Route) }] : []),
        ...(!onPhotosRef.current ? [{ label: t("openGallery"), onClick: () => router.push("/photos" as Route) }] : []),
      ],
    });
  }

  function handleQueued(job: GalleryUploadJob) {
    ownJobs.current.add(job.id);
    setQueuedJobId(job.id);
    emit({ type: "queued", jobId: job.id });
    const session = sessionRef.current;
    if (!session || session.closed) {
      sessionRef.current = { pending: new Set([job.id]), results: [], closed: false };
    } else {
      session.pending.add(job.id);
    }
  }

  function handleSessionEnd(info: GalleryUploadSession, outcome: TransferOutcome, end: TransferEndInfo) {
    let session = sessionRef.current;
    if (!session || session.closed) {
      session = { pending: new Set(), results: [], closed: false };
      sessionRef.current = session;
    }
    session.results.push(...info.precheckResults);
    session.closed = true;
    session.uploadJobId = info.uploadJobId ?? null;
    if (outcome === "cancelled") {
      showToast(t("cancelledToast", { done: end.uploadedCount, total: end.uploadTotal }), "info");
    } else if (outcome === "done" && session.pending.size > 0) {
      showToast(tView("uploadQueuedToast"), "info");
    }
    if (session.pending.size === 0) {
      sessionRef.current = null;
      showSummary(session.results, session.uploadJobId);
    }
  }

  function handleJobDone(job: GalleryUploadJobDetail) {
    if (!ownJobs.current.has(job.id)) return;
    const hints = jobHintMessages(job.errors, job.file_results ?? []);
    if (hints.length > 0) showToast(hints.join(" · "), "info");
    // Kuratierter Fehlercode des Backends (GALLERY_JOB_FAILED_CODE) - nie interne Details.
    if (job.error) showToast(job.error === "ingest_failed" ? tView("galleryJobFailed") : job.error, "error");
    const jobResults = job.file_results?.length ? job.file_results : resultsFromLegacyJob(job.imported_items.map((item) => item.original_name), job.errors);
    const session = sessionRef.current;
    if (session && session.pending.has(job.id)) {
      session.pending.delete(job.id);
      session.results.push(...jobResults);
      if (session.closed && session.pending.size === 0) {
        sessionRef.current = null;
        showSummary(session.results, session.uploadJobId);
      }
      return;
    }
    showSummary(jobResults, job.upload_job_id);
  }

  // Handler bei jedem Render neu setzen (frische Übersetzungen/Pfad), der Store bleibt derselbe.
  store.setHandlers({ onQueued: handleQueued, onSessionEnd: handleSessionEnd });

  const running = isTransferRunning(transfer);

  // Fehlgeschlagene Übertragung ohne offenen Dialog: Meldung (siehe handleSessionEnd) und
  // Dateireferenzen freigeben. Mit offenem Dialog übernimmt dieser den Fehler.
  useEffect(() => {
    if (transfer?.phase === "failed" && store.getAttached() === 0) {
      showToast(t("failedToast"), "error");
      store.dismiss();
    }
  }, [transfer, store, showToast, t]);

  // Tab schliessen/neu laden bricht die Übertragung ab: der Browser fragt nach (eigener Text ist
  // in heutigen Browsern nicht mehr möglich). Nur solange wirklich übertragen wird.
  useEffect(() => {
    if (!running) return;
    function warn(event: BeforeUnloadEvent) {
      event.preventDefault();
      // Ältere Browser zeigen die Warnung nur mit gesetztem returnValue.
      event.returnValue = "";
    }
    window.addEventListener("beforeunload", warn);
    return () => window.removeEventListener("beforeunload", warn);
  }, [running]);

  const requestCancel = useCallback(async (): Promise<CancelChoice> => {
    if (!store.isRunning()) return "stay";
    const choice = await choose({
      title: t("cancelTitle"),
      message: t("cancelMessage"),
      confirmLabel: t("continueInBackground"),
      alternativeLabel: t("cancelUpload"),
      cancelLabel: t("back"),
    });
    if (choice === "confirm") return "background";
    if (choice === "alternative") {
      await store.cancel();
      return "cancelled";
    }
    return "stay";
  }, [choose, store, t]);

  const confirmLeave = useCallback(async (): Promise<boolean> => {
    if (!store.isRunning()) return true;
    const ok = await confirm({ tone: "danger", title: t("leaveTitle"), message: t("leaveMessage"), confirmLabel: t("leaveConfirm") });
    if (!ok) return false;
    await store.cancel();
    return true;
  }, [confirm, store, t]);

  const value = useMemo<BackgroundUploadContextValue>(
    () => ({
      store,
      requestCancel,
      confirmLeave,
      isOwnJob: (jobId) => ownJobs.current.has(jobId),
      subscribe: (listener) => {
        listeners.current.add(listener);
        return () => {
          listeners.current.delete(listener);
        };
      },
      consumeOpenRequest: () => {
        const requested = openRequest.current;
        openRequest.current = false;
        return requested;
      },
    }),
    [store, requestCancel, confirmLeave],
  );

  function openDetails() {
    if (onPhotos && pathname === "/photos" && listeners.current.size > 0) {
      emit({ type: "open-dialog" });
      return;
    }
    openRequest.current = true;
    router.push("/photos" as Route);
  }

  const ownProcessing = processing.filter((job) => ownJobs.current.has(job.id));
  const sessionPending = queuedJobId !== undefined && ownJobs.current.size > 0;

  return (
    <BackgroundUploadContext.Provider value={value}>
      {children}
      {sessionPending && <GalleryUploadProgress queuedJobId={queuedJobId} onUpdate={setProcessing} onJobDone={handleJobDone} />}
      <BackgroundUploadIndicator transfer={transfer} dialogOpen={dialogOpen} processing={ownProcessing} onOpen={openDetails} />
      {results && <UploadResultsModal results={results} noun="images" onClose={() => setResults(null)} />}
    </BackgroundUploadContext.Provider>
  );
}

/** Galerie-Upload-Dialog meldet sich an, solange er offen ist (globale Anzeige ausgeblendet). */
export function useAttachGalleryDialog() {
  const { store } = useBackgroundUpload();
  useEffect(() => store.attachDialog(), [store]);
}

function UploadArrowIcon() {
  return (
    <svg viewBox="0 0 24 24" fill="none" aria-hidden="true" width="18" height="18">
      <path d="M12 16V5m0 0-4 4m4-4 4 4" stroke="currentColor" strokeWidth="1.8" strokeLinecap="round" strokeLinejoin="round" />
      <path d="M5 15v2.5A1.5 1.5 0 0 0 6.5 19h11a1.5 1.5 0 0 0 1.5-1.5V15" stroke="currentColor" strokeWidth="1.8" strokeLinecap="round" strokeLinejoin="round" />
    </svg>
  );
}

/** Globale Anzeige unten rechts (Desktop) bzw. über der Tableiste (Mobile): Übertragung, danach
 * Verarbeitung der eigenen Aufträge. Ein Knopf - öffnet den Upload-Dialog in der Galerie. */
export function BackgroundUploadIndicator({
  transfer,
  dialogOpen,
  processing,
  onOpen,
}: {
  transfer: GalleryTransfer | null;
  dialogOpen: boolean;
  processing: GalleryUploadJob[];
  onOpen: () => void;
}) {
  const t = useTranslations("uploads.background");

  const running = isTransferRunning(transfer);
  // Offener Dialog zeigt alles selbst.
  if (dialogOpen) return null;

  let label: string | null = null;
  let percent: number | null = null;
  if (running && transfer) {
    if (transfer.phase === "checking") {
      label = t("indicatorChecking");
    } else {
      const done = transferredFileCount(transfer);
      label = t("indicatorTransfer", { done, total: transfer.uploadTotal });
      percent = transfer.uploadTotal > 0 ? Math.round((done / transfer.uploadTotal) * 100) : null;
    }
  } else if (processing.length > 0) {
    const processed = processing.reduce((sum, job) => sum + job.processed_files, 0);
    const total = processing.every((job) => job.total_files !== null) ? processing.reduce((sum, job) => sum + (job.total_files ?? 0), 0) : null;
    label = total !== null ? t("indicatorProcessing", { processed, total }) : t("indicatorProcessingNoTotal");
  }
  if (!label) return null;

  return (
    <div className="bg-upload-indicator" role="status" aria-live="polite">
      <button type="button" className="bg-upload-indicator-card" onClick={onOpen} aria-label={t("indicatorAria", { status: label })}>
        <span className="bg-upload-indicator-icon">
          <UploadArrowIcon />
        </span>
        <span className="bg-upload-indicator-text">
          <span className="bg-upload-indicator-title">{running ? t("indicatorTitle") : t("indicatorProcessingTitle")}</span>
          <span className="bg-upload-indicator-label">{label}</span>
        </span>
        {percent !== null ? (
          <progress className="gallery-upload-progress bg-upload-indicator-progress" value={percent} max={100} aria-hidden="true" />
        ) : (
          <progress className="gallery-upload-progress bg-upload-indicator-progress" aria-hidden="true" />
        )}
      </button>
    </div>
  );
}
