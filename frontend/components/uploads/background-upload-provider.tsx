"use client";

import type { Route } from "next";
import { usePathname, useRouter } from "next/navigation";
import { createContext, useCallback, useContext, useEffect, useMemo, useSyncExternalStore, type ReactNode } from "react";
import { useTranslations } from "next-intl";

import { useChoice, useConfirm } from "@/contexts/confirm-context";
import { useToast } from "@/contexts/toast-context";
import { backgroundUploads, type BackgroundNotice, type BackgroundUploadController, type BackgroundUploadEvent } from "@/lib/uploads/background-upload-controller";
import { isTransferRunning, transferredFileCount, type GalleryTransfer, type GalleryTransferStore } from "@/lib/uploads/gallery-transfer-store";
import { countUploadResults, jobHintMessages, normalizeResult } from "@/lib/utils/upload-results";
import type { GalleryUploadJob } from "@/types/api";

// Galerie-Upload im Hintergrund (1.12). Zustand und Übertragung liegen im Controller je Tab
// (lib/uploads/background-upload-controller.ts), weil jede Seite ihr eigenes <AppShell> rendert.
// Der Provider zeigt an: globale Anzeige, Meldungen/Zusammenfassung (auch nach einem Seitenwechsel
// abgeholt), Rückfragen (abbrechen/weiterlaufen, abmelden).

export type { BackgroundUploadEvent };

type CancelChoice = "background" | "cancelled" | "stay";

type BackgroundUploadContextValue = {
  store: GalleryTransferStore;
  /** ✕/Abbrechen während der Übertragung: Rückfrage, Standard «Im Hintergrund weiter». */
  requestCancel: () => Promise<CancelChoice>;
  /** Vor Abmelden: läuft eine Übertragung, nachfragen (abgebrochen wird erst nach dem Logout). */
  confirmLeave: () => Promise<boolean>;
  /** Auftrag stammt aus einem Vorgang dieses Tabs (Zusammenfassung zeigt der Provider). */
  isOwnJob: (jobId: string) => boolean;
  subscribe: (listener: (event: BackgroundUploadEvent) => void) => () => void;
  /** Fotos-Seite: wurde über die Anzeige verlangt, den Dialog zu öffnen? */
  consumeOpenRequest: () => boolean;
};

// Ohne Provider (Tests einzelner Komponenten) arbeitet der Dialog mit dem Controller des Tabs;
// Rückfragen fallen dann auf «abbrechen» zurück.
const fallbackValue: BackgroundUploadContextValue = {
  store: backgroundUploads.store,
  requestCancel: async () => {
    await backgroundUploads.store.cancel();
    return "cancelled";
  },
  confirmLeave: async () => true,
  isOwnJob: (jobId) => backgroundUploads.isOwnJob(jobId),
  subscribe: (listener) => backgroundUploads.subscribeEvents(listener),
  consumeOpenRequest: () => backgroundUploads.consumeOpenRequest(),
};

const BackgroundUploadContext = createContext<BackgroundUploadContextValue>(fallbackValue);

/** Nur für Tests einzelner Komponenten: eigener Store ohne globale Anzeige. */
export function GalleryTransferStoreProvider({ store, requestCancel, children }: { store: GalleryTransferStore; requestCancel?: () => Promise<CancelChoice>; children: ReactNode }) {
  const value = useMemo<BackgroundUploadContextValue>(
    () => ({
      ...fallbackValue,
      store,
      requestCancel:
        requestCancel ??
        (async () => {
          await store.cancel();
          return "cancelled" as const;
        }),
    }),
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

export function BackgroundUploadProvider({ children, controller = backgroundUploads }: { children: ReactNode; controller?: BackgroundUploadController }) {
  const t = useTranslations("common.backgroundUpload");
  const showToast = useToast();
  const confirm = useConfirm();
  const choose = useChoice();
  const router = useRouter();
  const pathname = usePathname() ?? "";
  const store = controller.store;
  const transfer = useSyncExternalStore(store.subscribe, store.getState, () => null);
  const dialogOpen = useSyncExternalStore(store.subscribe, () => store.getAttached() > 0, () => false);
  const processing = useSyncExternalStore(controller.subscribe, controller.getProcessing, () => EMPTY_JOBS);
  const notices = useSyncExternalStore(controller.subscribe, controller.getNotices, () => EMPTY_NOTICES);
  const onPhotos = pathname === "/photos" || pathname.startsWith("/photos/");

  // Meldungen abholen - auch solche, die während eines Seitenwechsels angefallen sind.
  useEffect(() => {
    if (notices.length === 0) return;
    for (const notice of controller.takeNotices()) {
      if (notice.kind === "queued") showToast(t("queuedToast"), "info");
      else if (notice.kind === "cancelled") showToast(t("cancelledToast", { done: notice.done, total: notice.total }), "info");
      else if (notice.kind === "failed") showToast(t("failedToast"), "error");
      else if (notice.kind === "hints") {
        const hints = jobHintMessages(notice.job.errors, notice.job.file_results ?? []);
        if (hints.length > 0) showToast(hints.join(" · "), "info");
        // Kuratierter Fehlercode des Backends (GALLERY_JOB_FAILED_CODE) - nie interne Details.
        if (notice.job.error) showToast(notice.job.error === "ingest_failed" ? t("jobFailed") : notice.job.error, "error");
      } else {
        const normalized = notice.results.map(normalizeResult);
        if (normalized.length === 0) continue;
        const uploadJobId = notice.uploadJobId;
        const counts = countUploadResults(normalized);
        const tone = counts.failed > 0 ? (counts.failed === counts.total ? "error" : "info") : "success";
        // Nur Namespaces, die auf jeder Seite geladen sind (common): der Provider sitzt im App-Shell.
        const parts = [
          counts.uploaded ? t("partUploaded", { count: counts.uploaded }) : null,
          counts.skipped ? t("partSkipped", { count: counts.skipped }) : null,
          counts.metadataUpdated ? t("partMetadataUpdated", { count: counts.metadataUpdated }) : null,
          counts.failed ? t("partFailed", { count: counts.failed }) : null,
        ].filter(Boolean);
        // Die Ergebnisliste zeigt die Galerie (UploadResultsModal); anderswo führt der Verlauf dorthin.
        const galleryListening = onPhotos && controller.hasEventListeners();
        showToast(t("summaryImages", { count: counts.total, parts: parts.join(", ") }), tone, {
          actions: [
            ...(galleryListening ? [{ label: t("detailsAction"), onClick: () => controller.showResults(normalized) }] : []),
            // Bezug und Tags setzt man nachträglich im Upload-Verlauf (Sammelaktionen des Vorgangs).
            ...(uploadJobId ? [{ label: t("assignLater"), onClick: () => router.push(`/photos/uploads/${encodeURIComponent(uploadJobId)}` as Route) }] : []),
            ...(!onPhotos ? [{ label: t("openGallery"), onClick: () => router.push("/photos" as Route) }] : []),
          ],
        });
      }
    }
  }, [notices, controller, showToast, t, onPhotos, router]);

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

  // Nur nachfragen: abgebrochen wird erst nach erfolgreichem Logout (logoutAfterUploads bzw.
  // redirectToLogin) - schlägt der Logout fehl, läuft der Upload weiter.
  const confirmLeave = useCallback(async (): Promise<boolean> => {
    if (!store.isRunning()) return true;
    return confirm({ tone: "danger", title: t("leaveTitle"), message: t("leaveMessage"), confirmLabel: t("leaveConfirm") });
  }, [confirm, store, t]);

  const value = useMemo<BackgroundUploadContextValue>(
    () => ({
      store,
      requestCancel,
      confirmLeave,
      isOwnJob: (jobId) => controller.isOwnJob(jobId),
      subscribe: (listener) => controller.subscribeEvents(listener),
      consumeOpenRequest: () => controller.consumeOpenRequest(),
    }),
    [store, requestCancel, confirmLeave, controller],
  );

  // Öffnet den Upload-Dialog in der Galerie (dort, sonst nach dem Wechsel dorthin).
  function openDetails() {
    const galleryOpen = pathname === "/photos" && controller.hasEventListeners();
    controller.requestOpenDialog();
    if (!galleryOpen) router.push("/photos" as Route);
  }

  return (
    <BackgroundUploadContext.Provider value={value}>
      {children}
      <BackgroundUploadIndicator transfer={transfer} dialogOpen={dialogOpen} processing={processing} onOpen={openDetails} />
    </BackgroundUploadContext.Provider>
  );
}

const EMPTY_JOBS: GalleryUploadJob[] = [];
const EMPTY_NOTICES: BackgroundNotice[] = [];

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
  const t = useTranslations("common.backgroundUpload");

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
