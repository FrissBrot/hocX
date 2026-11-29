"use client";

import { useEffect, useRef, useState } from "react";
import { useTranslations } from "next-intl";

import { browserApiBaseUrl } from "@/lib/api/client";
import { videoDisplayState } from "@/lib/utils/video";
import type { FileOverviewItem } from "@/types/api";
import { useVideoPlayback } from "./use-video-playback";

/**
 * Bühne der Foto-Ansicht für ein Video: nach POST …/video/prepare ein natives `<video controls>`
 * mit der für die Person richtigen Fassung (`playback_url`), sonst Poster mit Zustandshinweis.
 * Tastatur: Liegt der Fokus im Player, gehören Pfeile/Leertaste ihm (Dispatcher, use-shortcut.ts);
 * sonst blättern die Pfeile weiter. Beim Wechsel des Mediums wird das alte Video angehalten.
 */
export function PhotoViewerVideo({ item }: { item: FileOverviewItem }) {
  const t = useTranslations("photos.viewer.video");
  const displayState = videoDisplayState(item);
  // Auch während der Verarbeitung nachfragen: prepare meldet «processing» und die Ansicht wartet mit.
  const canPrepare = displayState === "playable" || displayState === "processing";
  const playback = useVideoPlayback(item.id, canPrepare);
  const videoRef = useRef<HTMLVideoElement>(null);
  const posterPath = item.poster_url ?? item.thumbnail_url;
  const posterUrl = posterPath ? `${browserApiBaseUrl}${posterPath}` : null;
  const [posterFailedUrl, setPosterFailedUrl] = useState<string | null>(null);
  const showPoster = posterUrl !== null && posterFailedUrl !== posterUrl;

  useEffect(() => {
    const video = videoRef.current;
    return () => {
      // Wechsel weg vom Video (anderes Medium, Ansicht geschlossen): Ton sofort aus.
      video?.pause();
    };
  }, [item.id, playback.src]);

  if (playback.phase === "ready" && playback.src) {
    return (
      <video
        key={`${item.id}:${playback.src}`}
        ref={videoRef}
        className="photo-viewer-video"
        src={`${browserApiBaseUrl}${playback.src}`}
        poster={showPoster ? posterUrl ?? undefined : undefined}
        controls
        playsInline
        preload="metadata"
        aria-label={item.original_name}
        onError={playback.onPlaybackError}
      />
    );
  }

  const message = (() => {
    if (displayState === "blocked") return t("blocked");
    if (displayState === "too_long") return t("tooLong");
    if (displayState === "failed") return t("failed");
    if (displayState === "download_only") {
      if (item.video_error === "copies_disabled") return t("downloadOnlyCopiesDisabled");
      return item.video_error === "quota" ? t("downloadOnlyQuota") : t("downloadOnly");
    }
    if (playback.phase === "timeout") return t("timeout");
    if (playback.phase === "failed") return t("failed");
    if (playback.phase === "unavailable") return t("downloadOnly");
    if (playback.phase === "processing" || displayState === "processing") return t("processing");
    return t("preparing");
  })();
  const waiting = canPrepare && (playback.phase === "idle" || playback.phase === "preparing" || playback.phase === "processing");
  const downloadable = displayState !== "blocked";

  return (
    <>
      {showPoster ? (
        // eslint-disable-next-line @next/next/no-img-element -- Poster kommt authentifiziert von der API
        <img src={posterUrl ?? undefined} alt={item.original_name} className="photo-viewer-img" onError={() => setPosterFailedUrl(posterUrl)} />
      ) : (
        <span className="photo-viewer-video-blank" aria-hidden="true" />
      )}
      <div className="photo-viewer-video-status" role="status">
        {waiting ? <span className="photo-viewer-loading-spinner" aria-hidden="true" /> : null}
        <span>{message}</span>
        {!waiting && downloadable ? (
          <a className="button-secondary photo-viewer-video-download" href={`${browserApiBaseUrl}/api/stored-files/${item.id}/download?part=original`}>
            {t("downloadOriginal")}
          </a>
        ) : null}
      </div>
    </>
  );
}
