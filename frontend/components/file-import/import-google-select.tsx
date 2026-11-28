"use client";

import { useEffect, useRef, useState } from "react";
import { useTranslations } from "next-intl";

import { StatusBanner } from "@/components/ui/status-banner";
import { useToast } from "@/contexts/toast-context";
import { browserApiFetch } from "@/lib/api/client";
import {
  apiErrorCode,
  isPhotosPickerUri,
  photosPickerUrl,
  type ImportJob,
  type PhotosPoll,
  type PhotosSession,
} from "@/lib/files/file-import";

import { ImportIcon } from "./import-source-mark";

type ErrorText = (error: unknown) => string;

/** Google Drive (drive.file): Auswahl im Google Picker auf eigener Origin ohne hocX-Sitzung (eigene CSP).
 *  Die Seite bekommt nur ein einmaliges Ticket im Fragment (backend picker_tickets.py). */
export function GoogleDriveSelect({
  job,
  onCancel,
  busy,
  errorText,
}: {
  job: ImportJob;
  onCancel: () => void;
  busy: boolean;
  errorText: ErrorText;
}) {
  const t = useTranslations("fileImport");
  const showToast = useToast();
  const [opening, setOpening] = useState(false);

  async function openPicker() {
    setOpening(true);
    try {
      const issued = await browserApiFetch<{ picker_url: string }>(`/api/cloud-import/jobs/${job.id}/google-drive/picker-ticket`, { method: "POST" });
      // Voller Seitenwechsel auf die Picker-Origin (Ticket im Fragment, nie in Logs/Referer)
      window.location.assign(issued.picker_url);
    } catch (error) {
      showToast(errorText(error), "error");
      setOpening(false);
    }
  }

  return (
    <>
      <div className="file-import-pick-body">
        <h2 className="section-title file-import-card-title" id="file-import-pick-title">{t("cloud.google.driveTitle")}</h2>
        <p className="muted">{t("cloud.google.driveHint")}</p>
        <div>
          <button type="button" className="button-primary" disabled={busy || opening} onClick={() => void openPicker()}>
            {t("cloud.google.driveChoose")}
            <ImportIcon name="external" />
          </button>
        </div>
        <p className="file-import-callout">{t("cloud.google.driveFolders")}</p>
      </div>
      <div className="file-import-card-foot file-import-pick-foot">
        <button type="button" className="button-ghost" disabled={busy || opening} onClick={onCancel}>{t("cancel.label")}</button>
      </div>
    </>
  );
}

type PhotosState = { uri: string; pollMs: number; deadline: number | null } | null;

/** Google Fotos: Auswahl in Google Fotos (neues Fenster), hocX fragt den Stand im Takt von Google ab. */
export function GooglePhotosSelect({
  job,
  onJob,
  onCancel,
  errorText,
}: {
  job: ImportJob;
  onJob: (job: ImportJob) => void;
  onCancel: () => void;
  errorText: ErrorText;
}) {
  const t = useTranslations("fileImport");
  const showToast = useToast();
  const [session, setSession] = useState<PhotosState>(null);
  const [busy, setBusy] = useState(false);
  const [expired, setExpired] = useState(false);
  const onJobRef = useRef(onJob);
  onJobRef.current = onJob;

  useEffect(() => {
    if (!session) return;
    let stopped = false;
    let timer: number | undefined;
    const tick = async () => {
      if (stopped) return;
      if (session.deadline !== null && Date.now() > session.deadline) {
        setSession(null);
        setExpired(true);
        return;
      }
      try {
        const poll = await browserApiFetch<PhotosPoll>(`/api/cloud-import/jobs/${job.id}/google-photos/session/poll`, { method: "POST" });
        if (stopped) return;
        if (poll.done) {
          setSession(null);
          onJobRef.current(poll.job);
          return;
        }
        timer = window.setTimeout(tick, Math.max(2000, poll.poll_seconds * 1000));
      } catch (error) {
        if (stopped) return;
        if (apiErrorCode(error) === "photos_session_expired") {
          setSession(null);
          setExpired(true);
          return;
        }
        timer = window.setTimeout(tick, session.pollMs * 2);
      }
    };
    timer = window.setTimeout(tick, session.pollMs);
    return () => {
      stopped = true;
      window.clearTimeout(timer);
    };
  }, [job.id, session]);

  async function start() {
    setBusy(true);
    setExpired(false);
    // Fenster sofort im Klick öffnen (Popup-Blocker), Adresse folgt nach der Antwort
    const popup = window.open("", "_blank");
    try {
      const created = await browserApiFetch<PhotosSession>(`/api/cloud-import/jobs/${job.id}/google-photos/session`, { method: "POST" });
      if (!isPhotosPickerUri(created.picker_uri, window.location.origin)) {
        throw Object.assign(new Error("picker_uri"), { detail: { code: "provider_bad_response" } }); // i18n-ok: Fehlercode, Text über cloud.errors.*
      }
      const uri = photosPickerUrl(created.picker_uri);
      if (popup) {
        popup.opener = null;
        popup.location.href = uri;
      }
      setSession({
        uri,
        pollMs: Math.max(2000, created.poll_seconds * 1000),
        deadline: created.timeout_seconds ? Date.now() + created.timeout_seconds * 1000 : null,
      });
    } catch (error) {
      popup?.close();
      showToast(errorText(error), "error");
    } finally {
      setBusy(false);
    }
  }

  return (
    <>
      <div className="file-import-pick-body">
        <h2 className="section-title file-import-card-title" id="file-import-pick-title">{t("cloud.google.photosTitle")}</h2>
        <p className="muted">{t("cloud.google.photosHint")}</p>
        {expired ? <StatusBanner tone="warning" message={t("cloud.errors.photos_session_expired")} /> : null}
        <div>
          <button type="button" className={session ? "button-secondary" : "button-primary"} disabled={busy} onClick={() => void start()}>
            {session ? t("cloud.google.photosRestart") : t("cloud.google.photosChoose")}
            <ImportIcon name="external" />
          </button>
        </div>
        {session ? (
          <div className="file-import-photos-waiting" aria-live="polite">
            <span className="file-import-spinner" aria-hidden="true" />
            <div>
              <p>{t("cloud.google.photosWaiting")}</p>
              <p className="field-help">
                {t("cloud.google.photosPopupHint")}{" "}
                <a href={session.uri} target="_blank" rel="noopener noreferrer">{t("cloud.google.photosOpen")}</a>
              </p>
            </div>
          </div>
        ) : null}
      </div>
      <div className="file-import-card-foot file-import-pick-foot">
        <button type="button" className="button-ghost" disabled={busy} onClick={onCancel}>{t("cancel.label")}</button>
      </div>
    </>
  );
}
