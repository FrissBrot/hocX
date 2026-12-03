import { afterEach, describe, expect, it, vi } from "vitest";

const browserApiFetchMock = vi.fn();
const browserApiUploadMock = vi.fn();

vi.mock("@/lib/api/client", () => ({
  browserApiBaseUrl: "",
  browserApiFetch: (...args: unknown[]) => browserApiFetchMock(...args),
  browserApiUpload: (...args: unknown[]) => browserApiUploadMock(...args),
}));

import { createGalleryTransferStore, transferredFileCount, type GalleryTransfer } from "./gallery-transfer-store";

function files(count: number): File[] {
  return Array.from({ length: count }, (_, index) => new File([new Uint8Array(10)], `bild-${index}.jpg`, { type: "image/jpeg" }));
}

function abortable(signal: AbortSignal): Promise<never> {
  return new Promise((_, reject) => {
    signal.addEventListener("abort", () => reject(new DOMException("aborted", "AbortError")));
  });
}

afterEach(() => {
  browserApiFetchMock.mockReset();
  browserApiUploadMock.mockReset();
});

describe("Galerie-Upload-Store", () => {
  it("überträgt in Paketen, meldet jeden Auftrag und gibt die Dateien nach Abschluss frei", async () => {
    browserApiFetchMock.mockResolvedValue({ id: "uj-1" });
    browserApiUploadMock.mockImplementation(() => Promise.resolve({ id: `job-${browserApiUploadMock.mock.calls.length}` }));
    const onQueued = vi.fn();
    const onSessionEnd = vi.fn();
    const store = createGalleryTransferStore({ onQueued, onSessionEnd });
    const selection = files(60);

    expect(store.start({ files: selection, analyses: [], estimatedTakenOn: null, includeGps: true })).toBe(true);
    // Eine zweite Übertragung ersetzt die laufende nie.
    expect(store.start({ files: files(1), analyses: [], estimatedTakenOn: null, includeGps: true })).toBe(false);
    // Nur Referenzen, keine Kopien.
    expect(store.getState()?.files[0]).toBe(selection[0]);

    await vi.waitFor(() => expect(onSessionEnd).toHaveBeenCalled());
    expect(onQueued).toHaveBeenCalledTimes(2);
    expect(onSessionEnd).toHaveBeenCalledWith({ jobIds: ["job-1", "job-2"], precheckResults: [], uploadJobId: "uj-1" }, "done", { uploadedCount: 60, uploadTotal: 60, skippedCount: 0 });
    expect(store.getState()).toBeNull();
    expect(store.isRunning()).toBe(false);
  });

  it("Abbruch behält fertige Pakete und nennt die Anzahl übertragener Dateien", async () => {
    browserApiFetchMock.mockResolvedValue(null);
    browserApiUploadMock
      .mockImplementationOnce(() => Promise.resolve({ id: "job-1" }))
      .mockImplementationOnce((_url: string, _body: FormData, options: { signal: AbortSignal }) => abortable(options.signal));
    const onSessionEnd = vi.fn();
    const store = createGalleryTransferStore({ onSessionEnd });
    store.start({ files: files(51), analyses: [], estimatedTakenOn: null, includeGps: true });

    await vi.waitFor(() => expect(browserApiUploadMock).toHaveBeenCalledTimes(2));
    expect(store.getState()?.uploadedCount).toBe(50);
    await store.cancel();

    expect(onSessionEnd).toHaveBeenCalledWith({ jobIds: ["job-1"], precheckResults: [], uploadJobId: null }, "cancelled", { uploadedCount: 50, uploadTotal: 51, skippedCount: 0 });
    expect(store.getState()).toBeNull();
  });

  it("hält einen Fehler fest, bis der Dialog ihn übernimmt", async () => {
    browserApiFetchMock.mockResolvedValue(null);
    browserApiUploadMock.mockRejectedValue(new Error("Netzwerkfehler"));
    const onSessionEnd = vi.fn();
    const store = createGalleryTransferStore({ onSessionEnd });
    store.start({ files: files(2), analyses: [], estimatedTakenOn: null, includeGps: false });

    await vi.waitFor(() => expect(store.getState()?.phase).toBe("failed"));
    expect(store.getState()?.error).toBe("Netzwerkfehler");
    expect(store.getState()?.fileStates).toEqual(["failed", "failed"]);
    expect(store.isRunning()).toBe(false);
    // Nichts eingereiht: keine Sitzungsmeldung.
    expect(onSessionEnd).not.toHaveBeenCalled();
    store.dismiss();
    expect(store.getState()).toBeNull();
  });

  it("zählt Dateien des laufenden Pakets erst, wenn sie vollständig gesendet sind", () => {
    const selection = files(3);
    const transfer: GalleryTransfer = {
      id: "x",
      phase: "uploading",
      files: selection,
      fileStates: ["uploading", "uploading", "uploading"],
      progress: { loaded: 25, total: 30 },
      batch: { current: 1, total: 1, indexes: [0, 1, 2] },
      uploadTotal: 3,
      uploadedCount: 0,
      error: null,
    };
    expect(transferredFileCount(transfer)).toBe(2);
    // Alles gesendet: das letzte zählt erst nach Annahme durch den Server.
    expect(transferredFileCount({ ...transfer, progress: { loaded: 30, total: 30 } })).toBe(2);
  });
});
