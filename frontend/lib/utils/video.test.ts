import { describe, expect, it } from "vitest";

import type { FileOverviewItem } from "@/types/api";
import { formatDuration, hasPlaybackCopy, isVideoItem, videoDisplayState } from "./video";

type VideoFields = Parameters<typeof videoDisplayState>[0];
const base: VideoFields = { video_state: "ready", video_error: null, video_playback_mode: "original", playback_url: "/api/stored-files/v/playback", scan_status: "clean" };

describe("formatDuration", () => {
  it("formatiert Minuten und Sekunden", () => {
    expect(formatDuration(0)).toBe("0:00");
    expect(formatDuration(400)).toBe("0:01");
    expect(formatDuration(9_000)).toBe("0:09");
    expect(formatDuration(65_400)).toBe("1:05");
    expect(formatDuration(59 * 60_000 + 59_000)).toBe("59:59");
  });
  it("zeigt ab einer Stunde h:mm:ss", () => {
    expect(formatDuration(3_600_000)).toBe("1:00:00");
    expect(formatDuration(3_600_000 + 5 * 60_000 + 7_000)).toBe("1:05:07");
  });
  it("liefert null ohne gültige Dauer", () => {
    expect(formatDuration(null)).toBeNull();
    expect(formatDuration(undefined)).toBeNull();
    expect(formatDuration(-1)).toBeNull();
    expect(formatDuration(Number.NaN)).toBeNull();
  });
});

describe("videoDisplayState", () => {
  it("unterscheidet Verarbeitung, Sperre und Abspielbarkeit", () => {
    expect(videoDisplayState(base)).toBe("playable");
    expect(videoDisplayState({ ...base, video_state: "processing", playback_url: null })).toBe("processing");
    expect(videoDisplayState({ ...base, video_state: "pending" })).toBe("processing");
    expect(videoDisplayState({ ...base, scan_status: "pending" })).toBe("processing");
    expect(videoDisplayState({ ...base, video_state: "blocked" })).toBe("blocked");
    expect(videoDisplayState({ ...base, scan_status: "infected" })).toBe("blocked");
  });
  it("ohne abspielbare Fassung: zu lang, fehlgeschlagen oder nur Download", () => {
    expect(videoDisplayState({ ...base, video_state: "failed", video_error: "too_long", playback_url: null })).toBe("too_long");
    expect(videoDisplayState({ ...base, video_state: "failed", video_error: "unreadable", playback_url: null })).toBe("failed");
    expect(videoDisplayState({ ...base, video_playback_mode: "none", playback_url: null })).toBe("download_only");
    expect(videoDisplayState({ ...base, video_playback_mode: "none" })).toBe("download_only");
  });
  it("ein langes Original, das der Browser kann, bleibt abspielbar", () => {
    expect(videoDisplayState({ ...base, video_error: "too_long" })).toBe("playable");
    // ready + quota: Original abspielbar, nur die Kopie fehlt
    expect(videoDisplayState({ ...base, video_error: "quota" })).toBe("playable");
    expect(videoDisplayState({ ...base, video_error: "copies_disabled", video_playback_mode: "none", playback_url: null })).toBe("download_only");
  });
});

describe("hasPlaybackCopy / isVideoItem", () => {
  it("bietet MP4 nur mit erzeugter Kopie an", () => {
    expect(hasPlaybackCopy({ video_state: "ready", video_playback_mode: "transcode" })).toBe(true);
    expect(hasPlaybackCopy({ video_state: "ready", video_playback_mode: "remux" })).toBe(true);
    expect(hasPlaybackCopy({ video_state: "ready", video_playback_mode: "original" })).toBe(false);
    expect(hasPlaybackCopy({ video_state: "processing", video_playback_mode: "transcode" })).toBe(false);
  });
  it("erkennt Videos über is_video oder media_kind", () => {
    expect(isVideoItem({ is_video: true } as FileOverviewItem)).toBe(true);
    expect(isVideoItem({ media_kind: "video" } as FileOverviewItem)).toBe(true);
    expect(isVideoItem({ media_kind: "image", is_video: false } as FileOverviewItem)).toBe(false);
    expect(isVideoItem({} as FileOverviewItem)).toBe(false);
  });
});
