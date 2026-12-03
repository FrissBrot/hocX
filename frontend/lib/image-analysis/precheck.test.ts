import { describe, expect, it } from "vitest";

import type { FileAnalysis } from "./analyze";
import type { UploadPrecheckResult } from "@/types/api";
import { fileMetadataHints, precheckSkips } from "./precheck";

function analysis(format: FileAnalysis["format"], sha: string): FileAnalysis {
  return {
    kind: "image",
    sha256: sha.repeat(64),
    analysis: "ok",
    format,
    captureDate: "present",
    metadata: { taken_at: "2024-05-01T10:00:00", gps: { latitude: 47.1, longitude: 8.2 } },
  };
}

describe("fileMetadataHints (IMGMETA-004)", () => {
  it("schickt für JPEG/PNG/WebP keine Browser-Hinweise (der Server liest die Datei selbst)", () => {
    expect(fileMetadataHints([analysis("jpeg", "a"), analysis("png", "b"), analysis("webp", "c")])).toBeNull();
  });

  it("schickt Hinweise nur für HEIC/HEIF-Dateien", () => {
    const hints = JSON.parse(fileMetadataHints([analysis("jpeg", "a"), analysis("heic", "b")]) ?? "[]");
    expect(hints).toHaveLength(1);
    expect(hints[0].sha256).toBe("b".repeat(64));
    expect(hints[0].metadata.gps).toEqual({ latitude: 47.1, longitude: 8.2 });
  });
});

describe("precheckSkips (Live Photos 1.12)", () => {
  const result = (status: UploadPrecheckResult["status"], hasLive?: boolean): UploadPrecheckResult => ({
    client_id: "0", status, file_id: "f", applied: [], conflicts: [], has_live_video: hasLive,
  });

  it("überspringt ein vorhandenes Bild samt Clip, wenn das Foto schon ein Live-Video hat", () => {
    const { skip, skipped } = precheckSkips(new Map([[0, result("already_exists", true)]]), new Map([[0, 1]]));
    expect([...skip].sort()).toEqual([0, 1]);
    expect(skipped.map(([index]) => index)).toEqual([0]);
  });

  it("lädt ein Live Photo hoch, dessen Bild vorhanden ist, aber noch kein Live-Video hat", () => {
    const { skip, skipped } = precheckSkips(new Map([[0, result("already_exists", false)], [2, result("metadata_updated")]]), new Map([[0, 1]]));
    expect([...skip]).toEqual([2]);
    expect(skipped.map(([index]) => index)).toEqual([2]);
  });

  it("lädt alles hoch, was neu ist oder ohne Abgleich blieb", () => {
    expect(precheckSkips(new Map([[0, result("upload_required")], [1, result("fallback_required")]]), new Map()).skip.size).toBe(0);
    expect(precheckSkips(null, new Map([[0, 1]])).skip.size).toBe(0);
  });
});
