export const SUPPORTED_UPLOAD_EXTENSIONS = ["pdf", "jpg", "jpeg", "png", "gif", "webp", "doc", "docx", "xls", "xlsx", "ppt", "pptx", "pages", "key", "numbers", "heic", "heif"];
// Videos (1.10): wie in der Galerie MP4/M4V/MOV, Grenze je Abgabe (max_video_size_mb, bis 1 GiB).
// Nur angeboten, wenn der Server Videos annimmt (maxVideoSizeMb > 0).
export const VIDEO_UPLOAD_EXTENSIONS = ["mp4", "mov", "m4v"];
// Grenze einer ganzen Anfrage (abgabebox-backend MAX_UPLOAD_REQUEST_BYTES, 2 GiB)
export const MAX_SELECTION_BYTES = 2 * 1024 ** 3;

/** Grundsätzlich angenommene Endungen - mit Videos, wenn der Server sie annimmt. */
export function supportedExtensions(maxVideoSizeMb: number): string[] {
  return maxVideoSizeMb > 0 ? [...SUPPORTED_UPLOAD_EXTENSIONS, ...VIDEO_UPLOAD_EXTENSIONS] : SUPPORTED_UPLOAD_EXTENSIONS;
}

// Extracted from upload-form.tsx (audit A5, 2026-08-16) so the client-side file validation
// - the reviewer's only defense before a request goes out from this unauthenticated public
// form - is a plain, unit-testable function instead of logic only reachable by rendering the
// whole component. Server-side validation is still authoritative (see abgabebox-backend); this
// is purely the first line of feedback for the person uploading.
//
// Returns a machine-readable `code` (+ `params` for the message's placeholders) instead of a
// finished text: this is a plain function, not a component, so it cannot call useTranslations()
// itself - the caller (upload-form.tsx) maps `code` to messages.upload.errors.<code> via
// next-intl. Keeps this file free of any UI-language concern and easy to unit-test against the
// stable code instead of brittle, locale-dependent substring text.
export type UploadValidationError =
  | { code: "tooManyFiles" }
  | { code: "selectionTooLarge" }
  | { code: "maxFilesTotal"; params: { maxFiles: number; remaining: number } }
  // kind "missing": Datei ohne Endung (ICU-select in der Meldung), sonst "extension"
  | { code: "unsupportedType"; params: { filename: string; extension: string; kind: "extension" | "missing"; allowed: string } }
  | { code: "disallowedType"; params: { filename: string; allowed: string } }
  | { code: "fileTooLarge"; params: { filename: string; maxFileSizeMb: number } };

export type UploadValidationResult = { ok: true } | ({ ok: false } & UploadValidationError);

export function getExtension(filename: string): string {
  const parts = filename.split(".");
  return parts.length > 1 ? parts.pop()!.toLowerCase() : "";
}

// Bildformate mit möglichen GPS-Metadaten. HEIC/HEIF liefern im Browser oft keinen MIME-Typ,
// darum zusätzlich die Endung.
const IMAGE_EXTENSIONS = new Set(["jpg", "jpeg", "png", "gif", "webp", "heic", "heif"]);

export function isImageFile(file: File): boolean {
  return file.type.startsWith("image/") || IMAGE_EXTENSIONS.has(getExtension(file.name));
}

export function isVideoFile(file: File): boolean {
  return VIDEO_UPLOAD_EXTENSIONS.includes(getExtension(file.name));
}

/** Fotos und Videos können einen Standort tragen (Option «Standort mitsenden»). */
export function mayCarryLocation(file: File): boolean {
  return isImageFile(file) || isVideoFile(file);
}

export function validateUploadFiles(
  selected: File[],
  {
    maxFiles,
    allowedFileTypes,
    maxFileSizeMb,
    maxVideoSizeMb = 0,
    alreadyUploaded = 0,
  }: { maxFiles: number | null; allowedFileTypes: string[]; maxFileSizeMb: number; maxVideoSizeMb?: number; alreadyUploaded?: number }
): UploadValidationResult {
  if (selected.length > 50) return { ok: false, code: "tooManyFiles" };
  if (selected.reduce((sum, file) => sum + file.size, 0) > MAX_SELECTION_BYTES) {
    return { ok: false, code: "selectionTooLarge" };
  }
  // maxFiles = null bedeutet unbegrenzt viele Dateien (siehe Admin-Bereich, Feld "Max.
  // Dateien" leer gelassen). Das Limit gilt kumulativ ueber alle bisherigen Uploads dieses
  // Elements hinweg, nicht nur fuer diese eine Auswahl - siehe alreadyUploaded.
  if (maxFiles !== null) {
    const remaining = Math.max(0, maxFiles - alreadyUploaded);
    if (selected.length > remaining) {
      return { ok: false, code: "maxFilesTotal", params: { maxFiles, remaining } };
    }
  }
  const supported = supportedExtensions(maxVideoSizeMb);
  const unsupported = selected.find((file) => !supported.includes(getExtension(file.name)));
  if (unsupported) {
    const extension = getExtension(unsupported.name);
    // Erlaubt ist, was die Abgabe einschränkt - sonst alle grundsätzlich unterstützten Formate
    const allowedList = allowedFileTypes.length > 0 ? allowedFileTypes.filter((t) => supported.includes(t.toLowerCase())) : supported;
    return {
      ok: false,
      code: "unsupportedType",
      params: {
        filename: unsupported.name,
        extension: extension.toUpperCase(),
        kind: extension ? "extension" : "missing",
        allowed: allowedList.map((t) => t.toUpperCase()).join(", "),
      },
    };
  }
  if (allowedFileTypes.length > 0) {
    const allowed = allowedFileTypes.map((t) => t.toLowerCase());
    const typeLabel = allowedFileTypes.map((t) => t.toUpperCase()).join(", ");
    const wrongType = selected.find((f) => !allowed.includes(getExtension(f.name)));
    if (wrongType) {
      return { ok: false, code: "disallowedType", params: { filename: wrongType.name, allowed: typeLabel } };
    }
  }
  // Videos nach ihrer eigenen Grenze, alles andere nach der Dateigrenze der Abgabe
  const limitMb = (file: File) => (isVideoFile(file) ? maxVideoSizeMb : maxFileSizeMb);
  const tooLarge = selected.find((f) => f.size > limitMb(f) * 1024 * 1024);
  if (tooLarge) {
    return { ok: false, code: "fileTooLarge", params: { filename: tooLarge.name, maxFileSizeMb: limitMb(tooLarge) } };
  }
  return { ok: true };
}

// Ob die Erfolgsseite «Weitere Datei hochladen» anbietet: nicht, wenn das Element voll ist oder
// das Backend es nach dieser Abgabe automatisch geschlossen hat (auto_close, `element_closed`) -
// ein weiterer Versuch scheiterte sonst an «Element ist nicht (mehr) offen».
export function canUploadMoreAfterSuccess({ maxFiles, uploadedSoFar, elementClosed }: { maxFiles: number | null; uploadedSoFar: number; elementClosed: boolean }): boolean {
  if (elementClosed) {
    return false;
  }
  return maxFiles === null || maxFiles - uploadedSoFar > 0;
}

// Stand «bereits hochgeladen» nach einer erfolgreichen Abgabe. Der Server verwirft identische Dateien
// still und meldet sie trotzdem als empfangen (die Antwort verrät Duplikate nicht): «vorher + gesendet»
// überschätzt den Stand dann, die Auswahl wäre zu früh gesperrt und «Weitere Datei hochladen» fehlte.
// Massgebend ist der Zähler der Elementliste (öffentlich, uploaded_count); ohne ihn (Abruf gescheitert,
// Element inzwischen geschlossen) bleibt die Schätzung.
export function uploadedCountAfterSuccess({ previous, sent, elements, elementRef }: {
  previous: number;
  sent: number;
  elements: { element_ref: string; uploaded_count: number }[] | null;
  elementRef: string;
}): number {
  const count = elements?.find((element) => element.element_ref === elementRef)?.uploaded_count;
  return typeof count === "number" && Number.isInteger(count) && count >= 0 ? count : previous + sent;
}
