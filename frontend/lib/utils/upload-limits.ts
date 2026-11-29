import { isLiveClipName } from "@/lib/utils/live-photo";

export const PHOTO_MAX_BYTES = 100 * 1024 ** 2;
export const PHOTO_ZIP_MAX_BYTES = 10 * 1024 ** 3;
// Live-Photo-Clip (IMG_1.MOV neben IMG_1.HEIC): gehört zum Foto, eigene, kleinere Grenze.
export const LIVE_CLIP_MAX_BYTES = 30 * 1024 ** 2;
// Einzelnes Video (MP4/MOV/M4V, 1.8.0): bis 1 GiB je Datei.
export const VIDEO_MAX_BYTES = 1024 ** 3;
// Ein Upload-Auftrag (Request) des Servers fasst höchstens 50 Dateien bzw. 10 GiB - grössere
// Auswahlen (z. B. ganze Ordner) teilt das Upload-Popup automatisch in mehrere Aufträge auf
// (siehe splitIntoBatches). Die Grenzen unten gelten für die gesamte Auswahl.
export const PHOTO_MAX_FILES = 50;
export const PHOTO_SELECTION_MAX_FILES = 2000;
export const PHOTO_SELECTION_MAX_BYTES = 50 * 1024 ** 3;
// Je Upload-Auftrag (Request): Traefik bricht Requests nach 1 h ab (readTimeout, MAIN-OPS-013) -
// länger zu warten bringt nichts.
export const PHOTO_UPLOAD_TIMEOUT_MS = 60 * 60 * 1000;
// Ab dieser Grösse kann ein ZIP bei langsamer Leitung (unter ~5 Mbit/s) die Stunde überschreiten.
export const PHOTO_ZIP_SLOW_LINE_WARNING_BYTES = 2 * 1024 ** 3;
// Ab dieser Grösse dauert ein Video bei langsamer Leitung (unter ~5 Mbit/s) lange (Hinweis wie beim ZIP).
export const VIDEO_SLOW_LINE_WARNING_BYTES = 200 * 1024 ** 2;

// Video-Typen für den Datei-Dialog. Ohne Betriebsschalter bleiben nur .mov/Quicktime für Live-Clips.
export const VIDEO_UPLOAD_ACCEPT = "video/mp4,video/quicktime,video/x-m4v,.mp4,.m4v,.mov";

export function hasLargeZip(files: File[]): boolean {
  return files.some((file) => file.name.toLowerCase().endsWith(".zip") && file.size > PHOTO_ZIP_SLOW_LINE_WARNING_BYTES);
}

/** Einzelne Videos (MP4/MOV/M4V ohne gleichnamiges Bild in der Auswahl) - kein Live-Photo-Clip. */
export function videoIndexes(files: Pick<File, "name">[], clipIndexes: Set<number>): Set<number> {
  const result = new Set<number>();
  files.forEach((file, index) => {
    if (isLiveClipName(file.name) && !clipIndexes.has(index)) result.add(index);
  });
  return result;
}

export function hasLargeVideo(files: File[], clipIndexes: Set<number>): boolean {
  const videos = videoIndexes(files, clipIndexes);
  return files.some((file, index) => videos.has(index) && file.size > VIDEO_SLOW_LINE_WARNING_BYTES);
}

/** Was vor dem Senden gegen die Auswahl spricht; die Oberfläche übersetzt (photos.galleryUpload.problems). */
export type PhotoUploadProblem =
  | { code: "too_many_files"; max: number }
  | { code: "selection_too_large"; maxGib: number }
  | { code: "file_too_large"; name: string; maxBytes: number }
  | { code: "videos_disabled"; name: string };

export function photoUploadProblem(
  files: File[],
  clipIndexes: Set<number>,
  { videosEnabled = true }: { videosEnabled?: boolean } = {},
): PhotoUploadProblem | null {
  if (files.length > PHOTO_SELECTION_MAX_FILES) return { code: "too_many_files", max: PHOTO_SELECTION_MAX_FILES };
  if (files.reduce((sum, file) => sum + file.size, 0) > PHOTO_SELECTION_MAX_BYTES) return { code: "selection_too_large", maxGib: PHOTO_SELECTION_MAX_BYTES / 1024 ** 3 };
  const videos = videoIndexes(files, clipIndexes);
  for (const [index, file] of files.entries()) {
    if (videos.has(index) && !videosEnabled) return { code: "videos_disabled", name: file.name };
    const max = /\.zip$/i.test(file.name)
      ? PHOTO_ZIP_MAX_BYTES
      : clipIndexes.has(index)
        ? LIVE_CLIP_MAX_BYTES
        : videos.has(index) ? VIDEO_MAX_BYTES : PHOTO_MAX_BYTES;
    if (file.size > max) return { code: "file_too_large", name: file.name, maxBytes: max };
  }
  return null;
}

/** Grösse als «10 GiB» bzw. «100 MiB» (nur für die festen Grenzen oben, ganzzahlig). */
export function formatLimit(bytes: number): string {
  return bytes >= 1024 ** 3 ? `${bytes / 1024 ** 3} GiB` : `${bytes / 1024 ** 2} MiB`; // i18n-ok: Einheitenkürzel, sprachneutral
}
