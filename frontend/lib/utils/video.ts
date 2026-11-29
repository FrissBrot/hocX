// Videos in der Galerie (1.8.0, Plan 2026-11-29-videos): gemeinsame Hilfen für Kachel, Foto-Ansicht
// und Upload. Zustand und Fehlergrund kommen vom Backend (FileOverviewItem.video_state/video_error).

import type { FileOverviewItem } from "@/types/api";

/** Dauer als «m:ss» bzw. ab einer Stunde «h:mm:ss» (wie Videoplayer). null/ungültig → null. */
export function formatDuration(durationMs: number | null | undefined): string | null {
  if (durationMs === null || durationMs === undefined || !Number.isFinite(durationMs) || durationMs < 0) return null;
  // Auf ganze Sekunden runden; unter einer Sekunde gilt 0:01, damit ein kurzer Clip nicht «0:00» zeigt.
  const totalSeconds = durationMs > 0 ? Math.max(1, Math.round(durationMs / 1000)) : 0;
  const hours = Math.floor(totalSeconds / 3600);
  const minutes = Math.floor((totalSeconds % 3600) / 60);
  const seconds = totalSeconds % 60;
  const ss = String(seconds).padStart(2, "0");
  if (hours > 0) return `${hours}:${String(minutes).padStart(2, "0")}:${ss}`;
  return `${minutes}:${ss}`;
}

/** Das Element ist ein Video der Galerie (nicht Live-Photo-Clip, der hängt am Foto). */
export function isVideoItem(item: Pick<FileOverviewItem, "is_video" | "media_kind">): boolean {
  return item.is_video === true || item.media_kind === "video";
}

/**
 * Was Kachel und Foto-Ansicht für ein Video zeigen:
 * - `blocked`: Virenprüfung hat es gesperrt
 * - `processing`: Media-Worker arbeitet noch (Poster/Kopie fehlen)
 * - `too_long`: länger als 30 min, wird nicht umgewandelt (nur Download)
 * - `failed`: kann nicht abgespielt werden (Datei unlesbar, Zeitüberschreitung …), nur Download
 * - `download_only`: verarbeitet, aber keine abspielbare Fassung (z. B. HEVC ohne Kopie, weil der
 *   Verein Abspielkopien abgeschaltet hat, oder Kopie fehlt wegen Kontingent)
 * - `playable`: abspielbar über playback_url
 */
export type VideoDisplayState = "blocked" | "processing" | "too_long" | "failed" | "download_only" | "playable";

export function videoDisplayState(
  item: Pick<FileOverviewItem, "video_state" | "video_error" | "video_playback_mode" | "playback_url" | "scan_status">,
): VideoDisplayState {
  if (item.video_state === "blocked" || item.scan_status === "error" || item.scan_status === "infected") return "blocked";
  if (item.video_state === "pending" || item.video_state === "processing" || item.scan_status === "pending") return "processing";
  // Abspielbar entscheidet allein playback_url: ein langes H.264-Original läuft auch ohne Kopie.
  if (item.playback_url && item.video_playback_mode !== "none") return "playable";
  if (item.video_error === "too_long") return "too_long";
  if (item.video_state === "failed") return "failed";
  return "download_only";
}

/** Die Abspielkopie (MP4) gibt es als eigenen Download nur, wenn sie tatsächlich erzeugt wurde. */
export function hasPlaybackCopy(item: Pick<FileOverviewItem, "video_state" | "video_playback_mode">): boolean {
  return item.video_state === "ready" && (item.video_playback_mode === "remux" || item.video_playback_mode === "transcode");
}
