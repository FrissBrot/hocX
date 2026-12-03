"use client";

import { useEffect, useMemo, useRef, useState } from "react";
import { useLocale, useTranslations } from "next-intl";
import { HelpPopover } from "@/components/ui/help-popover";

import { useAttachGalleryDialog, useBackgroundUpload, useGalleryTransfer } from "@/components/uploads/background-upload-provider";
import { todayIso } from "@/components/mobile/mobile-utils";
import { DateInput } from "@/components/ui/date-input";
import { Modal } from "@/components/ui/modal";
import { FileAnalysis } from "@/lib/image-analysis/analyze";
import { analyzeFiles } from "@/lib/image-analysis/pool";
import { filesFromDataTransfer, isGalleryCandidate } from "@/lib/utils/folder-files";
import { formatDateInputValue, formatFileSize } from "@/lib/utils/format";
import { isHeicName, isLiveClipName, livePairName, pairLiveClips } from "@/lib/utils/live-photo";
import {
  formatLimit,
  hasLargeVideo,
  hasLargeZip,
  photoUploadProblem,
  PhotoUploadProblem,
  VIDEO_UPLOAD_ACCEPT,
  videoIndexes,
} from "@/lib/utils/upload-limits";
import { StatusBanner } from "@/components/ui/status-banner";
import { isTransferRunning, transferredFileCount, type FileUploadState } from "@/lib/uploads/gallery-transfer-store";

// HEIC/HEIF (iPhone) und .mov (Live-Photo-Clip) stehen mit Endung da, weil Browser ausser Safari dafür
// keinen MIME-Typ melden. Ohne Video-Uploads (Betriebsschalter) wird ein Clip nur zusammen mit dem
// gleichnamigen Bild angenommen; mit Video-Uploads (1.8) auch einzelne MP4/MOV/M4V bis 1 GiB.
const GALLERY_UPLOAD_ACCEPT = "image/jpeg,image/png,image/gif,image/webp,image/bmp,image/tiff,image/heic,image/heif,.heic,.heif,video/quicktime,.mov,.zip";
const GALLERY_UPLOAD_ACCEPT_WITH_VIDEOS = `${GALLERY_UPLOAD_ACCEPT},${VIDEO_UPLOAD_ACCEPT}`;

type TFunc = (key: string, values?: Record<string, string | number>) => string;

function problemText(problem: PhotoUploadProblem, t: TFunc): string {
  if (problem.code === "too_many_files") return t("problems.tooManyFiles", { max: problem.max });
  if (problem.code === "selection_too_large") return t("problems.selectionTooLarge", { max: `${problem.maxGib} GiB` }); // i18n-ok: Einheitenkürzel
  if (problem.code === "videos_disabled") return t("problems.videosDisabled", { name: problem.name });
  return t("problems.fileTooLarge", { name: problem.name, max: formatLimit(problem.maxBytes) });
}

function UploadIcon() {
  return (
    <svg viewBox="0 0 24 24" fill="none" aria-hidden="true">
      <path d="M12 16V5m0 0-4 4m4-4 4 4" stroke="currentColor" strokeWidth="1.8" strokeLinecap="round" strokeLinejoin="round" />
      <path d="M5 15v2.5A1.5 1.5 0 0 0 6.5 19h11a1.5 1.5 0 0 0 1.5-1.5V15" stroke="currentColor" strokeWidth="1.8" strokeLinecap="round" strokeLinejoin="round" />
    </svg>
  );
}

function CloseIcon() {
  return (
    <svg viewBox="0 0 16 16" fill="none" aria-hidden="true" width="14" height="14">
      <path d="m4 4 8 8M12 4l-8 8" stroke="currentColor" strokeWidth="1.6" strokeLinecap="round" />
    </svg>
  );
}

function ClipIcon() {
  return (
    <svg viewBox="0 0 24 24" fill="none" aria-hidden="true" width="22" height="22">
      <rect x="3" y="5" width="18" height="14" rx="2" stroke="currentColor" strokeWidth="1.5" />
      <path d="m10 9.5 4.5 2.5-4.5 2.5z" stroke="currentColor" strokeWidth="1.5" strokeLinejoin="round" />
    </svg>
  );
}

function ZipIcon() {
  return (
    <svg viewBox="0 0 24 24" fill="none" aria-hidden="true" width="22" height="22">
      <rect x="4" y="3" width="16" height="18" rx="2" stroke="currentColor" strokeWidth="1.5" />
      <path d="M11 3v2M13 5v2M11 7v2M13 9v2M11 11v2" stroke="currentColor" strokeWidth="1.5" strokeLinecap="round" />
      <circle cx="12" cy="15.5" r="1.8" stroke="currentColor" strokeWidth="1.5" />
    </svg>
  );
}

// Per-file preview: an object URL for a real image, null for a ZIP (or anything else the
// browser can't thumbnail on its own without unpacking it first - the queue just shows a
// generic archive icon for those instead, see ZipIcon above). HEIC is skipped too: outside
// Safari the browser can't decode it, so the <img> would only show a broken-image icon.
function useFilePreviews(files: File[]): (string | null)[] {
  const [previews, setPreviews] = useState<(string | null)[]>([]);

  useEffect(() => {
    const urls = files.map((file) =>
      file.type.startsWith("image/") && !isHeicName(file.name) && !/^image\/hei[cf]/.test(file.type) ? URL.createObjectURL(file) : null,
    );
    setPreviews(urls);
    return () => {
      urls.forEach((url) => {
        if (url) URL.revokeObjectURL(url);
      });
    };
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [files]);

  return previews;
}

// Galerie-Upload (1.12): Der Dialog wählt nur aus und zeigt an. Die Übertragung selbst läuft im
// globalen Store (BackgroundUploadProvider im App-Shell) und geht beim Schliessen des Dialogs oder
// beim Seitenwechsel weiter. Bezug und Tags setzt man nachträglich im Upload-Verlauf.
export function GalleryUploadModal({
  initialFiles,
  videoUploadsEnabled = false,
  onClose,
}: {
  /** Betriebsschalter VIDEO_UPLOADS_ENABLED: einzelne Videos annehmen (sonst nur Live-Clips). */
  videoUploadsEnabled?: boolean;
  // Files dropped onto the page before this dialog opened - they start out in the queue.
  initialFiles?: File[];
  // Schliesst nur die Ansicht; eine laufende Übertragung geht im Hintergrund weiter.
  onClose: () => void;
}) {
  const t = useTranslations("photos.galleryUpload");
  const tBg = useTranslations("common.backgroundUpload");
  const locale = useLocale();
  const { store, requestCancel } = useBackgroundUpload();
  const transfer = useGalleryTransfer();
  useAttachGalleryDialog();
  const running = isTransferRunning(transfer);
  const [selectedFiles, setSelectedFiles] = useState<File[]>(initialFiles ?? []);
  // Beim Ordner-Upload vom Browser übergangene Dateien (keine Bilder) - im Upload-Verlauf gemeldet (E-14).
  const ignoredFiles = useRef<File[]>([]);
  const [isDragging, setIsDragging] = useState(false);
  // Warten auf die laufende Analyse, bevor die Übertragung an den Store geht.
  const [preparing, setPreparing] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const inputRef = useRef<HTMLInputElement>(null);
  const folderInputRef = useRef<HTMLInputElement>(null);

  // Lokale Analyse (SHA-256 + Metadaten) im Web Worker, sobald Dateien gewählt sind. Ergebnisse
  // hängen am File-Objekt, damit Hinzufügen/Entfernen nichts doppelt einliest.
  const analysisCache = useRef(new WeakMap<File, FileAnalysis>());
  const analysisRun = useRef<Promise<void> | null>(null);
  const [analysisVersion, setAnalysisVersion] = useState(0);
  const [analysisProgress, setAnalysisProgress] = useState<{ done: number; total: number } | null>(null);
  const [estimatedDate, setEstimatedDate] = useState("");
  const [fileStates, setLocalFileStates] = useState<FileUploadState[]>([]);
  const mounted = useRef(true);
  useEffect(() => {
    mounted.current = true;
    return () => {
      mounted.current = false;
    };
  }, []);

  // Anzeige: während einer Übertragung die Dateien und Zustände aus dem Store (auch wenn der Dialog
  // erst später wieder geöffnet wurde), sonst die eigene Auswahl.
  const files = running && transfer ? transfer.files : selectedFiles;
  const states = running && transfer ? transfer.fileStates : fileStates;
  // Bytes des laufenden Pakets (null, bis der Browser das erste Stück meldet).
  const progress = running && transfer ? transfer.progress : null;
  const batchInfo = running && transfer ? transfer.batch : null;
  const checking = preparing || transfer?.phase === "checking";
  const uploading = transfer?.phase === "uploading";
  const previews = useFilePreviews(files);

  // Fertig oder abgebrochen: der Dialog schliesst wie bisher. Fehlgeschlagen: der Dialog übernimmt
  // Auswahl, Zustände und Fehler, damit man es erneut versuchen kann.
  const watchedTransfer = useRef<string | null>(null);
  useEffect(() => {
    if (transfer?.phase === "failed") {
      watchedTransfer.current = null;
      setSelectedFiles(transfer.files);
      setLocalFileStates(transfer.fileStates);
      setError(transfer.error ?? t("uploadFailed"));
      store.dismiss();
      return;
    }
    if (transfer) {
      watchedTransfer.current = transfer.id;
      return;
    }
    if (watchedTransfer.current) {
      watchedTransfer.current = null;
      onClose();
    }
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [transfer]);

  useEffect(() => {
    // Videos und Live-Clips nie im Browser einlesen (Speicher auf Mobilgeräten): kein Hash, kein
    // Vorab-Abgleich, Duplikate erkennt der Server.
    const pending = selectedFiles.filter((file) => !analysisCache.current.has(file) && !isLiveClipName(file.name));
    if (pending.length === 0) {
      setAnalysisProgress(null);
      return;
    }
    const controller = new AbortController();
    setAnalysisProgress({ done: 0, total: pending.length });
    const run = analyzeFiles(pending, {
      signal: controller.signal,
      onProgress: (progressValue) => setAnalysisProgress(progressValue),
      onResult: (index, result) => {
        analysisCache.current.set(pending[index], result);
        setAnalysisVersion((version) => version + 1);
      },
    })
      .then(() => setAnalysisProgress(null))
      .catch(() => {
        // Abgebrochen (Auswahl geändert/Popup geschlossen) - nicht analysierte Dateien gehen
        // ohne Vorab-Abgleich hoch.
      });
    analysisRun.current = run;
    return () => controller.abort();
  }, [selectedFiles]);

  const analyses = useMemo(
    () => files.map((file) => analysisCache.current.get(file)),
    // analysisVersion: neu berechnen, sobald ein weiteres Ergebnis vorliegt.
    // eslint-disable-next-line react-hooks/exhaustive-deps
    [files, analysisVersion],
  );
  const analyzing = analysisProgress !== null;
  const imageAnalyses = analyses.filter((analysis) => analysis?.kind === "image");
  const missingDateCount = imageAnalyses.filter((analysis) => analysis?.captureDate === "missing").length;
  const uncheckedCount = imageAnalyses.filter((analysis) => analysis && analysis.captureDate === "unknown").length;
  const zipCount = selectedFiles.filter((file) => /\.zip$/i.test(file.name)).length;
  const showEstimate = missingDateCount > 0 || uncheckedCount > 0 || zipCount > 0;

  // «GPS-Daten des Bildes mitsenden» (Datenschutz-Audit Paket 9.3): Standard an
  const [includeGps, setIncludeGps] = useState(true);

  function addFiles(fileList: FileList | File[], fromFolder = false) {
    // Während einer Übertragung bleibt die Warteschlange fest.
    if (running || preparing) return;
    // Copy now: an <input>'s FileList is live and gets emptied by the `value = ""` reset in
    // onChange, which runs before React invokes the state updater below.
    const all = Array.from(fileList);
    const candidate = (file: File) => isGalleryCandidate(file, { videosEnabled: videoUploadsEnabled });
    const added = all.filter((file) => !fromFolder || candidate(file));
    if (fromFolder) ignoredFiles.current = [...ignoredFiles.current, ...all.filter((file) => !candidate(file) && !file.name.startsWith("."))];
    setSelectedFiles((current) => [...current, ...added]);
    setLocalFileStates([]);
    setError(null);
  }

  function removeFile(index: number) {
    setSelectedFiles((current) => current.filter((_, i) => i !== index));
    setLocalFileStates([]);
  }

  // A ZIP is only a carrier for images - the backend judges its entries once it opens it.
  // A Live Photo's clip (IMG_1.MOV next to IMG_1.HEIC) is part of that photo, not a file of its own -
  // neither for the Abgabe's rules nor for the count on the button.
  const clipIndexes = useMemo(() => new Set(pairLiveClips(files.map(livePairName)).values()), [files]);
  const photoCount = files.length - clipIndexes.size;
  // Einzelne Videos (kein gleichnamiges Bild in der Auswahl) - eigene Grenze und Hinweise.
  const videoSet = useMemo(() => videoIndexes(files, clipIndexes), [files, clipIndexes]);
  const showVideoHints = videoUploadsEnabled && videoSet.size > 0;
  const sizeProblem = photoUploadProblem(files, clipIndexes, { videosEnabled: videoUploadsEnabled });
  const ruleProblems = sizeProblem ? [problemText(sizeProblem, t)] : [];

  const totalBytes = files.reduce((sum, file) => sum + file.size, 0);
  const uploadPercent = progress && progress.total > 0 ? Math.min(100, Math.round((progress.loaded / progress.total) * 100)) : null;
  // All bytes are out, but the server is still staging the upload and queueing the job.
  const transferDone = progress !== null && progress.loaded >= progress.total;

  // The multipart body carries the batch's files back to back in queue order, so each file's
  // share of the transferred bytes follows from its offset within the current batch
  // (boundaries/headers are negligible next to it).
  function fileSentBytes(index: number): number {
    if (!progress || !batchInfo) return 0;
    const position = batchInfo.indexes.indexOf(index);
    if (position < 0) return 0;
    const offset = batchInfo.indexes.slice(0, position).reduce((sum, member) => sum + files[member].size, 0);
    return Math.max(0, Math.min(files[index].size, progress.loaded - offset));
  }

  async function handleUpload() {
    if (selectedFiles.length === 0 || running || preparing || ruleProblems.length > 0) return;
    setError(null);
    setLocalFileStates([]);
    setPreparing(true);
    try {
      // Laufende Analyse abwarten (bereits analysierte Dateien liegen im Cache).
      if (analysisRun.current) await analysisRun.current.catch(() => undefined);
    } finally {
      setPreparing(false);
    }
    // Dialog in der Zwischenzeit geschlossen: nichts starten.
    if (!mounted.current) return;
    const estimate = showEstimate && estimatedDate ? estimatedDate : null;
    // Nur Referenzen auf die gewählten File-Objekte, keine Kopien (Speicher).
    store.start({
      files: selectedFiles,
      analyses: selectedFiles.map((file) => analysisCache.current.get(file)),
      estimatedTakenOn: estimate,
      includeGps,
      ignored: ignoredFiles.current.map((file) => ({ name: file.name, size: file.size, code: "unsupported_format" })),
    });
  }

  // ✕/Abbrechen: während der Übertragung Rückfrage (Standard «Im Hintergrund weiter»).
  async function handleCancel() {
    if (running) {
      const choice = await requestCancel();
      if (choice === "background") onClose();
      return;
    }
    onClose();
  }

  function fileStatusLabel(index: number, file: File): string {
    const state = states[index] ?? "ready";
    if (state === "skipped") return t("statusSkipped");
    if (state === "metadata_updated") return t("statusMetadataUpdated");
    if (state === "waiting") return t("statusWaiting");
    if (state === "failed") return t("statusFailed");
    if (state === "uploaded") return t("statusUploaded");
    if (state === "uploading") {
      if (transferDone) return t("statusUploaded");
      return progress ? t("statusUploadingProgress", { sent: formatFileSize(fileSentBytes(index), locale), total: formatFileSize(file.size, locale) }) : t("statusUploading");
    }
    if (clipIndexes.has(index)) return t("statusClip");
    if (videoSet.has(index)) return t("statusVideo");
    const analysis = analyses[index];
    if (analysis?.kind === "image" && analysis.captureDate === "missing") return t("statusReadyNoDate");
    if (analysis?.kind === "image" && analysis.captureDate === "unknown") return t("statusReadyUnchecked");
    return t("statusReady");
  }

  const busy = running || checking;
  const transferred = running && transfer ? transferredFileCount(transfer) : 0;

  return (
    <Modal
      open
      title={t("title")}
      description={videoUploadsEnabled ? t("descriptionWithVideos") : t("description")}
      onClose={handleCancel}
      // Escape während der Übertragung: nur ausblenden, der Upload läuft weiter (nie abbrechen).
      onEscape={() => (running ? onClose() : busy ? undefined : selectedFiles.length ? handleUpload() : onClose())}
      className="gallery-upload-modal"
    >
      <div className="gallery-upload">
        <div className="gallery-upload-scroll">
          <p className="muted gallery-upload-help">
            {t("helpLabel")}{" "}
            <HelpPopover topic={t("helpTopic")} docs={{ page: "fotos", anchor: "hochladen" }}>{t("help")}</HelpPopover>
          </p>
          {running && <StatusBanner tone="neutral" message={tBg("keepTabHint")} />}

          <div
            className={`gallery-upload-dropzone${isDragging ? " gallery-upload-dropzone-active" : ""}`}
            onDragOver={(event) => {
              event.preventDefault();
              setIsDragging(true);
            }}
            onDragLeave={() => setIsDragging(false)}
            onDrop={(event) => {
              event.preventDefault();
              setIsDragging(false);
              // Ordner werden rekursiv aufgeklappt (nur Bilder, HEIC, Live-Clips und ZIPs).
              void filesFromDataTransfer(event.dataTransfer).then(({ files, fromFolder }) => {
                if (files.length > 0) addFiles(files, fromFolder);
              });
            }}
            onClick={() => inputRef.current?.click()}
            role="button"
            tabIndex={0}
          >
            <input
              ref={inputRef}
              type="file"
              multiple
              accept={videoUploadsEnabled ? GALLERY_UPLOAD_ACCEPT_WITH_VIDEOS : GALLERY_UPLOAD_ACCEPT}
              hidden
              onChange={(event) => {
                if (event.target.files) addFiles(event.target.files);
                event.target.value = "";
              }}
            />
            <span className="gallery-upload-dropzone-badge">
              <UploadIcon />
            </span>
            <p className="gallery-upload-dropzone-title">
              {isDragging ? t("dropActive") : t("dropHint")}
            </p>
            <input
              ref={folderInputRef}
              type="file"
              multiple
              hidden
              {...{ webkitdirectory: "" }}
              onChange={(event) => {
                if (event.target.files) addFiles(event.target.files, true);
                event.target.value = "";
              }}
            />
            <p className="muted">
              {t("orText")} <span className="gallery-upload-browse">{t("browse")}</span>
              {" · "}
              <button
                type="button"
                className="gallery-upload-folder"
                onClick={(event) => {
                  event.stopPropagation();
                  folderInputRef.current?.click();
                }}
              >
                {t("browseFolder")}
              </button>
            </p>
            <div className="gallery-upload-formats" aria-label={t("formatsAriaLabel")}>
              {["JPG", "PNG", "GIF", "WebP", "BMP", "TIFF", "HEIC", "Live Photo", ...(videoUploadsEnabled ? ["MP4", "MOV"] : []), "ZIP"].map((format) => (
                <span key={format}>{format}</span>
              ))}
            </div>
          </div>
          <label className="checkbox-row gallery-upload-gps">
            <input type="checkbox" checked={includeGps} onChange={(event) => setIncludeGps(event.target.checked)} disabled={busy} />
            {t("includeGps")}
          </label>

          <div>
            <div className="gallery-upload-queue-heading">
              <span className="gallery-upload-label">{t("queueHeading")}</span>
              <span className="gallery-upload-count">
                {t("queueCount", { count: files.length })}
              </span>
            </div>
            {files.length === 0 ? (
              <p className="gallery-upload-empty">{t("queueEmpty")}</p>
            ) : (
              <ul className="gallery-upload-file-list">
                {files.map((file, index) => (
                  <li key={`${file.name}-${index}`}>
                    <div className="gallery-upload-thumbnail">
                      {previews[index]?.startsWith("blob:") ? (
                        // Nur eigene Objekt-URLs (URL.createObjectURL), nie Text aus der Dateiauswahl
                        <img src={previews[index] ?? undefined} alt="" />
                      ) : (
                        <div className="gallery-upload-thumbnail-fallback">
                          {isLiveClipName(file.name) ? <ClipIcon /> : <ZipIcon />}
                        </div>
                      )}
                    </div>
                    <div className="gallery-upload-file-details">
                      <div className="gallery-upload-file-heading">
                        <span className="gallery-upload-file-name" title={file.name}>{file.name}</span>
                        <span className="muted">{formatFileSize(file.size, locale)}</span>
                      </div>
                      <span className="gallery-upload-file-status">{fileStatusLabel(index, file)}</span>
                      {states[index] === "uploading" && (progress && !transferDone
                        ? <progress className="gallery-upload-progress" value={fileSentBytes(index)} max={file.size || 1} />
                        : <progress className="gallery-upload-progress" />)}
                    </div>
                    <button
                      type="button"
                      className="gallery-upload-remove"
                      onClick={() => removeFile(index)}
                      disabled={busy}
                      aria-label={t("removeAriaLabel", { name: file.name })}
                    >
                      <CloseIcon />
                    </button>
                  </li>
                ))}
              </ul>
            )}
          </div>

          {analyzing && analysisProgress && (
            <div className="gallery-upload-analysis" role="status">
              <span>{t("analysisProgress", { done: analysisProgress.done, total: analysisProgress.total })}</span>
              <progress className="gallery-upload-progress" value={analysisProgress.done} max={analysisProgress.total || 1} />
            </div>
          )}

          {showEstimate && (
            <div className="gallery-upload-estimate">
              {missingDateCount > 0 && <p className="gallery-upload-estimate-hint">{t("estimate.missingHint", { count: missingDateCount })}</p>}
              {uncheckedCount > 0 && <p className="gallery-upload-estimate-hint">{t("estimate.uncheckedHint", { count: uncheckedCount })}</p>}
              {zipCount > 0 && <p className="gallery-upload-estimate-hint">{t("estimate.zipHint")}</p>}
              <label className="field-stack">
                <span className="field-label">{t("estimate.label")}</span>
                <DateInput value={estimatedDate} onChange={setEstimatedDate} max={todayIso()} disabled={busy} />
                <span className="field-help">
                  {estimatedDate ? t("estimate.helpSet", { date: formatDateInputValue(estimatedDate) }) : t("estimate.help")}
                </span>
              </label>
            </div>
          )}

          {hasLargeZip(files) && <StatusBanner tone="neutral" message={t("largeZipHint")} />}
          {showVideoHints && hasLargeVideo(files, clipIndexes) && <StatusBanner tone="neutral" message={t("largeVideoHint")} />}
          {showVideoHints && <StatusBanner tone="neutral" message={t("videoAudioHint")} />}
          {ruleProblems.length > 0 && <p className="form-error-banner">{ruleProblems.join(" · ")}</p>}
          {error && <p className="form-error-banner">{error}</p>}
        </div>

        <div className="gallery-upload-footer">
          <span className="gallery-upload-summary" role="status" aria-live="polite">
            {uploading && transfer ? tBg("indicatorTransfer", { done: transferred, total: transfer.uploadTotal }) : t("summaryCount", { count: files.length })}
            {files.length > 0
              ? progress && !transferDone
                ? ` · ${t("summaryProgress", { sent: formatFileSize(progress.loaded, locale), total: formatFileSize(progress.total, locale) })}`
                : ` · ${formatFileSize(totalBytes, locale)}`
              : ""}
            {batchInfo && batchInfo.total > 1 ? ` · ${t("batchProgress", { current: batchInfo.current, total: batchInfo.total })}` : ""}
          </span>
          <div className="gallery-upload-actions">
            <button type="button" className="button-ghost" onClick={() => void handleCancel()}>
              {t("cancel")}
            </button>
            {running ? (
              // Während der Übertragung: nur die Ansicht schliessen, der Upload läuft weiter.
              <button type="button" className="button-secondary gallery-upload-minimize" onClick={onClose}>
                {tBg("continueInBackground")}
                {uploading && uploadPercent !== null && !transferDone ? ` · ${uploadPercent} %` : ""}
              </button>
            ) : (
            <button
              type="button"
              className="button-secondary"
              onClick={() => void handleUpload()}
              disabled={busy || selectedFiles.length === 0 || ruleProblems.length > 0}
            >
              {checking
                ? t("checkingPlain")
                : selectedFiles.length > 0
                    ? videoSet.size > 0 ? t("uploadCountMedia", { count: photoCount }) : t("uploadCount", { count: photoCount })
                    : t("uploadPlain")}
            </button>
            )}
          </div>
        </div>
      </div>
    </Modal>
  );
}
