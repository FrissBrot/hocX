import { renderHook } from "@testing-library/react";
import { describe, expect, it } from "vitest";

import { useUploadJobTexts } from "@/components/photos/viewer/photo-viewer-sidebar";
import type { UploadJobOfFile } from "@/types/api";

const JOB: UploadJobOfFile = {
  id: "j1", channel: "gallery", created_at: "2026-12-01T10:00:00Z", created_by_name: null, uploaded_count: 48, reconstructed: false,
};

describe("useUploadJobTexts (1.10.2)", () => {
  it("Upload bleibt «über Upload mit N Dateien», ohne Anbieter", () => {
    const { result } = renderHook(() => useUploadJobTexts(JOB));
    expect(result.current).toEqual({ linkText: "über Upload mit 48 Dateien ›", provider: null });
  });

  it("Datei-Import aus einem Cloud-Anbieter nennt den Anbieter", () => {
    const { result } = renderHook(() => useUploadJobTexts({ ...JOB, channel: "cloud_import", import_source: "dropbox", uploaded_count: 3 }));
    expect(result.current).toEqual({ linkText: "über Datei-Import aus Dropbox (3 Dateien) ›", provider: "Dropbox" });
  });

  it("ZIP-Import: Datei-Import ohne Anbieter, Herkunft bleibt", () => {
    const { result } = renderHook(() => useUploadJobTexts({ ...JOB, channel: "cloud_import", import_source: "zip", uploaded_count: 1 }));
    expect(result.current).toEqual({ linkText: "über Datei-Import (1 Datei) ›", provider: null });
  });

  it("ohne Vorgang nichts", () => {
    const { result } = renderHook(() => useUploadJobTexts(null));
    expect(result.current).toEqual({ linkText: null, provider: null });
  });
});
