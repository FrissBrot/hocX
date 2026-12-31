"use client";

import { ChangeEvent, DragEvent, FormEvent, useCallback, useEffect, useRef, useState } from "react";
import Link from "next/link";
import { useLocale, useTranslations } from "next-intl";

import { CaptchaWidget } from "@/components/captcha-widget";
import { clearCaptchaSession, readCaptchaSession, storeCaptchaSession } from "@/lib/captcha-session";
import { useFlowDone } from "@/components/flow-steps";
import { publicApiUrl } from "@/lib/api";
import { canUploadMoreAfterSuccess, uploadedCountAfterSuccess, mayCarryLocation, isVideoFile, supportedExtensions, validateUploadFiles, VIDEO_UPLOAD_EXTENSIONS } from "@/lib/validate-upload";
import { MAX_BUSY_RETRIES, isRetryableBusy, retryDelaySeconds } from "@/lib/upload-retry";
import { sendUpload, type UploadPhase } from "@/lib/upload-request";
import { duplicateWarnings, serverErrorMessage } from "@/lib/upload-error";
import { UploadProgress } from "@/components/upload-progress";
import { UploadErrorMessage, UploadFileList } from "@/components/upload-file-list";

type Props = {
  linkToken: string;
  assignmentSlug: string;
  elementRef: string;
  assignmentTitle: string;
  elementLabel: string;
  allowedFileTypes: string[];
  maxFiles: number | null;
  maxFileSizeMb: number;
  /** Grenze je Video in MB; 0 = keine Videos */
  maxVideoSizeMb?: number;
  alreadyUploadedCount: number;
  sitekey: string;
  puzzleEndpoint?: string;
  // Datenschutzhinweis vor dem Upload (Datenschutz-Audit E2)
  tenantName?: string | null;
  privacyNoticeUrl?: string | null;
  // Abgabe mit nur einem offenen Dokument: die Dokumentauswahl leitet direkt hierher weiter,
  // ein Link «Anderes Dokument einreichen» würde nur wieder auf dieser Seite landen.
  singleElement?: boolean;
};

// Bewusst erzeugte Fehler mit fertig übersetzter Meldung - alles andere (Netzwerkfehler,
// Zeitüberschreitung) bekommt im catch-Block eine eigene, übersetzte Meldung.
class UploadMessageError extends Error {}

// Aktueller Stand der Elemente nach einer Abgabe (öffentlicher Endpunkt, wie ihn die Seite beim Laden
// nutzt); null, wenn der Abruf scheitert - dann bleibt die Schätzung (uploadedCountAfterSuccess).
async function fetchServerElements(linkToken: string, assignmentSlug: string): Promise<{ element_ref: string; uploaded_count: number }[] | null> {
  try {
    const response = await fetch(
      publicApiUrl(`/api/public/${encodeURIComponent(linkToken)}/assignments/${encodeURIComponent(assignmentSlug)}/elements`),
      { cache: "no-store", signal: AbortSignal.timeout(10_000) }
    );
    if (!response.ok) return null;
    const body: unknown = await response.json();
    return Array.isArray(body) ? (body as { element_ref: string; uploaded_count: number }[]) : null;
  } catch {
    return null;
  }
}

export function UploadForm({ linkToken, assignmentSlug, elementRef, assignmentTitle, elementLabel, allowedFileTypes, maxFiles, maxFileSizeMb, maxVideoSizeMb = 0, alreadyUploadedCount, sitekey, puzzleEndpoint, tenantName, privacyNoticeUrl, singleElement = false }: Props) {
  const t = useTranslations("abgabebox.upload");
  const locale = useLocale();
  const setFlowDone = useFlowDone();
  const [files, setFiles] = useState<File[]>([]);
  const [dragging, setDragging] = useState(false);
  // Bereits auf dieser Seite bestandene Prüfung (anderes Element desselben Links) weiterverwenden
  const [captchaSessionToken, setCaptchaSessionToken] = useState<string | null>(() => readCaptchaSession(linkToken));
  const [captchaVerifying, setCaptchaVerifying] = useState(false);
  const [captchaKey, setCaptchaKey] = useState(0);
  // FriendlyCaptcha-Skript nicht ladbar: Meldung mit «Erneut versuchen» statt endlos «läuft…»
  const [captchaLoadFailed, setCaptchaLoadFailed] = useState(false);
  const [submitting, setSubmitting] = useState(false);
  const [retryNotice, setRetryNotice] = useState<string | null>(null);
  // Sende-Fortschritt (Prozent) bzw. «wird geprüft», solange submitting
  const [progress, setProgress] = useState<UploadPhase | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [warnings, setWarnings] = useState<string[]>([]);
  const [done, setDone] = useState(false);
  // Quittung der letzten Abgabe (Anzahl Dateien + Eingangszeit) fuer die Erfolgsansicht.
  const [receipt, setReceipt] = useState<{ files: number; at: Date } | null>(null);
  const [online, setOnline] = useState(true);
  const [uploadedSoFar, setUploadedSoFar] = useState(alreadyUploadedCount);
  const [elementClosed, setElementClosed] = useState(false);
  // «GPS-Daten des Bildes mitsenden» (Paket 9.3): standardmässig an, aus = Server entfernt den Standort
  const [includeGps, setIncludeGps] = useState(true);
  const inputRef = useRef<HTMLInputElement>(null);
  // Fokus nach Ansichtswechsel (Erfolgsansicht bzw. zurück zum Formular) und nach dem Entfernen
  // der letzten Datei, sonst landet er auf <body> (Tastatur/Screenreader).
  const dropZoneRef = useRef<HTMLDivElement>(null);
  const successHeadingRef = useRef<HTMLHeadingElement>(null);
  const previousDoneRef = useRef(false);
  useEffect(() => {
    if (done) successHeadingRef.current?.focus();
    else if (previousDoneRef.current) dropZoneRef.current?.focus();
    previousDoneRef.current = done;
  }, [done]);
  // Welche rohe FriendlyCaptcha-Loesung bereits gegen ein Sitzungs-Token eingetauscht wurde -
  // handleSolved kann mehrfach mit derselben Loesung feuern (Callback + DOM-Fallback im Widget).
  const exchangedSolutionRef = useRef<string | null>(null);

  // Schrittanzeige im Seitenrahmen auf "Fertig" stellen, solange die Erfolgsansicht steht.
  useEffect(() => {
    setFlowDone(done);
  }, [done, setFlowDone]);
  useEffect(() => () => setFlowDone(false), [setFlowDone]);

  useEffect(() => {
    const update = () => setOnline(navigator.onLine);
    update();
    window.addEventListener("online", update);
    window.addEventListener("offline", update);
    return () => {
      window.removeEventListener("online", update);
      window.removeEventListener("offline", update);
    };
  }, []);

  const supported = supportedExtensions(maxVideoSizeMb);
  const acceptedTypes = allowedFileTypes.length > 0 ? allowedFileTypes.filter((ext) => supported.includes(ext.toLowerCase())) : supported;
  const accept = acceptedTypes.map((ext) => `.${ext}`).join(",");
  const acceptsVideos = acceptedTypes.some((ext) => VIDEO_UPLOAD_EXTENSIONS.includes(ext.toLowerCase()));
  const typeLabel = allowedFileTypes.length > 0
    ? acceptedTypes.map((ext) => ext.toUpperCase()).join(", ")
    : acceptsVideos ? t("typeLabelDefaultWithVideos") : t("typeLabelDefault");
  const remaining = maxFiles === null ? null : Math.max(0, maxFiles - uploadedSoFar);

  function validateAndSet(selected: File[]): boolean {
    const result = validateUploadFiles(selected, { maxFiles, allowedFileTypes, maxFileSizeMb, maxVideoSizeMb, alreadyUploaded: uploadedSoFar });
    if (!result.ok) {
      setError(t(`errors.${result.code}`, "params" in result ? result.params : undefined));
      return false;
    }
    setError(null);
    setFiles(selected);
    return true;
  }

  function handleFileChange(event: ChangeEvent<HTMLInputElement>) {
    if (submitting) return;
    validateAndSet(Array.from(event.target.files ?? []));
  }

  function handleDrop(event: DragEvent<HTMLDivElement>) {
    event.preventDefault();
    setDragging(false);
    if (submitting) return;
    validateAndSet(Array.from(event.dataTransfer.files));
  }

  function removeFile(index: number) {
    if (submitting) return;
    setFiles((prev) => prev.filter((_, i) => i !== index));
    setError(null);
  }

  // Laeuft einmal pro Seitenaufruf, sobald FriendlyCaptcha eine Loesung liefert - tauscht sie
  // sofort gegen ein serverseitig signiertes Sitzungs-Token (siehe abgabebox-backend
  // captcha-verify-Endpoint), das fuer alle weiteren Uploads auf dieser Seite gueltig bleibt.
  // Eine einzelne FriendlyCaptcha-Loesung selbst laesst sich nur einmal gegen deren Siteverify
  // pruefen, deshalb der Umweg ueber ein eigenes Token statt die Loesung direkt wiederzuverwenden.
  const handleSolved = useCallback(async (solution: string) => {
    if (exchangedSolutionRef.current === solution) return;
    exchangedSolutionRef.current = solution;
    setCaptchaVerifying(true);
    try {
      const formData = new FormData();
      formData.append("captcha_solution", solution);
      const response = await fetch(
        publicApiUrl(
          `/api/public/${encodeURIComponent(linkToken)}/assignments/${encodeURIComponent(assignmentSlug)}/elements/${encodeURIComponent(elementRef)}/captcha-verify`
        ),
        { method: "POST", body: formData, signal: AbortSignal.timeout(30_000) }
      );
      if (!response.ok) {
        // Eintausch fehlgeschlagen (z.B. FriendlyCaptcha-Loesung inzwischen abgelaufen) - Widget
        // neu montieren, statt in diesem bereits vom Widget als "geloest" markierten Zustand
        // stehenzubleiben, in dem keine neue Loesung mehr von selbst nachkaeme.
        setCaptchaVerifying(false);
        requestFreshCaptcha();
        return;
      }
      const result = await response.json();
      storeCaptchaSession(linkToken, result.session_token, Number(result.expires_in_seconds) || 0);
      setCaptchaSessionToken(result.session_token);
      setCaptchaVerifying(false);
    } catch {
      setCaptchaVerifying(false);
      requestFreshCaptcha();
    }
  }, [linkToken, assignmentSlug, elementRef]);

  // Kein Sitekey konfiguriert (lokale Entwicklung/Test-Stack ohne eigene FriendlyCaptcha-Keys) -
  // das Widget kann gar nicht laden, also direkt den Backend-Austausch anstossen; captcha.py
  // laesst den Platzhalter-Wert durch, solange dort ebenfalls keine Keys gesetzt sind (siehe
  // captcha_enabled() im Backend). Ist doch ein Sitekey gesetzt, greift stattdessen der echte
  // Widget-Callback oben.
  useEffect(() => {
    if (!sitekey && !readCaptchaSession(linkToken)) {
      handleSolved("no-friendly-captcha-configured");
    }
  }, [sitekey, handleSolved, linkToken]);

  // Startet einen frischen Sicherheitscheck (z.B. nach abgelaufenem Sitzungs-Token) - der `key`-
  // Wechsel zwingt React, das Widget komplett neu zu montieren, was dank data-start="auto" sofort
  // eine neue Challenge loest, ohne dass ausgewaehlte Dateien verloren gehen.
  function requestFreshCaptcha() {
    clearCaptchaSession(linkToken);
    setCaptchaSessionToken(null);
    exchangedSolutionRef.current = null;
    setCaptchaLoadFailed(false);
    setCaptchaKey((k) => k + 1);
  }

  async function handleSubmit(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    if (files.length === 0) { setError(t("errors.noFileSelected")); return; }
    if (!navigator.onLine) { setError(t("errors.offline")); return; }

    if (!captchaSessionToken) {
      setError(captchaLoadFailed ? t("errors.captchaLoadFailed") : t("errors.captchaPending"));
      return;
    }

    setSubmitting(true);
    setError(null);
    setWarnings([]);
    try {
      const uploadUrl = publicApiUrl(
        `/api/public/${encodeURIComponent(linkToken)}/assignments/${encodeURIComponent(assignmentSlug)}/elements/${encodeURIComponent(elementRef)}/upload`
      );
      let response: Response;
      // Server kurz ausgelastet (503 mit Retry-After, z. B. viele gleichzeitige Uploads kurz vor
      // einer Frist): selbst erneut senden, die ausgewählten Dateien bleiben erhalten. Wartung
      // (code "maintenance") wird nicht wiederholt - dafür gibt es das Wartungsbanner.
      for (let attempt = 0; ; attempt += 1) {
        const formData = new FormData();
        formData.append("include_gps", includeGps ? "true" : "false");
        files.forEach((file) => formData.append("files", file));
        // Sitzungs-Token als Header: der Server prüft Link und Sicherheitscheck, bevor er einen
        // Upload-Platz vergibt oder den Body liest (Security-Review 1.10).
        response = await sendUpload(uploadUrl, formData, {
          timeoutMs: 3 * 60 * 60 * 1000,
          headers: { "X-Abgabebox-Captcha-Session": captchaSessionToken },
          onPhase: setProgress,
        });
        if (response.status !== 503 || attempt >= MAX_BUSY_RETRIES) break;
        const busyBody = await response.clone().json().catch(() => null);
        if (!isRetryableBusy(response.status, busyBody?.code)) break;
        const waitSeconds = retryDelaySeconds(response.headers.get("Retry-After"));
        setProgress(null);
        setRetryNotice(t("busyRetry", { seconds: waitSeconds }));
        await new Promise((resolve) => setTimeout(resolve, waitSeconds * 1000));
        setRetryNotice(null);
      }
      if (!response.ok) {
        if (response.status === 429) {
          throw new UploadMessageError(t("errors.tooManyRequests"));
        }
        if (response.status === 401) {
          // Sitzungs-Token abgelaufen (siehe ABGABEBOX_CAPTCHA_SESSION_TTL_MINUTES) - Widget fuer
          // eine frische Loesung neu starten, ausgewaehlte Dateien bleiben erhalten.
          requestFreshCaptcha();
          throw new UploadMessageError(t("errors.captchaExpired"));
        }
        // Kuratierte Fehler tragen einen stabilen Code (abgabebox-backend/app/public_errors.py),
        // das deutsche `detail` wird nie angezeigt.
        const body = await response.json().catch(() => null);
        throw new UploadMessageError(serverErrorMessage(t, body));
      }
      const result = await response.json().catch(() => null);
      setWarnings(duplicateWarnings(t, result));
      setElementClosed(result?.element_closed === true);
      const serverElements = await fetchServerElements(linkToken, assignmentSlug);
      setUploadedSoFar((prev) => uploadedCountAfterSuccess({ previous: prev, sent: files.length, elements: serverElements, elementRef }));
      setReceipt({ files: files.length, at: new Date() });
      setFiles([]);
      setDone(true);
    } catch (err) {
      setError(!navigator.onLine
        ? t("errors.connectionLost")
        : err instanceof UploadMessageError
          ? err.message
          : err instanceof TypeError
            // Verbindung beim Senden abgerissen (XHR onerror): Abgabe kann trotzdem angekommen sein
            ? t("errors.connectionLost")
            : t("errors.uploadFailedGeneric"));
    } finally {
      // Das Sitzungs-Token bleibt bewusst erhalten (ausser beim 401-Fall oben) - der
      // Sicherheitscheck soll nur einmal pro Seitenaufruf laufen, nicht vor jedem Upload.
      setSubmitting(false);
      setProgress(null);
    }
  }

  const canUploadMore = canUploadMoreAfterSuccess({ maxFiles, uploadedSoFar, elementClosed });

  if (done) {
    const receivedAt = receipt
      ? new Intl.DateTimeFormat(locale, { dateStyle: "medium", timeStyle: "short", timeZone: "Europe/Zurich" }).format(receipt.at)
      : "";
    const rows: [string, string][] = [
      [t("receipt.assignment"), assignmentTitle],
      [t("receipt.element"), elementLabel],
      [t("receipt.files"), String(receipt?.files ?? 0)],
      [t("receipt.receivedAt"), receivedAt],
    ];
    return (
      <div className="upload-success" role="status">
        <span className="upload-success-icon" aria-hidden="true">
          <svg width="32" height="32" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="2.4"><path d="M5 13l4 4L19 7" /></svg>
        </span>
        <div className="upload-success-text">
          <h1 ref={successHeadingRef} tabIndex={-1}>{t("successTitle")}</h1>
          <p className="muted muted-flush">{t("successCount", { count: uploadedSoFar })}</p>
        </div>
        <dl className="upload-receipt">
          {rows.map(([label, value]) => (
            <div key={label} className="upload-receipt-row">
              <dt>{label}</dt>
              <dd>{value}</dd>
            </div>
          ))}
        </dl>
        {warnings.length > 0 && (
          <div className="upload-warning-list">
            {warnings.map((warning, i) => (
              <p key={i}>{warning}</p>
            ))}
          </div>
        )}
        <div className="upload-success-actions">
          {canUploadMore ? (
            <button type="button" className="button" onClick={() => setDone(false)}>
              {t("uploadMore")}
            </button>
          ) : singleElement ? null : (
            <Link href={`/${linkToken}/${assignmentSlug}`} className="button">
              {t("otherElement")}
            </Link>
          )}
          <Link href={`/${linkToken}`} className="button button-outline">
            {t("toOverview")}
          </Link>
        </div>
      </div>
    );
  }

  // Kontingent schon beim Öffnen ausgeschöpft (max. Dateien erreicht, Dokument ohne auto_close
  // weiter offen): kein Formular, das jede Auswahl ablehnt und «max. 0 weitere Dateien» anzeigt.
  if (remaining === 0) {
    return (
      <div className="card" role="status">
        <h2>{t("limitReachedTitle")}</h2>
        <p className="muted">{t("limitReached", { count: maxFiles ?? 0 })}</p>
        <div className="upload-success-actions">
          {singleElement ? null : (
            <Link href={`/${linkToken}/${assignmentSlug}`} className="button">
              {t("otherElement")}
            </Link>
          )}
          <Link href={`/${linkToken}`} className="button button-outline">
            {t("toOverview")}
          </Link>
        </div>
      </div>
    );
  }

  const captchaReady = Boolean(captchaSessionToken);
  const submitDisabled = submitting || files.length === 0;

  return (
    <form onSubmit={handleSubmit} className="upload-form">
      {!online && <div className="upload-error" role="status">{t("offlineNotice")}</div>}
      {uploadedSoFar > 0 && (
        <p className="upload-already-count">
          {t("alreadyUploaded", { count: uploadedSoFar })}
        </p>
      )}

      <div
        ref={dropZoneRef}
        className={`drop-zone${dragging ? " drop-zone-active" : ""}${files.length > 0 ? " drop-zone-filled" : ""}`}
        role="button"
        tabIndex={0}
        aria-disabled={submitting || undefined}
        onClick={() => { if (!submitting) inputRef.current?.click(); }}
        onKeyDown={(e) => { if (!submitting && (e.key === "Enter" || e.key === " ")) { e.preventDefault(); inputRef.current?.click(); } }}
        onDragOver={(e) => { e.preventDefault(); setDragging(true); }}
        onDragLeave={() => setDragging(false)}
        onDrop={handleDrop}
      >
        <input
          ref={inputRef}
          id="files"
          type="file"
          multiple={remaining === null || remaining > 1}
          accept={accept}
          onChange={handleFileChange}
          disabled={submitting}
          className="file-input-hidden"
        />
        <span className="drop-zone-icon" aria-hidden="true">
          <svg width="24" height="24" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="1.9">
            <path d="M12 16V4M7 9l5-5 5 5" />
            <path d="M4 16v3a2 2 0 0 0 2 2h12a2 2 0 0 0 2-2v-3" />
          </svg>
        </span>
        <div className="drop-zone-label">
          {dragging ? (
            t("dropLabelRelease")
          ) : files.length > 0 ? (
            t("dropLabelSelected", { count: files.length })
          ) : (
            <>
              {/* Auf Touch-Geraeten gibt es kein Drag & Drop - dort nur "Datei auswaehlen" zeigen. */}
              <span className="drop-label-pointer">{t("dropLabelEmpty")}</span>
              <span className="drop-label-touch">{t("dropLabelEmptyTouch")}</span>
            </>
          )}
        </div>
        <div className="drop-zone-hint">
          {typeLabel} · {remaining === null ? t("hintMaxFilesUnbounded") : uploadedSoFar === 0 ? t("hintMaxFiles", { count: remaining }) : t("hintMaxFilesRemaining", { count: remaining })} · {t("hintPerFile", { size: maxFileSizeMb })}{acceptsVideos ? ` · ${t("hintPerVideo", { size: maxVideoSizeMb })}` : null} · {t("hintTotal")}
        </div>
      </div>

      <UploadFileList files={files} onRemove={removeFile} onEmptied={() => dropZoneRef.current?.focus()} />

      {submitting && progress ? <UploadProgress progress={progress} /> : null}

      <UploadErrorMessage message={error} />
      {retryNotice && <p className="muted" role="status">{retryNotice}</p>}

      {/* Nur relevant, wenn ein Foto oder Video ausgewählt ist: andere Dateien tragen keinen Standort */}
      {files.some(mayCarryLocation) && (
        <label className="upload-gps-option">
          <input type="checkbox" checked={includeGps} onChange={(event) => setIncludeGps(event.target.checked)} />
          <span>{t("includeGps")}</span>
        </label>
      )}
      {/* Videos: grosse Dateien brauchen auf langsamer Leitung lange (Server bricht nach einer Stunde ab) */}
      {files.some(isVideoFile) && <p className="upload-video-hint">{t("videoHint")}</p>}

      <p className="upload-privacy-note">
        {tenantName ? t("privacyResponsible", { tenant: tenantName }) : null}{" "}
        {privacyNoticeUrl?.startsWith("https://") ? (
          <a href={privacyNoticeUrl} target="_blank" rel="noopener noreferrer">
            {t("privacyLink")}
          </a>
        ) : null}{" "}
        {sitekey ? t("privacyCaptcha") : null}
      </p>

      <div className="upload-actions">
        {/* Captcha - laeuft einmal beim Laden der Seite, bleibt danach fuer alle weiteren Uploads
            gueltig (siehe handleSolved oben) - das Widget selbst wird nach erfolgreichem Eintausch
            ausgeblendet, nur der Status bleibt sichtbar. Ohne Sitekey (kein FriendlyCaptcha
            konfiguriert) zeigen wir statt des Widgets nur einen Platzhalter - der Eintausch laeuft
            im Hintergrund trotzdem (siehe useEffect oben), damit der Rest des Formulars unveraendert
            bleibt. */}
        <div className={`captcha-card${captchaReady ? " captcha-card-ok" : ""}`}>
          {sitekey && !captchaReady && (
            <CaptchaWidget
              key={captchaKey}
              sitekey={sitekey}
              puzzleEndpoint={puzzleEndpoint}
              onSolved={handleSolved}
              onExpired={() => { exchangedSolutionRef.current = null; }}
              onLoadError={() => setCaptchaLoadFailed(true)}
            />
          )}
          <div className="captcha-status-row">
            <span className="captcha-check" aria-hidden="true">
              {captchaReady && (
                <svg width="13" height="13" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="3"><path d="M5 13l4 4L19 7" /></svg>
              )}
            </span>
            <span className="captcha-text">
              <span className="captcha-title">{t("captchaTitle")}</span>
              <span className="captcha-status">
                {!sitekey
                  ? t("captchaPlaceholder")
                  : captchaReady
                    ? t("captchaDone")
                    : captchaVerifying
                      ? t("captchaVerifying")
                      : captchaLoadFailed
                        ? t("captchaLoadFailed")
                        : t("captchaRunning")}
              </span>
              {sitekey && !captchaReady && captchaLoadFailed ? (
                <button type="button" className="button button-outline captcha-retry" onClick={requestFreshCaptcha}>
                  {t("captchaRetry")}
                </button>
              ) : null}
            </span>
          </div>
        </div>

        <div className="upload-submit-bar">
          <button type="submit" className="button upload-submit" disabled={submitDisabled}>
            {submitting
              ? (progress?.phase === "processing" ? t("progressProcessing") : t("submitting"))
              : files.length > 0
                ? t("submitCount", { count: files.length })
                : t("submit")}
          </button>
        </div>
      </div>
    </form>
  );
}
