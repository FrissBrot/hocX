"use client";

import { useEffect, useState } from "react";
import { useLocale, useTranslations } from "next-intl";

import { useConfirm } from "@/contexts/confirm-context";
import { useToast } from "@/contexts/toast-context";
import { browserApiFetch } from "@/lib/api/client";
import { formatFileSize } from "@/lib/utils/format";
import type { MediaSettings } from "@/types/api";

const API = "/api/media-settings";

/**
 * Mandanten-Einstellung «Abspielkopien speichern» (Videos, 1.8) im Speicherbereich von
 * Abo und Nutzung. Nur mit settings.manage eingebunden; der Schalter speichert sofort (PATCH).
 * Beim Ausschalten mit vorhandenen Kopien fragt hocX, ob sie gelöscht werden sollen (Entscheid 1.8):
 * «Löschen» gibt den Speicher frei, «Behalten» (auch Escape) schaltet nur für neue Uploads aus.
 * Beim Wiedereinschalten fragt hocX, ob auch bestehende Videos ohne Kopie nachgeholt werden (im
 * Hintergrund durch den media-worker); «Nur neue Uploads» (auch Escape) lässt sie, wie sie sind.
 * showStatus (1.11, Reiter «Speicher»): Zeile «Aktuell» mit Kopien, Grösse und Videos ohne Kopie.
 */
export function MediaSettingsSection({ showStatus = false }: { showStatus?: boolean } = {}) {
  const t = useTranslations("tenantSettings.mediaSettings");
  const toast = useToast();
  const confirm = useConfirm();
  const locale = useLocale();
  const [state, setState] = useState<MediaSettings | null>(null);
  const [loadFailed, setLoadFailed] = useState(false);
  const [busy, setBusy] = useState(false);

  useEffect(() => {
    let cancelled = false;
    browserApiFetch<MediaSettings>(API)
      .then((data) => { if (!cancelled) setState(data); })
      .catch(() => { if (!cancelled) setLoadFailed(true); });
    return () => {
      cancelled = true;
    };
  }, []);

  async function save(videoPlaybackCopies: boolean) {
    let deleteExisting = false;
    let regenerate = false;
    if (videoPlaybackCopies && state && state.videos_without_copies > 0) {
      regenerate = await confirm({
        title: t("regenerateTitle"),
        message: t("regenerateMessage", { count: state.videos_without_copies }),
        confirmLabel: t("regenerateConfirm"),
        cancelLabel: t("regenerateSkip"),
      });
    }
    if (!videoPlaybackCopies && state && state.copies_count > 0) {
      deleteExisting = await confirm({
        title: t("deleteCopiesTitle"),
        message: t("deleteCopiesMessage", { size: formatFileSize(state.copies_bytes, locale), count: state.copies_count }),
        confirmLabel: t("deleteCopiesConfirm"),
        cancelLabel: t("deleteCopiesKeep"),
        tone: "danger",
      });
    }
    setBusy(true);
    try {
      const body = {
        video_playback_copies: videoPlaybackCopies,
        ...(deleteExisting ? { delete_existing_copies: true } : {}),
        ...(regenerate ? { regenerate_existing_copies: true } : {}),
      };
      const next = await browserApiFetch<MediaSettings>(API, { method: "PATCH", body: JSON.stringify(body) });
      setState(next);
      if (deleteExisting) {
        toast(t("copiesDeleted", { size: formatFileSize(next.freed_bytes ?? 0, locale) }), "success");
      } else if (regenerate) {
        toast(t("regenerateQueued", { count: next.requeued_videos ?? 0 }), "success");
      } else {
        toast(t("saved"), "success");
      }
    } catch (error) {
      toast(error instanceof Error && error.message ? error.message : t("saveFailed"), "error");
    } finally {
      setBusy(false);
    }
  }

  return (
    <div className="tenant-media-settings" id="media-settings" data-search-anchor="media-settings">
      <div className="eyebrow">{t("title")}</div>
      {loadFailed ? (
        <p className="muted">{t("loadFailed")}</p>
      ) : (
        <label className="docverify-toggle">
          <input
            type="checkbox"
            role="switch"
            disabled={busy || state === null}
            checked={state?.video_playback_copies ?? true}
            onChange={(event) => void save(event.target.checked)}
          />
          <span className="album-picker-switch-track" aria-hidden="true" />
          <span className="docverify-toggle-text">
            <span className="docverify-toggle-label">{t("copiesLabel")}</span>
            <span className="docverify-toggle-hint">{t("copiesHint")}</span>
          </span>
        </label>
      )}
      {showStatus && state ? (
        <p className="field-help" data-testid="media-settings-status">
          {state.copies_count > 0
            ? t("statusCopies", { count: state.copies_count, size: formatFileSize(state.copies_bytes, locale), without: state.videos_without_copies })
            : t("statusNoCopies", { without: state.videos_without_copies })}
        </p>
      ) : null}
    </div>
  );
}
