"use client";

import { useRef, useState } from "react";
import { useLocale, useTranslations } from "next-intl";

import { StatusBanner } from "@/components/ui/status-banner";
import { useConfirm } from "@/contexts/confirm-context";
import { useToast } from "@/contexts/toast-context";
import { browserApiFetch, browserApiUpload, LONG_RUNNING_TIMEOUT_MS } from "@/lib/api/client";
import {
  apiErrorCode,
  chunk,
  pathedFromDataTransfer,
  pathedFromInput,
  type CloudProvider,
  type CloudProviderKey,
  type ImportJob,
  type ImportSource,
  type PathedFile,
} from "@/lib/files/file-import";
import { formatFileSize, formatInteger } from "@/lib/utils/format";

import { DEFAULT_SETTINGS, settingsBody } from "./import-basic-settings";
import { ImportIcon, ImportSourceMark } from "./import-source-mark";

const MANIFEST_CHUNK = 5000;
const MAX_FOLDER_FILES = 50_000;
// Ein ZIP-Upload kann bei 10 GB lange dauern - wie beim Galerie-Upload.
const ARCHIVE_TIMEOUT_MS = 6 * 60 * 60 * 1000;

type Props = {
  providers: CloudProvider[];
  /** Gewählte Kachel (vor dem Anlegen des Auftrags; die Seitenleiste zeigt sie mit). */
  source: ImportSource;
  onSourceChange: (source: ImportSource) => void;
  job: ImportJob | null;
  blocked: boolean;
  onJob: (job: ImportJob) => void;
  onFiles: (files: PathedFile[]) => void;
  onCancelled: () => void | Promise<void>;
};

export function ImportSourceStep({ providers, source, onSourceChange, job, blocked, onJob, onFiles, onCancelled }: Props) {
  const t = useTranslations("fileImport");
  const locale = useLocale();
  const showToast = useToast();
  const confirm = useConfirm();
  const [busy, setBusy] = useState(false);
  const [progress, setProgress] = useState<number | null>(null);
  const [isDragging, setIsDragging] = useState(false);
  const zipInput = useRef<HTMLInputElement>(null);
  const folderInput = useRef<HTMLInputElement>(null);

  function errorText(error: unknown): string {
    const code = apiErrorCode(error);
    return code && t.has(`errors.${code}`) ? t(`errors.${code}`) : error instanceof Error ? error.message : t("errors.generic");
  }

  async function createJob() {
    setBusy(true);
    try {
      const created = await browserApiFetch<ImportJob>("/api/cloud-import/jobs", {
        method: "POST",
        // Grundeinstellungen folgen im Schritt «Regeln & Vorschau» (gehen mit jeder Vorschau mit);
        // das Exportformat der Google-Dokumente geht nur bei Google Drive mit
        body: JSON.stringify({ source, ...settingsBody(source, DEFAULT_SETTINGS) }),
      });
      onJob(created);
    } catch (error) {
      showToast(errorText(error), "error");
    } finally {
      setBusy(false);
    }
  }

  async function uploadArchives(files: File[]) {
    if (!job) return;
    const archives = files.filter((file) => file.name.toLowerCase().endsWith(".zip"));
    if (!archives.length) {
      showToast(t("errors.zip_invalid"), "error");
      return;
    }
    setBusy(true);
    let current = job;
    try {
      for (const archive of archives) {
        const body = new FormData();
        body.append("file", archive);
        setProgress(0);
        current = await browserApiUpload<ImportJob>(`/api/cloud-import/uploads/${current.id}/archive`, body, {
          timeoutMs: ARCHIVE_TIMEOUT_MS,
          onProgress: (loaded, total) => setProgress(total ? Math.round((loaded / total) * 100) : null),
        });
        onJob(current);
      }
      showToast(t("source.archiveAdded", { count: archives.length }), "success");
    } catch (error) {
      showToast(errorText(error), "error");
    } finally {
      setBusy(false);
      setProgress(null);
    }
  }

  async function sendFolder(files: PathedFile[]) {
    if (!job || !files.length) return;
    if (files.length > MAX_FOLDER_FILES) {
      showToast(t("errors.too_many_files", { max: formatInteger(MAX_FOLDER_FILES, locale) }), "error");
      return;
    }
    setBusy(true);
    try {
      onFiles(files);
      const parts = chunk(files, MANIFEST_CHUNK);
      let current = job;
      for (const [index, part] of parts.entries()) {
        setProgress(Math.round((index / parts.length) * 100));
        current = await browserApiFetch<ImportJob>(`/api/cloud-import/jobs/${current.id}/manifest`, {
          method: "POST",
          timeoutMs: LONG_RUNNING_TIMEOUT_MS,
          body: JSON.stringify({
            entries: part.map((entry) => ({
              path: entry.path,
              size: entry.file.size,
              modified_at: entry.file.lastModified ? new Date(entry.file.lastModified).toISOString() : null,
            })),
          }),
        });
      }
      onJob(await finishListing(current));
    } catch (error) {
      showToast(errorText(error), "error");
    } finally {
      setBusy(false);
      setProgress(null);
    }
  }

  async function finishListing(current: ImportJob): Promise<ImportJob> {
    return browserApiFetch<ImportJob>(`/api/cloud-import/jobs/${current.id}/finish-listing`, { method: "POST" });
  }

  async function handleContinue() {
    if (!job) return;
    setBusy(true);
    try {
      onJob(await finishListing(job));
    } catch (error) {
      showToast(errorText(error), "error");
    } finally {
      setBusy(false);
    }
  }

  async function handleCancel() {
    if (!job) return;
    const ok = await confirm({ tone: "danger", message: t("cancel.draftConfirm"), confirmLabel: t("cancel.label") });
    if (!ok) return;
    try {
      await browserApiFetch(`/api/cloud-import/jobs/${job.id}/cancel`, { method: "POST" });
      await onCancelled();
    } catch (error) {
      showToast(errorText(error), "error");
    }
  }

  if (!job) {
    const cloud = providers.some((provider) => provider.key === source);
    return (
      <section className="section-card file-import-card" aria-labelledby="file-import-source-title">
        <h2 className="section-title file-import-card-title" id="file-import-source-title">{t("source.title")}</h2>
        {blocked ? <StatusBanner tone="warning" message={t("errors.import_active")} /> : null}
        <div className="file-import-source-groups" role="radiogroup" aria-labelledby="file-import-source-title">
          {providers.length ? (
            <div className="file-import-source-group">
              <div className="file-import-source-group-head">
                <h3 className="file-import-eyebrow">{t("source.cloudGroup")}</h3>
                <span className="file-import-source-promise">
                  <ImportIcon name="shield" />
                  {t("source.cloudPromise")}
                </span>
              </div>
              <div className="file-import-source-tiles">
                {/* Cloud-Anbieter nur, wenn konfiguriert (Backend liefert nur angebotene) */}
                {providers.map((provider) => (
                  <button
                    key={provider.key}
                    type="button"
                    role="radio"
                    aria-checked={source === provider.key}
                    className={source === provider.key ? "file-import-tile file-import-tile-selected" : "file-import-tile"}
                    onClick={() => onSourceChange(provider.key)}
                  >
                    <span className="file-import-tile-head">
                      <ImportSourceMark source={provider.key} />
                      <span className="file-import-tile-name">
                        <span className="file-import-tile-title">{t(`source.provider.${provider.key}`)}</span>
                        <span className="file-import-tile-sub">{t(`source.providerSub.${provider.key}`)}</span>
                      </span>
                    </span>
                    <span className="file-import-tile-text">{t(`source.providerHint.${provider.key}`)}</span>
                    <span className="file-import-chips">
                      {CHIPS[provider.key].map((chip) => (
                        <span key={chip} className="file-import-chip">{t(`source.chips.${chip}`)}</span>
                      ))}
                    </span>
                  </button>
                ))}
              </div>
            </div>
          ) : null}
          <div className="file-import-source-group">
            <h3 className="file-import-eyebrow">{t("source.deviceGroup")}</h3>
            <div className="file-import-source-tiles file-import-source-tiles-device">
              {(["zip", "folder"] as const).map((value) => (
                <button
                  key={value}
                  type="button"
                  role="radio"
                  aria-checked={source === value}
                  className={source === value ? "file-import-tile file-import-tile-device file-import-tile-selected" : "file-import-tile file-import-tile-device"}
                  onClick={() => onSourceChange(value)}
                >
                  <span className="file-import-tile-icon" aria-hidden="true"><ImportIcon name={value === "zip" ? "zip" : "upFolder"} /></span>
                  <span className="file-import-tile-name">
                    <span className="file-import-tile-title">{t(`source.${value}`)}</span>
                    <span className="file-import-tile-text">{t(`source.${value}Hint`)}</span>
                  </span>
                </button>
              ))}
            </div>
          </div>
        </div>
        {providers.length ? null : <p className="field-help">{t("source.cloudHint")}</p>}
        <div className="file-import-card-foot">
          <span className="field-help file-import-limits">{t("source.limits")}</span>
          <button type="button" className="button-primary" disabled={busy || blocked} onClick={() => void createJob()}>
            {cloud ? t("source.nextCloud", { provider: t(`source.providerShort.${source}`) }) : t(`source.nextUpload.${source}`)}
            <ImportIcon name="chevron" />
          </button>
        </div>
      </section>
    );
  }

  const isZip = job.source === "zip";
  return (
    <section
      className="section-card file-import-card"
      aria-labelledby="file-import-upload-title"
      onDragOver={(event) => { event.preventDefault(); setIsDragging(true); }}
      onDragLeave={() => setIsDragging(false)}
      onDrop={(event) => {
        event.preventDefault();
        setIsDragging(false);
        if (busy) return;
        if (isZip) void uploadArchives(Array.from(event.dataTransfer.files));
        else void pathedFromDataTransfer(event.dataTransfer, MAX_FOLDER_FILES + 1).then(sendFolder);
      }}
    >
      <div className="file-import-status-head">
        <ImportSourceMark source={job.source} size="lg" />
        <div>
          <h2 className="section-title file-import-card-title" id="file-import-upload-title">{t(isZip ? "source.uploadZipTitle" : "source.uploadFolderTitle")}</h2>
          <p className="muted">{t(isZip ? "source.uploadZipHint" : "source.uploadFolderHint")}</p>
        </div>
      </div>
      <div className={isDragging ? "file-import-drop file-import-drop-active" : "file-import-drop"}>
        <ImportIcon name={isZip ? "zip" : "upFolder"} className="file-import-drop-icon" />
        <p>{t(isZip ? "source.dropZip" : "source.dropFolder")}</p>
        <input
          ref={zipInput}
          type="file"
          accept=".zip,application/zip"
          multiple
          hidden
          onChange={(event) => {
            if (event.target.files) void uploadArchives(Array.from(event.target.files));
            event.target.value = "";
          }}
        />
        <input
          ref={folderInput}
          type="file"
          multiple
          hidden
          {...{ webkitdirectory: "" }}
          onChange={(event) => {
            if (event.target.files) void sendFolder(pathedFromInput(event.target.files));
            event.target.value = "";
          }}
        />
        <button
          type="button"
          className="button-secondary"
          disabled={busy}
          onClick={() => (isZip ? zipInput.current : folderInput.current)?.click()}
        >
          {t(isZip ? "source.chooseZip" : "source.chooseFolder")}
        </button>
      </div>
      {progress !== null ? (
        <progress className="gallery-upload-progress" max={100} value={progress} aria-label={t("source.progress")} />
      ) : busy ? (
        <progress className="gallery-upload-progress" aria-label={t("source.progress")} />
      ) : null}
      {job.total_items > 0 ? (
        <p className="file-import-listing-summary" aria-live="polite">
          {t("source.listed", {
            count: job.total_items,
            size: formatFileSize(job.total_bytes, locale),
            archives: job.archives,
          })}
          {job.takeout ? ` ${t("source.takeoutDetected")}` : null}
        </p>
      ) : null}
      <div className="file-import-card-foot">
        <button type="button" className="button-ghost" disabled={busy} onClick={() => void handleCancel()}>
          {t("cancel.label")}
        </button>
        {isZip ? (
          <button type="button" className="button-primary" disabled={busy || job.total_items === 0} onClick={() => void handleContinue()}>
            {t("source.toRules")}
            <ImportIcon name="chevron" />
          </button>
        ) : null}
      </div>
    </section>
  );
}

const CHIPS: Record<CloudProviderKey, string[]> = {
  microsoft: ["folders", "imagesDocs"],
  dropbox: ["folders", "imagesDocs"],
  webdav: ["folders", "appPassword"],
  google_drive: ["singleFiles", "max200"],
  google_photos: ["photosOnly", "googleSelection"],
};
