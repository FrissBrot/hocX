import { describe, expect, it } from "vitest";
import {
  hasLargeVideo,
  hasLargeZip,
  photoUploadProblem,
  PHOTO_MAX_BYTES,
  PHOTO_ZIP_MAX_BYTES,
  PHOTO_ZIP_SLOW_LINE_WARNING_BYTES,
  VIDEO_MAX_BYTES,
  VIDEO_SLOW_LINE_WARNING_BYTES,
  videoIndexes,
} from "./upload-limits";
import { pairLiveClips } from "./live-photo";
const file = (name: string, size: number) => ({ name, size }) as File;
const clips = (files: File[]) => new Set(pairLiveClips(files.map((entry) => entry.name)).values());

describe("Foto-Uploadgrenzen", () => {
  it("akzeptiert ein ZIP mit exakt 10 GiB, aber keinen weiteren Byte", () => {
    expect(photoUploadProblem([file("photos.zip", PHOTO_ZIP_MAX_BYTES)], new Set())).toBeNull();
    expect(photoUploadProblem([file("photos.zip", PHOTO_ZIP_MAX_BYTES + 1)], new Set())).toEqual({ code: "file_too_large", name: "photos.zip", maxBytes: PHOTO_ZIP_MAX_BYTES });
  });
  it("prüft Bilder und Live-Clips getrennt", () => {
    expect(photoUploadProblem([file("photo.jpg", PHOTO_MAX_BYTES)], new Set())).toBeNull();
    expect(photoUploadProblem([file("photo.jpg", PHOTO_MAX_BYTES + 1)], new Set())).toMatchObject({ code: "file_too_large", maxBytes: 100 * 1024 ** 2 });
    expect(photoUploadProblem([file("photo.mov", 31 * 1024 ** 2)], new Set([0]))).toMatchObject({ code: "file_too_large", maxBytes: 30 * 1024 ** 2 });
  });
  it("prüft Gesamtgrösse und Anzahl der Auswahl vor dem Senden", () => {
    // Mehr als ein Auftrag fasst, wird automatisch in mehrere Aufträge geteilt.
    expect(photoUploadProblem([file("a.zip", 6 * 1024 ** 3), file("b.zip", 6 * 1024 ** 3)], new Set())).toBeNull();
    expect(photoUploadProblem(Array.from({ length: 51 }, () => file("a.jpg", 1)), new Set())).toBeNull();
    expect(photoUploadProblem(Array.from({ length: 2001 }, () => file("a.jpg", 1)), new Set())).toEqual({ code: "too_many_files", max: 2000 });
    expect(photoUploadProblem(Array.from({ length: 6 }, (_, i) => file(`${i}.zip`, 9 * 1024 ** 3)), new Set())).toEqual({ code: "selection_too_large", maxGib: 50 });
  });
});

describe("Videos (1.8)", () => {
  it("nimmt ein einzelnes Video bis 1 GiB an", () => {
    const files = [file("ausflug.mp4", VIDEO_MAX_BYTES)];
    expect(photoUploadProblem(files, clips(files))).toBeNull();
    const tooLarge = [file("ausflug.MOV", VIDEO_MAX_BYTES + 1)];
    expect(photoUploadProblem(tooLarge, clips(tooLarge))).toEqual({ code: "file_too_large", name: "ausflug.MOV", maxBytes: VIDEO_MAX_BYTES });
  });
  it("ein Clip neben dem gleichnamigen Bild bleibt Live-Photo-Clip mit 30 MiB", () => {
    const files = [file("IMG_1.HEIC", 2 * 1024 ** 2), file("IMG_1.MOV", 40 * 1024 ** 2), file("IMG_2.MOV", 40 * 1024 ** 2)];
    const clipSet = clips(files);
    expect(videoIndexes(files, clipSet)).toEqual(new Set([2]));
    expect(photoUploadProblem(files, clipSet)).toMatchObject({ code: "file_too_large", name: "IMG_1.MOV", maxBytes: 30 * 1024 ** 2 });
    expect(photoUploadProblem([files[0], files[2]], clips([files[0], files[2]]))).toBeNull();
  });
  it("lehnt einzelne Videos ab, wenn der Betrieb sie abgeschaltet hat, Live-Clips nicht", () => {
    const live = [file("IMG_1.HEIC", 1), file("IMG_1.MOV", 1)];
    expect(photoUploadProblem(live, clips(live), { videosEnabled: false })).toBeNull();
    const single = [file("film.mp4", 1)];
    expect(photoUploadProblem(single, clips(single), { videosEnabled: false })).toEqual({ code: "videos_disabled", name: "film.mp4" });
  });
  it("warnt bei grossen Videos vor langsamer Leitung, nicht bei Live-Clips", () => {
    const big = [file("film.mp4", VIDEO_SLOW_LINE_WARNING_BYTES + 1)];
    expect(hasLargeVideo(big, clips(big))).toBe(true);
    expect(hasLargeVideo([file("film.mp4", VIDEO_SLOW_LINE_WARNING_BYTES)], new Set())).toBe(false);
    const live = [file("IMG_1.JPG", 1), file("IMG_1.MOV", VIDEO_SLOW_LINE_WARNING_BYTES + 1)];
    expect(hasLargeVideo(live, clips(live))).toBe(false);
  });
});

describe("hasLargeZip", () => {
  it("warnt nur bei ZIPs über der Grenze für langsame Leitungen (MAIN-OPS-013)", () => {
    expect(hasLargeZip([file("fotos.zip", PHOTO_ZIP_SLOW_LINE_WARNING_BYTES)])).toBe(false);
    expect(hasLargeZip([file("Fotos.ZIP", PHOTO_ZIP_SLOW_LINE_WARNING_BYTES + 1)])).toBe(true);
    expect(hasLargeZip([file("video.mov", PHOTO_ZIP_SLOW_LINE_WARNING_BYTES + 1)])).toBe(false);
  });
});
