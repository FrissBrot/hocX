"use client";

import { useEffect, useState } from "react";
import { useTranslations } from "next-intl";

import { useToast } from "@/contexts/toast-context";
import { browserApiFetch } from "@/lib/api/client";
import type { MediaSettings } from "@/types/api";

const API = "/api/media-settings";

/**
 * Mandanten-Einstellung «Abspielkopien speichern» (Videos, 1.8) im Speicherbereich von
 * Abo und Nutzung. Nur mit settings.manage eingebunden; der Schalter speichert sofort (PATCH).
 */
export function MediaSettingsSection() {
  const t = useTranslations("tenantSettings.mediaSettings");
  const toast = useToast();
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
    setBusy(true);
    try {
      setState(await browserApiFetch<MediaSettings>(API, { method: "PATCH", body: JSON.stringify({ video_playback_copies: videoPlaybackCopies }) }));
      toast(t("saved"), "success");
    } catch (error) {
      toast(error instanceof Error && error.message ? error.message : t("saveFailed"), "error");
    } finally {
      setBusy(false);
    }
  }

  return (
    <div className="tenant-media-settings" id="media-settings">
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
    </div>
  );
}
