"use client";

import { useRef, useState } from "react";
import { useLocale, useTranslations } from "next-intl";

import { findUploadRuleProblems, UploadTargetFields, useUploadTarget } from "./upload-target-fields";
import { Modal } from "@/components/ui/modal";
import { TagInput } from "@/components/ui/tag-input";
import { browserApiFetch, browserApiUpload } from "@/lib/api/client";
import { completeUploadJob, openUploadJob, reportClientRejections, targetFromForm } from "@/lib/uploads/upload-jobs";
import { hashForPrecheck, needsUpload, precheckToFileResult, precheckUploads } from "@/lib/image-analysis/precheck";
import { formatFileSize } from "@/lib/utils/format";
import { DocumentUploadResult, UploadFileResult } from "@/types/api";

// Mirrors DOCUMENT_UPLOAD_EXTENSIONS in backend/app/services/upload_pipeline.py - the backend
// re-checks every file's actual content, this list only spares a pointless round trip.
const DOCUMENT_EXTENSIONS = [
  ".pdf", ".doc", ".docx", ".xls", ".xlsx", ".ppt", ".pptx", ".odt", ".ods", ".odp", ".rtf", ".txt", ".csv", ".md", ".zip",
];
const DOCUMENT_FORMATS = ["PDF", "Word", "Excel", "PowerPoint", "ODF", "RTF", "TXT", "CSV", "ZIP"];
const IMAGE_EXTENSIONS = [".jpg", ".jpeg", ".png", ".gif", ".webp", ".bmp", ".tif", ".tiff"];

function extensionOf(name: string): string {
  const dot = name.lastIndexOf(".");
  return dot === -1 ? "" : name.slice(dot).toLowerCase();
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

function DocumentIcon() {
  return (
    <svg viewBox="0 0 24 24" fill="none" aria-hidden="true" width="22" height="22" stroke="currentColor" strokeWidth="1.5" strokeLinejoin="round">
      <path d="M14 3H7a2 2 0 0 0-2 2v14a2 2 0 0 0 2 2h10a2 2 0 0 0 2-2V8l-5-5z" />
      <path d="M14 3v5h5" />
    </svg>
  );
}

// Splits candidates into the ones a document upload takes and an error text for the rest
// (null when nothing was rejected). `t` is the "files" translator, threaded in since this is a
// plain function outside the component (see app-shell-nav.ts::formatRoleLabel for the pattern).
function partitionDocuments(candidates: File[], t: (key: string, values?: Record<string, string | number | Date>) => string): { accepted: File[]; error: string | null } {
  const accepted = candidates.filter((file) => DOCUMENT_EXTENSIONS.includes(extensionOf(file.name)));
  const rejected = candidates.filter((file) => !accepted.includes(file));
  if (rejected.length === 0) return { accepted, error: null };
  if (rejected.every((file) => IMAGE_EXTENSIONS.includes(extensionOf(file.name)))) {
    return { accepted, error: t("partition.imagesHint") };
  }
  return { accepted, error: t("partition.unsupported", { names: rejected.map((file) => file.name).join(", ") }) };
}

export function DocumentUploadModal({
  tagSuggestions,
  initialFiles,
  onClose,
  onUploaded,
}: {
  tagSuggestions: string[];
  // Files dropped onto the page before this dialog opened - they start out in the queue.
  initialFiles?: File[];
  onClose: () => void;
  // Fires once at least one file was saved. Unlike the photo upload there is no background
  // job (a document is scanned and stored inside the request itself), so `result` is final -
  // it can still carry per-file `errors` for the files that were rejected.
  onUploaded: (result: DocumentUploadResult) => void;
}) {
  const t = useTranslations("files");
  const locale = useLocale();
  const [initial] = useState(() => partitionDocuments(initialFiles ?? [], t));
  // Vom Browser abgelehnte Dateien (Typ) - im Upload-Verlauf gemeldet und gekennzeichnet (E-14)
  const rejectedFiles = useRef<File[]>((initialFiles ?? []).filter((file) => !initial.accepted.includes(file)));
  const [selectedFiles, setSelectedFiles] = useState<File[]>(initial.accepted);
  const [tagsValue, setTagsValue] = useState("");
  const [isDragging, setIsDragging] = useState(false);
  const [uploading, setUploading] = useState(false);
  // Byte-Fortschritt der Übertragung (wie im Foto-Upload) - danach folgt die Prüfung auf dem Server.
  const [progress, setProgress] = useState<{ loaded: number; total: number } | null>(null);
  const [error, setError] = useState<string | null>(initial.error);
  const inputRef = useRef<HTMLInputElement>(null);
  const target = useUploadTarget();

  function addFiles(fileList: FileList | File[]) {
    // Copy now: an <input>'s FileList is live and gets emptied by the `value = ""` reset in
    // onChange, which runs before React invokes the state updater below.
    const all = Array.from(fileList);
    const { accepted, error: rejectedError } = partitionDocuments(all, t);
    rejectedFiles.current = [...rejectedFiles.current, ...all.filter((file) => !accepted.includes(file))];
    setSelectedFiles((current) => [...current, ...accepted]);
    setError(rejectedError);
  }

  function removeFile(index: number) {
    setSelectedFiles((current) => current.filter((_, i) => i !== index));
  }

  const totalBytes = selectedFiles.reduce((sum, file) => sum + file.size, 0);
  // Re-derived on every render (not only when a file is added) since the Abgabe - and with it
  // the rules - can also be picked after the files were queued.
  const ruleProblems = findUploadRuleProblems(selectedFiles, target.rules, t);
  const acceptedExtensions = target.rules?.allowedExtensions.length
    ? DOCUMENT_EXTENSIONS.filter((extension) => target.rules?.allowedExtensions.includes(extension.slice(1)))
    : DOCUMENT_EXTENSIONS;

  async function handleUpload() {
    if (selectedFiles.length === 0 || uploading || target.incomplete || ruleProblems.length > 0) return;
    setUploading(true);
    setError(null);
    let uploadJobId: string | null = null;
    try {
      // Ein Vorgang im Upload-Verlauf für Vorab-Abgleich, Upload und vom Browser abgelehnte Dateien
      uploadJobId = await openUploadJob("document", {
        ...targetFromForm((form) => target.appendTo(form)),
        tags: tagsValue.split(",").map((tag) => tag.trim()).filter(Boolean),
      });
      await reportClientRejections(uploadJobId, rejectedFiles.current.map((file) => ({ name: file.name, size: file.size, code: "unsupported_format" })));
      rejectedFiles.current = [];
      // Vorab-Abgleich per SHA-256: im Mandanten schon vorhandene Dokumente nicht übertragen.
      // Ohne Antwort des Servers (Fehler) wird einfach alles normal hochgeladen.
      const hashes = await Promise.all(selectedFiles.map((file) => hashForPrecheck(file)));
      const precheck = await precheckUploads(
        selectedFiles.map((file, index) => ({ index, file, analysis: hashes[index] })),
        { context: "document", uploadJobId },
      );
      const skipped: UploadFileResult[] = [];
      const toUpload = selectedFiles.filter((file, index) => {
        const known = precheck?.get(index);
        if (known && !needsUpload(known)) {
          skipped.push(precheckToFileResult(file.name, known));
          return false;
        }
        return true;
      });
      if (toUpload.length === 0) {
        onUploaded({ items: [], errors: [], file_results: skipped, upload_job_id: uploadJobId });
        onClose();
        return;
      }
      const body = new FormData();
      toUpload.forEach((file) => body.append("files", file));
      body.append("tags", tagsValue);
      target.appendTo(body);
      if (uploadJobId) body.append("upload_job_id", uploadJobId);
      // XHR statt fetch, damit grosse PDFs einen Byte-Fortschritt zeigen (Audit Dateien/Fotos).
      // 5 Minuten wie bisher: ein Stapel grosser Dokumente plus Virenprüfung.
      setProgress(null);
      const response = await browserApiUpload<DocumentUploadResult>("/api/files/document-uploads", body, {
        timeoutMs: 300_000,
        onProgress: (loaded, total) => setProgress({ loaded, total }),
      });
      const result = response && skipped.length ? { ...response, file_results: [...skipped, ...(response.file_results ?? [])] } : response;
      if (!result || (result.items.length === 0 && skipped.length === 0 && !(result.file_results ?? []).some((entry) => entry.status === "skipped"))) {
        // Nothing was saved: stay open so the reasons stay readable next to the queue.
        setError(result?.errors.join(" · ") || t("errors.uploadFailed"));
        return;
      }
      onUploaded(result);
      onClose();
    } catch (err: unknown) {
      setError(err instanceof Error ? err.message : t("errors.uploadFailed"));
    } finally {
      void completeUploadJob(uploadJobId);
      setUploading(false);
      setProgress(null);
    }
  }

  return (
    <Modal
      open
      title={t("modal.title")}
      description={t("modal.description")}
      onClose={onClose}
      onEscape={() => selectedFiles.length ? handleUpload() : onClose()}
      className="gallery-upload-modal"
    >
      <div className="gallery-upload">
        <div className="gallery-upload-scroll">
          <UploadTargetFields target={target} />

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
              if (event.dataTransfer.files.length > 0) addFiles(event.dataTransfer.files);
            }}
            onClick={() => inputRef.current?.click()}
            onKeyDown={(event) => {
              if (event.target === event.currentTarget && (event.key === "Enter" || event.key === " ")) {
                event.preventDefault();
                inputRef.current?.click();
              }
            }}
            role="button"
            tabIndex={0}
          >
            <input
              ref={inputRef}
              type="file"
              multiple
              accept={acceptedExtensions.join(",")}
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
              {isDragging ? t("dropzone.releaseToUpload") : t("dropzone.dragHint")}
            </p>
            <p className="muted">
              {t("dropzone.orText")} <span className="gallery-upload-browse">{t("dropzone.browse")}</span>
            </p>
            <div className="gallery-upload-formats" aria-label={t("dropzone.formatsAriaLabel")}>
              {DOCUMENT_FORMATS.map((format) => (
                <span key={format}>{format}</span>
              ))}
            </div>
          </div>

          <div>
            <div className="gallery-upload-queue-heading">
              <span className="gallery-upload-label">{t("queue.heading")}</span>
              <span className="gallery-upload-count">
                {selectedFiles.length === 0
                  ? t("queue.countNone")
                  : t("queue.count", { count: selectedFiles.length })}
              </span>
            </div>
            {selectedFiles.length === 0 ? (
              <p className="gallery-upload-empty">{t("queue.empty")}</p>
            ) : (
              <ul className="gallery-upload-file-list">
                {selectedFiles.map((file, index) => (
                  <li key={`${file.name}-${index}`}>
                    <div className="gallery-upload-thumbnail">
                      <div className="gallery-upload-thumbnail-fallback">
                        <DocumentIcon />
                      </div>
                    </div>
                    <div className="gallery-upload-file-details">
                      <div className="gallery-upload-file-heading">
                        <span className="gallery-upload-file-name" title={file.name}>{file.name}</span>
                        <span className="muted">{formatFileSize(file.size, locale)}</span>
                      </div>
                      <span className="gallery-upload-file-status">
                        {uploading ? t("queue.uploading") : t("queue.ready")}
                      </span>
                      {uploading && (progress && progress.loaded < progress.total
                        ? <progress className="gallery-upload-progress" value={progress.loaded} max={progress.total || 1} />
                        : <progress className="gallery-upload-progress" />)}
                    </div>
                    <button
                      type="button"
                      className="gallery-upload-remove"
                      onClick={() => removeFile(index)}
                      disabled={uploading}
                      aria-label={t("queue.removeFile", { name: file.name })}
                    >
                      <CloseIcon />
                    </button>
                  </li>
                ))}
              </ul>
            )}
          </div>

          <div className="gallery-upload-tags">
            <span className="gallery-upload-label">{t("tags.label")}</span>
            <TagInput value={tagsValue} onChange={setTagsValue} suggestions={tagSuggestions} placeholder={t("tags.placeholder")} />
          </div>

          {ruleProblems.length > 0 && <p className="form-error-banner">{ruleProblems.join(" · ")}</p>}
          {error && <p className="form-error-banner">{error}</p>}
        </div>

        <div className="gallery-upload-footer">
          <span className="gallery-upload-summary" role="status" aria-live="polite">
            {t("footer.summary", { count: selectedFiles.length })}
            {selectedFiles.length > 0
              ? progress && progress.loaded < progress.total
                ? ` · ${t("footer.progress", { sent: formatFileSize(progress.loaded, locale), total: formatFileSize(progress.total, locale) })}`
                : ` · ${formatFileSize(totalBytes, locale)}`
              : ""}
          </span>
          <div className="gallery-upload-actions">
            <button type="button" className="button-ghost" onClick={onClose} disabled={uploading}>
              {t("footer.cancel")}
            </button>
            <button
              type="button"
              className="button-secondary"
              onClick={() => void handleUpload()}
              disabled={uploading || selectedFiles.length === 0 || target.incomplete || ruleProblems.length > 0}
            >
              {uploading
                ? t("footer.uploading")
                : selectedFiles.length > 0
                  ? t("footer.uploadCount", { count: selectedFiles.length })
                  : t("footer.upload")}
            </button>
          </div>
        </div>
      </div>
    </Modal>
  );
}
