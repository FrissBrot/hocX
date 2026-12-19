"use client";

import { protectedDownloadHref } from "@/lib/protected-download";
import { useCallback, useEffect, useRef, useState } from "react";
import { useLocale, useTranslations } from "next-intl";

import { ActionIcon } from "@/components/ui/action-icons";
import { ClassificationDialog } from "@/components/classification/classification-dialog";
import { Badge } from "@/components/ui/badge";
import { ClassificationBadge } from "@/components/ui/classification-badge";
import { LoadState } from "@/components/ui/load-state";
import { Modal } from "@/components/ui/modal";
import { StatusBanner } from "@/components/ui/status-banner";
import { useConfirm } from "@/contexts/confirm-context";
import { useToast } from "@/contexts/toast-context";
import { browserApiBaseUrl, browserApiFetch, LONG_RUNNING_TIMEOUT_MS } from "@/lib/api/client";
import { formatDate, formatFileSize } from "@/lib/utils/format";
import type { FinanceReceipt, FinanceReceiptUploadResult, ReceiptScanResult } from "@/types/api";
import { financeErrorMessage } from "./finance-errors";
import { RECEIPT_ACCEPT } from "./receipts-lazy";

/**
 * Belegablage an Buchungen (1.16, ohne OCR): PDF oder Bild an einer Buchung. Sehen mit
 * finances.read, hochladen und löschen mit finances.manage; an abgeschlossenen oder stornierten
 * Buchungen nur ergänzen. Inhalte nur über /api/finance/receipts/... (nie über die Ablage).
 */

export { RECEIPT_ACCEPT, ReceiptCountButton } from "./receipts-lazy";

type TFunc = ReturnType<typeof useTranslations>;

export function receiptContentUrl(receipt: FinanceReceipt, download = false): string {
  return `${browserApiBaseUrl}/api/finance/receipts/${receipt.id}/content${download ? "?download=true" : ""}`;
}

/** Abgelehnte Dateien als übersetzte Meldungen (Codes aus upload_pipeline bzw. too_many). */
export function rejectionMessages(rejected: FinanceReceiptUploadResult["rejected"], t: TFunc): string[] {
  const known = new Set(["too_large", "unsupported_format", "infected", "scan_failed", "quota_exceeded", "too_many"]);
  return rejected.map((item) => {
    const code = item.code && known.has(item.code) ? item.code : "other";
    return t(`receipts.rejected.${code}`, { name: item.name, max: Number(item.params?.max_mb ?? item.params?.max ?? 0) });
  });
}

/**
 * Lädt Belege einzeln hoch (je Anfrage eine Datei: das Grössenlimit gilt je Datei, nicht je Stapel).
 * Wirft beim ersten Netzwerk-/Rechtefehler; abgelehnte Dateien kommen in `rejected` zurück.
 */
export async function uploadReceipts(
  transactionId: string, files: File[], basePath = "/api/finance/transactions",
): Promise<FinanceReceiptUploadResult> {
  const result: FinanceReceiptUploadResult = { created: [], rejected: [] };
  for (const file of files) {
    const body = new FormData();
    body.append("files", file, file.name);
    const part = await browserApiFetch<FinanceReceiptUploadResult>(`${basePath}/${transactionId}/receipts`, {
      method: "POST",
      body,
      timeoutMs: LONG_RUNNING_TIMEOUT_MS,
    });
    result.created.push(...part.created);
    result.rejected.push(...part.rejected);
  }
  return result;
}

/** Erster Beleg, den die lokale OCR lesen kann (Bild oder PDF). */
export function scannableReceipt(files: File[]): File | null {
  return files.find((file) => file.type.startsWith("image/") || file.type === "application/pdf") ?? null;
}

/** Beleg lokal auslesen (keine externe KI); Vorschläge für Betrag/Datum/Text. */
export async function scanReceipt(file: File): Promise<ReceiptScanResult> {
  const body = new FormData();
  body.append("file", file, file.name);
  return browserApiFetch<ReceiptScanResult>("/api/finance/receipts/scan", {
    method: "POST",
    body,
    timeoutMs: LONG_RUNNING_TIMEOUT_MS,
  });
}

/**
 * Knopf «Felder aus Beleg übernehmen» (1.18): liest den ersten Bild-/PDF-Beleg lokal aus und reicht
 * die erkannten Felder (editierbar) an das Buchungsformular. hocX rechnet/bucht, der Nutzer prüft -
 * nichts wird erfunden, nichts an eine externe KI geschickt.
 */
type ScanStatus = null | "applied" | "nothing" | "unavailable" | "failed";

export function ReceiptScanButton({ file, onApply, disabled = false }: { file: File | null; onApply: (result: ReceiptScanResult) => void; disabled?: boolean }) {
  const t = useTranslations("finances");
  const [busy, setBusy] = useState(false);
  // Ergebnis der lokalen OCR als Hinweis direkt beim Beleg (Design 1.18): lesen, übernommen, nichts
  // erkannt, nicht verfügbar, Fehler. Erkennung bleibt lokal, nichts geht an eine externe KI.
  const [status, setStatus] = useState<ScanStatus>(null);
  if (!file) return null;
  async function run() {
    if (!file) return;
    setBusy(true);
    setStatus(null);
    try {
      const result = await scanReceipt(file);
      if (!result.available) {
        setStatus("unavailable");
        return;
      }
      if (result.amount_rappen === null && result.date === null && !result.vendor) {
        setStatus("nothing");
        return;
      }
      onApply(result);
      setStatus("applied");
    } catch {
      setStatus("failed");
    } finally {
      setBusy(false);
    }
  }
  return (
    <div className="finance-receipt-scan-row">
      <button type="button" className="button-secondary finance-receipt-scan" data-help-id="finances.receipt_scan" disabled={disabled || busy} onClick={() => void run()}>
        <ActionIcon name="receipt" /> {t("receipts.scan.button")}
      </button>
      {busy ? (
        <StatusBanner tone="info" message={t("receipts.scan.busy")} />
      ) : status === "applied" ? (
        <StatusBanner tone="success" message={t("receipts.scan.applied")} />
      ) : status === "nothing" ? (
        <StatusBanner tone="info" message={t("receipts.scan.nothing")} />
      ) : status === "unavailable" ? (
        <StatusBanner tone="info" message={t("receipts.scan.unavailable")} />
      ) : status === "failed" ? (
        <StatusBanner tone="error" message={t("receipts.scan.failed")} />
      ) : null}
    </div>
  );
}

/** Zwei Knöpfe (Datei wählen, Foto aufnehmen) mit versteckten Dateifeldern. */
export function ReceiptAddButtons({ onFiles, disabled = false }: { onFiles: (files: File[]) => void; disabled?: boolean }) {
  const t = useTranslations("finances");
  const fileRef = useRef<HTMLInputElement>(null);
  const cameraRef = useRef<HTMLInputElement>(null);
  const pick = (event: React.ChangeEvent<HTMLInputElement>) => {
    const files = Array.from(event.target.files ?? []);
    event.target.value = "";
    if (files.length > 0) onFiles(files);
  };
  return (
    <div className="finance-receipt-add">
      <input ref={fileRef} type="file" accept={RECEIPT_ACCEPT} multiple hidden onChange={pick} />
      <input ref={cameraRef} type="file" accept="image/*" capture="environment" hidden onChange={pick} />
      <button type="button" className="button-secondary" disabled={disabled} onClick={() => fileRef.current?.click()}>
        <ActionIcon name="upload" /> {t("receipts.add")}
      </button>
      <button type="button" className="button-secondary finance-receipt-camera" disabled={disabled} onClick={() => cameraRef.current?.click()}>
        <ActionIcon name="image" /> {t("receipts.takePhoto")}
      </button>
    </div>
  );
}

/** Vorgemerkte Dateien einer neuen Buchung (hochgeladen wird nach dem Speichern). */
export function PendingReceipts({ files, onChange, disabled = false }: { files: File[]; onChange: (files: File[]) => void; disabled?: boolean }) {
  const t = useTranslations("finances");
  const locale = useLocale();
  return (
    <div className="field-stack finance-receipts">
      <span className="field-label">{t("receipts.title")}</span>
      {files.length > 0 ? (
        <ul className="finance-receipt-list">
          {files.map((file, index) => (
            <li key={`${file.name}-${index}`} className="finance-receipt-item">
              <ActionIcon name="receipt" />
              <span className="finance-receipt-name">{file.name}</span>
              <span className="muted finance-receipt-meta">{formatFileSize(file.size, locale)}</span>
              <button
                type="button"
                className="button-icon-soft-sm button-icon-soft-danger"
                disabled={disabled}
                aria-label={t("receipts.removeNamed", { name: file.name })}
                title={t("receipts.remove")}
                onClick={() => onChange(files.filter((_, position) => position !== index))}
              >
                <ActionIcon name="close" />
              </button>
            </li>
          ))}
        </ul>
      ) : null}
      <ReceiptAddButtons disabled={disabled} onFiles={(added) => onChange([...files, ...added])} />
      <span className="field-help">{t("receipts.pendingHelp")}</span>
    </div>
  );
}

type ListProps = {
  transactionId: string;
  canWrite: boolean;
  /** Neue Anzahl nach Upload/Löschen (für die Zeile in der Kasse). */
  onCountChange?: (count: number) => void;
  /** Basis-Pfad der Belege: Standard Kassenbuch-Buchung, für Journalbuchungen `/api/finance/journal`. */
  basePath?: string;
};

/** Belege einer gespeicherten Buchung: Liste mit Vorschau, Download, Löschen und Hochladen. */
export function ReceiptList({ transactionId, canWrite, onCountChange, basePath = "/api/finance/transactions" }: ListProps) {
  const t = useTranslations("finances");
  const locale = useLocale();
  const confirm = useConfirm();
  const showToast = useToast();
  const [receipts, setReceipts] = useState<FinanceReceipt[] | null>(null);
  const [failed, setFailed] = useState(false);
  const [busy, setBusy] = useState(false);
  const [classifying, setClassifying] = useState<FinanceReceipt | null>(null);
  const countRef = useRef(onCountChange);
  countRef.current = onCountChange;

  const load = useCallback(async () => {
    setFailed(false);
    try {
      const list = await browserApiFetch<FinanceReceipt[]>(`${basePath}/${transactionId}/receipts`);
      setReceipts(list ?? []);
      countRef.current?.((list ?? []).length);
    } catch {
      setFailed(true);
    }
  }, [transactionId, basePath]);

  useEffect(() => {
    void load();
  }, [load]);

  async function add(files: File[]) {
    setBusy(true);
    try {
      const result = await uploadReceipts(transactionId, files, basePath);
      if (result.created.length > 0) showToast(t("receipts.uploaded", { count: result.created.length }), "success");
      for (const message of rejectionMessages(result.rejected, t)) showToast(message, "error");
    } catch (error) {
      showToast(financeErrorMessage(error, t, "receipts.uploadFailed"), "error");
    } finally {
      setBusy(false);
      await load();
    }
  }

  async function remove(receipt: FinanceReceipt) {
    if (!(await confirm({ message: t("receipts.deleteConfirm", { name: receipt.file_name }), tone: "danger", confirmLabel: t("receipts.delete") }))) return;
    try {
      await browserApiFetch(`/api/finance/receipts/${receipt.id}`, { method: "DELETE" });
      showToast(t("receipts.deleted"), "success");
    } catch (error) {
      showToast(financeErrorMessage(error, t, "receipts.deleteFailed"), "error");
    }
    await load();
  }

  async function classify(receipt: FinanceReceipt, level: number, reason: string | null) {
    // Stufe wie bei Dateien (K5): Herabstufen mit Begründung und zweitem Faktor (Step-up im API-Client)
    const updated = await browserApiFetch<FinanceReceipt>(`/api/finance/receipts/${receipt.id}/classification`, {
      method: "PUT",
      body: JSON.stringify({ classification: level, reason }),
      stepUpDescription: t("receipts.classifyStepUp"),
    });
    setReceipts((current) => (current ?? []).map((item) => (item.id === receipt.id ? updated : item)));
    showToast(t("receipts.classified"), "success");
  }

  if (receipts === null) {
    return <LoadState failed={failed} onRetry={() => void load()} />;
  }
  const frozen = receipts.some((receipt) => !receipt.deletable);

  return (
    <div className="finance-receipts">
      {receipts.length === 0 ? (
        <p className="muted finance-receipt-empty">{canWrite ? t("receipts.empty") : t("receipts.emptyReadOnly")}</p>
      ) : (
        <ul className="finance-receipt-list">
          {receipts.map((receipt) => {
            const ready = receipt.scan_status === "clean";
            return (
              <li key={receipt.id} className="finance-receipt-item">
                {ready && receipt.is_image ? (
                  // Vorschaubild aus dem Parser-Dienst; Inhalt nur über die Kasse
                  <img className="finance-receipt-thumb" src={`${browserApiBaseUrl}/api/finance/receipts/${receipt.id}/thumbnail`} alt="" loading="lazy" />
                ) : (
                  <span className="finance-receipt-icon"><ActionIcon name="receipt" /></span>
                )}
                {ready ? (
                  <a className="finance-receipt-name" href={receiptContentUrl(receipt)} target="_blank" rel="noopener noreferrer" title={t("receipts.preview")}>
                    {receipt.file_name}
                  </a>
                ) : (
                  <span className="finance-receipt-name">{receipt.file_name}</span>
                )}
                <span className="muted finance-receipt-meta">
                  {formatFileSize(receipt.size_bytes, locale)} · {formatDate(receipt.created_at)}
                  {receipt.created_by_name ? ` · ${receipt.created_by_name}` : ""}
                </span>
                {canWrite ? (
                  <button
                    type="button"
                    className="classification-trigger"
                    onClick={() => setClassifying(receipt)}
                    aria-label={t("receipts.classifyNamed", { name: receipt.file_name })}
                    title={t("receipts.classify")}
                  >
                    <ClassificationBadge level={receipt.classification} />
                  </button>
                ) : receipt.classification !== 1 ? (
                  <ClassificationBadge level={receipt.classification} />
                ) : null}
                {receipt.scan_status === "pending" ? <Badge variant="info">{t("receipts.scanPending")}</Badge> : null}
                {receipt.scan_status === "infected" || receipt.scan_status === "error" ? <Badge variant="danger">{t("receipts.scanBlocked")}</Badge> : null}
                <span className="finance-receipt-actions">
                  {ready ? (
                    <a
                      className="button-icon-soft-sm"
                      href={receipt.classification >= 2
                        ? protectedDownloadHref(`/api/finance/receipts/${receipt.id}/protected-download`, receipt.file_name)
                        : receiptContentUrl(receipt, true)}
                      aria-label={t("receipts.downloadNamed", { name: receipt.file_name })}
                      title={t("receipts.download")}
                    >
                      <ActionIcon name="download" />
                    </a>
                  ) : null}
                  {canWrite && receipt.deletable ? (
                    <button
                      type="button"
                      className="button-icon-soft-sm button-icon-soft-danger"
                      aria-label={t("receipts.deleteNamed", { name: receipt.file_name })}
                      title={t("receipts.delete")}
                      onClick={() => void remove(receipt)}
                    >
                      <ActionIcon name="delete" />
                    </button>
                  ) : null}
                </span>
              </li>
            );
          })}
        </ul>
      )}
      {frozen && canWrite ? <p className="field-help">{t("receipts.frozenHint")}</p> : null}
      {canWrite && receipts.length > 0 ? <p className="field-help">{t("receipts.classifyHelp")}</p> : null}
      {classifying ? (
        <ClassificationDialog
          open
          title={t("receipts.classifyTitle")}
          description={classifying.file_name}
          current={classifying.classification}
          onClose={() => setClassifying(null)}
          onSubmit={(level, reason) => classify(classifying, level, reason)}
        />
      ) : null}
      {canWrite ? (
        <>
          <ReceiptAddButtons disabled={busy} onFiles={(files) => void add(files)} />
          <span className="field-help">{busy ? t("receipts.uploading") : t("receipts.help")}</span>
        </>
      ) : null}
    </div>
  );
}

/** Belege einer Buchung im Dialog (Zeile der Kasse, Abrechnung je Termin). */
export function ReceiptsDialog({
  transactionId,
  description,
  canWrite,
  onClose,
  onCountChange,
  basePath,
}: ListProps & { description: string; onClose: () => void }) {
  const t = useTranslations("finances");
  return (
    <Modal open title={t("receipts.dialogTitle")} description={description} onClose={onClose}>
      <ReceiptList transactionId={transactionId} canWrite={canWrite} onCountChange={onCountChange} basePath={basePath} />
    </Modal>
  );
}

const MIN_ZIP_PASSWORD_LENGTH = 12;

/** Download einer Blob-Antwort (eigene Objekt-URL, sofort wieder freigegeben). */
function saveFile(blob: Blob, filename: string) {
  const url = URL.createObjectURL(blob);
  const link = document.createElement("a");
  link.href = url;
  link.download = filename;
  document.body.appendChild(link);
  link.click();
  link.remove();
  URL.revokeObjectURL(url);
}

/**
 * Abrechnung je Termin: alle Belege als AES-ZIP mit Passwort (SECURITY-RULES 4.4), dazu ein
 * Verzeichnis belege.csv. Das Passwort steht nur im Body, nie in einer URL.
 */
export function ReceiptsExportButton({ eventId, eventTitle, disabled = false }: { eventId: string; eventTitle: string; disabled?: boolean }) {
  const t = useTranslations("finances");
  const tCommon = useTranslations("common");
  const showToast = useToast();
  const [open, setOpen] = useState(false);
  const [password, setPassword] = useState("");
  const [repeat, setRepeat] = useState("");
  const [busy, setBusy] = useState(false);
  const valid = password.trim().length >= MIN_ZIP_PASSWORD_LENGTH && password === repeat;

  function close() {
    setOpen(false);
    setPassword("");
    setRepeat("");
  }

  async function run() {
    if (!valid || busy) return;
    setBusy(true);
    try {
      const response = await fetch(`${browserApiBaseUrl}/api/finance/events/${eventId}/receipts-export`, {
        method: "POST",
        credentials: "include",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ password }),
      });
      if (!response.ok) throw new Error(String(response.status));
      const match = /filename="([^"]+)"/.exec(response.headers.get("content-disposition") ?? "");
      saveFile(await response.blob(), match?.[1] ?? `belege-${eventTitle}.zip`);
      close();
    } catch {
      showToast(t("receipts.exportFailed"), "error");
    } finally {
      setBusy(false);
    }
  }

  return (
    <>
      <button type="button" className="button-secondary" disabled={disabled} onClick={() => setOpen(true)} title={disabled ? t("receipts.exportNone") : undefined}>
        <ActionIcon name="download" /> {t("receipts.exportButton")}
      </button>
      {open ? (
        <Modal
          open
          title={t("receipts.exportTitle")}
          description={eventTitle}
          onClose={close}
          footer={
            <div className="modal-actions">
              <button type="button" className="button-ghost" onClick={close}>{tCommon("cancel")}</button>
              <button type="button" className="button-primary" data-modal-save disabled={!valid || busy} onClick={() => void run()}>
                {t("receipts.exportRun")}
              </button>
            </div>
          }
        >
          <form className="grid" onSubmit={(event) => { event.preventDefault(); void run(); }}>
            <p className="muted">{t("receipts.exportDescription")}</p>
            <label className="field-stack">
              <span className="field-label">{t("receipts.password")}</span>
              <input type="password" autoComplete="new-password" value={password} onChange={(event) => setPassword(event.target.value)} />
            </label>
            <label className="field-stack">
              <span className="field-label">{t("receipts.passwordRepeat")}</span>
              <input type="password" autoComplete="new-password" value={repeat} onChange={(event) => setRepeat(event.target.value)} />
              <span className="field-help">
                {repeat && password !== repeat ? t("receipts.passwordMismatch") : t("receipts.passwordHelp", { min: MIN_ZIP_PASSWORD_LENGTH })}
              </span>
            </label>
          </form>
        </Modal>
      ) : null}
    </>
  );
}
