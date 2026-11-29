"use client";

import { type CSSProperties, type MutableRefObject, useCallback, useEffect, useRef, useState } from "react";
import { useLocale, useTranslations } from "next-intl";

import { Badge } from "@/components/ui/badge";
import { Modal } from "@/components/ui/modal";
import { StatusBanner } from "@/components/ui/status-banner";
import { useConfirm } from "@/contexts/confirm-context";
import { useToast } from "@/contexts/toast-context";
import { browserApiFetch, browserApiUpload } from "@/lib/api/client";
import {
  apiErrorCode,
  importProgress,
  isCloudSource,
  normalizeImportPath,
  pathedFromInput,
  uploadBatches,
  startCloudLogin,
  type CloudProvider,
  type CloudProviderKey,
  type ImportJob,
  type PathedFile,
  usesCredentials,
} from "@/lib/files/file-import";
import { formatFileSize, formatInteger, formatTime } from "@/lib/utils/format";

import { ImportSourceMark } from "./import-source-mark";
import { ImportWebdavForm } from "./import-webdav-form";

const POLL_MS = 3000;
const BATCH_FILES = 20;
const BATCH_BYTES = 200 * 1024 * 1024;
const BUSY_RETRY_MS = 10_000;
const UPLOAD_TIMEOUT_MS = 30 * 60 * 1000;

type Props = {
  job: ImportJob;
  provider: CloudProvider | null;
  onJob: (job: ImportJob) => void;
  folderFiles: MutableRefObject<Map<string, File>>;
  onFiles: (files: PathedFile[]) => void;
};

function wait(ms: number) {
  return new Promise((resolve) => window.setTimeout(resolve, ms));
}

export function ImportProgress({ job, provider, onJob, folderFiles, onFiles }: Props) {
  const t = useTranslations("fileImport");
  const locale = useLocale();
  const showToast = useToast();
  const confirm = useConfirm();
  const [uploading, setUploading] = useState(false);
  const [missing, setMissing] = useState(0);
  const [uploadedBytes, setUploadedBytes] = useState(0);
  // WebDAV: Passwort neu eingeben statt OAuth-Anmeldung
  const [reenter, setReenter] = useState(false);
  const folderInput = useRef<HTMLInputElement>(null);
  const uploadRun = useRef(false);

  const needsUpload = job.source === "folder" && job.is_owner;

  useEffect(() => {
    let stopped = false;
    const tick = async () => {
      try {
        const next = await browserApiFetch<ImportJob>(`/api/cloud-import/jobs/${job.id}`);
        if (!stopped) onJob(next);
      } catch {
        // Nächster Versuch beim nächsten Takt
      }
    };
    const timer = window.setInterval(() => void tick(), POLL_MS);
    return () => {
      stopped = true;
      window.clearInterval(timer);
    };
  }, [job.id, onJob]);

  const uploadPending = useCallback(async () => {
    if (uploadRun.current) return;
    uploadRun.current = true;
    setUploading(true);
    let notFound = 0;
    try {
      for (;;) {
        const page = await browserApiFetch<{ items: { path: string; size: number }[]; total: number }>(
          `/api/cloud-import/jobs/${job.id}/pending-uploads?offset=${notFound}&limit=500`,
        );
        if (!page.items.length) break;
        const ready: PathedFile[] = [];
        for (const item of page.items) {
          const file = folderFiles.current.get(item.path) ?? folderFiles.current.get(normalizeImportPath(item.path));
          if (file) ready.push({ path: item.path, file });
          else notFound += 1;
        }
        setMissing(notFound);
        if (!ready.length) {
          if (notFound >= page.total) break;
          continue;
        }
        for (const batch of uploadBatches(ready, BATCH_FILES, BATCH_BYTES)) {
          const body = new FormData();
          for (const entry of batch) body.append("files", entry.file, entry.file.name);
          body.append("paths", JSON.stringify(batch.map((entry) => entry.path)));
          for (;;) {
            try {
              await browserApiUpload(`/api/cloud-import/uploads/${job.id}/files`, body, { timeoutMs: UPLOAD_TIMEOUT_MS });
              setUploadedBytes((value) => value + batch.reduce((sum, entry) => sum + entry.file.size, 0));
              break;
            } catch (error) {
              // Zu viele gestagte Dateien: der Server importiert noch - kurz warten
              if (apiErrorCode(error) === "staging_busy") {
                await wait(BUSY_RETRY_MS);
                continue;
              }
              throw error;
            }
          }
        }
      }
    } catch (error) {
      const code = apiErrorCode(error);
      if (code !== "invalid_status") {
        showToast(code && t.has(`errors.${code}`) ? t(`errors.${code}`) : error instanceof Error ? error.message : t("errors.generic"), "error");
      }
    } finally {
      uploadRun.current = false;
      setUploading(false);
    }
  }, [folderFiles, job.id, showToast, t]);

  useEffect(() => {
    if (needsUpload && folderFiles.current.size && job.status !== "cancel_requested") void uploadPending();
    // Nur beim Öffnen bzw. nach neuer Ordnerwahl starten
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [needsUpload, job.id]);

  async function handleCancel() {
    const ok = await confirm({ tone: "danger", message: t("cancel.runningConfirm"), confirmLabel: t("cancel.label") });
    if (!ok) return;
    try {
      onJob(await browserApiFetch<ImportJob>(`/api/cloud-import/jobs/${job.id}/cancel`, { method: "POST" }));
    } catch (error) {
      showToast(error instanceof Error ? error.message : t("errors.generic"), "error");
    }
  }

  async function reconnect() {
    if (usesCredentials(provider)) {
      setReenter(true);
      return;
    }
    try {
      await startCloudLogin(browserApiFetch, job.id, job.source as CloudProviderKey, { tier: job.connection?.tier ?? provider?.default_tier });
    } catch (error) {
      const code = apiErrorCode(error);
      showToast(code && t.has(`errors.${code}`) ? t(`errors.${code}`) : t("errors.generic"), "error");
    }
  }

  const percent = importProgress(job);
  const counts = job.counts;
  const waitingForBrowser = needsUpload && (counts.queued ?? 0) > 0;
  const lostFiles = waitingForBrowser && !uploading && (folderFiles.current.size === 0 || missing > 0);
  const throttledUntil = job.not_before && job.status !== "needs_reauth" && new Date(job.not_before).getTime() > Date.now() ? job.not_before : null;
  const state = job.status === "needs_reauth" ? "reauth" : job.status === "cancel_requested" ? "cancelling" : throttledUntil ? "throttled" : job.status === "queued" ? "queued" : "running";
  const flow = job.source === "zip" ? "zip" : job.source === "folder" ? "folder" : "cloud";
  const tiles = [
    { key: "imported", value: counts.imported ?? 0 },
    { key: "duplicates", value: counts.duplicate ?? 0 },
    { key: "failed", value: counts.failed ?? 0 },
    { key: "open", value: (counts.queued ?? 0) + (counts.staged ?? 0) },
  ] as const;

  return (
    <section className={`section-card file-import-card file-import-run file-import-run-${state}`} aria-live="polite" aria-labelledby="file-import-run-title">
      <div className="file-import-run-head">
        <div
          className="file-import-ring"
          role="img"
          aria-label={t("progress.percent", { percent })}
          style={{ "--file-import-ring": `${percent * 3.6}deg` } as CSSProperties}
        >
          <span className="file-import-ring-inner">
            <strong>{t("progress.percentShort", { percent })}</strong>
            <span>{t("progress.doneLabel")}</span>
          </span>
        </div>
        <div className="file-import-run-text">
          <Badge variant={state === "reauth" ? "danger" : state === "throttled" || state === "cancelling" ? "warning" : "info"} dot>
            {t(`progress.badge.${state}`)}
          </Badge>
          <h2 className="section-title file-import-card-title" id="file-import-run-title">{t(`progress.heading.${state}`)}</h2>
          <p className="muted">
            {state === "throttled"
              ? t("cloud.throttledUntil", { time: formatTime(throttledUntil, locale) })
              : t(`progress.text.${state === "running" || state === "queued" ? flow : state}`)}
          </p>
        </div>
      </div>
      {job.status === "needs_reauth" ? (
        <div className="file-import-reauth">
          {isCloudSource(job.source) ? <ImportSourceMark source={job.source} size="sm" /> : null}
          <p>{t(job.is_owner ? "cloud.needsReauth" : "cloud.needsReauthOther")}</p>
          {job.is_owner ? (
            <button type="button" className="button-primary" onClick={() => void reconnect()}>{t("cloud.reconnect")}</button>
          ) : null}
        </div>
      ) : null}
      <Modal open={reenter && job.status === "needs_reauth"} title={t("cloud.webdav.reenterTitle")} onClose={() => setReenter(false)}>
        <ImportWebdavForm
          jobId={job.id}
          reenter
          onJob={(next) => {
            setReenter(false);
            onJob(next);
          }}
        />
      </Modal>
      <ul className="file-import-tiles">
        {tiles.map((tile) => (
          <li key={tile.key} className="file-import-tile-stat">
            <span className="file-import-tile-stat-label">
              <span className={`file-import-legend-dot file-import-dot-${tile.key}`} aria-hidden="true" />
              {t(`progress.tiles.${tile.key}`)}
            </span>
            <strong>{formatInteger(tile.value, locale)}</strong>
          </li>
        ))}
      </ul>
      <div className="file-import-flow">
        <span className="file-import-flow-title" id="file-import-flow-title">{t("progress.flow.title")}</span>
        <ol className="file-import-flow-list" aria-labelledby="file-import-flow-title">
          {(["load", "scan", "dedupe", "store"] as const).map((entry, index) => (
            <li key={entry}>
              <span className="file-import-flow-number" aria-hidden="true">{String(index + 1).padStart(2, "0")}</span>
              {t(`progress.flow.${entry === "load" ? `load_${flow}` : entry}`)}
            </li>
          ))}
        </ol>
      </div>
      {needsUpload && uploading ? (
        <StatusBanner tone="neutral" message={t("progress.uploading", { size: formatFileSize(uploadedBytes, locale) })} />
      ) : null}
      {lostFiles ? (
        <div className="file-import-reselect">
          <StatusBanner tone="warning" message={t("progress.reselect", { count: formatInteger(counts.queued ?? 0, locale) })} />
          <input
            ref={folderInput}
            type="file"
            multiple
            hidden
            {...{ webkitdirectory: "" }}
            onChange={(event) => {
              if (event.target.files) {
                onFiles(pathedFromInput(event.target.files));
                setMissing(0);
                void uploadPending();
              }
              event.target.value = "";
            }}
          />
          <button type="button" className="button-secondary" onClick={() => folderInput.current?.click()}>
            {t("source.chooseFolder")}
          </button>
        </div>
      ) : null}
      {!needsUpload && job.source === "folder" && (counts.queued ?? 0) > 0 ? (
        <StatusBanner tone="neutral" message={t("progress.waitingForOwner")} />
      ) : null}
      <div className="file-import-card-foot">
        <span className="field-help">{t(job.status === "cancel_requested" ? "progress.cancelling" : "progress.hint")}</span>
        {job.status === "cancel_requested" ? null : (
          <button type="button" className="button-danger" onClick={() => void handleCancel()}>{t("cancel.running")}</button>
        )}
      </div>
    </section>
  );
}
