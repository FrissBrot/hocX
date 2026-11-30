"use client";

import { useCallback, useEffect, useState } from "react";

import { browserApiFetch } from "@/lib/api/client";
import type { VideoPrepareResult } from "@/types/api";

// Bereinigte Fassung (Action-Cam/Drohne ohne Standortrecht) oder Abspielkopie, die gerade entsteht:
// alle 4 s erneut fragen, höchstens etwa 5 min lang, dann einen Hinweis zeigen.
export const VIDEO_PREPARE_POLL_MS = 4000;
export const VIDEO_PREPARE_MAX_ATTEMPTS = 75;
// GET playback antwortet mit 425 (noch nicht bereit) - das <video> meldet nur «Fehler». So oft wird
// nach einem Abspielfehler erneut vorbereitet, bevor die Ansicht «Kann nicht abgespielt werden» zeigt.
const MAX_PLAYBACK_RETRIES = 2;

export type VideoPlaybackPhase = "idle" | "preparing" | "processing" | "ready" | "timeout" | "failed" | "unavailable";

export type VideoPlayback = {
  phase: VideoPlaybackPhase;
  src: string | null;
  /** onError des <video>: wie «wird vorbereitet» behandeln (425) und neu anfragen. */
  onPlaybackError: () => void;
};

/**
 * Fragt POST /stored-files/{id}/video/prepare beim Öffnen eines Videos und wiederholt die Anfrage,
 * solange die Fassung vorbereitet wird. `enabled` false: nichts anfragen (Bild, gesperrtes oder nicht
 * abspielbares Video). Beim Wechsel des Mediums bricht ein laufendes Nachfragen ab.
 */
export function useVideoPlayback(fileId: string, enabled: boolean): VideoPlayback {
  const [state, setState] = useState<{ fileId: string; phase: VideoPlaybackPhase; src: string | null; run: number; retries: number }>({
    fileId,
    phase: "idle",
    src: null,
    run: 0,
    retries: 0,
  });
  const current = state.fileId === fileId ? state : { fileId, phase: "idle" as VideoPlaybackPhase, src: null, run: 0, retries: 0 };
  if (current !== state) setState(current);
  const { run } = current;

  useEffect(() => {
    if (!enabled) return;
    let cancelled = false;
    let timer: ReturnType<typeof setTimeout> | null = null;
    let attempts = 0;
    const update = (phase: VideoPlaybackPhase, src: string | null = null) => {
      if (!cancelled) setState((prev) => (prev.fileId === fileId ? { ...prev, phase, src } : prev));
    };

    async function ask() {
      attempts += 1;
      try {
        const result = await browserApiFetch<VideoPrepareResult>(`/api/stored-files/${fileId}/video/prepare`, { method: "POST" });
        if (cancelled) return;
        if (result?.status === "ready" && result.playback_url) {
          update("ready", result.playback_url);
          return;
        }
        if (result?.status === "preparing" || result?.status === "processing") {
          if (attempts >= VIDEO_PREPARE_MAX_ATTEMPTS) {
            update("timeout");
            return;
          }
          update(result.status);
          timer = setTimeout(() => void ask(), VIDEO_PREPARE_POLL_MS);
          return;
        }
        update(result?.status === "failed" ? "failed" : "unavailable");
      } catch {
        if (!cancelled) update("failed");
      }
    }

    update("preparing");
    void ask();
    return () => {
      cancelled = true;
      if (timer) clearTimeout(timer);
    };
  }, [fileId, enabled, run]);

  const onPlaybackError = useCallback(() => {
    setState((prev) => {
      if (prev.fileId !== fileId || prev.phase !== "ready") return prev;
      if (prev.retries >= MAX_PLAYBACK_RETRIES) return { ...prev, phase: "failed", src: null };
      return { ...prev, phase: "preparing", src: null, run: prev.run + 1, retries: prev.retries + 1 };
    });
  }, [fileId]);

  return { phase: enabled ? current.phase : "idle", src: enabled ? current.src : null, onPlaybackError };
}
