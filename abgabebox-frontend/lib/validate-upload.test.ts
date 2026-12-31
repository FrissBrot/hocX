import { describe, expect, it } from "vitest";

import { canUploadMoreAfterSuccess, getExtension, isImageFile, isVideoFile, mayCarryLocation, supportedExtensions, uploadedCountAfterSuccess, validateUploadFiles } from "./validate-upload";

function fakeFile(name: string, sizeBytes: number): File {
  return new File([new Uint8Array(sizeBytes)], name);
}

describe("getExtension", () => {
  it("lowercases the extension", () => {
    expect(getExtension("Foto.JPG")).toBe("jpg");
  });

  it("returns empty string for a filename without an extension", () => {
    expect(getExtension("readme")).toBe("");
  });

  it("uses the last segment for filenames with multiple dots", () => {
    expect(getExtension("archiv.tar.gz")).toBe("gz");
  });
});

describe("validateUploadFiles", () => {
  const opts = { maxFiles: 2, allowedFileTypes: ["pdf", "jpg"], maxFileSizeMb: 5 };

  it("accepts a valid single file", () => {
    const result = validateUploadFiles([fakeFile("beleg.pdf", 1024)], opts);
    expect(result).toEqual({ ok: true });
  });

  it("rejects more files than maxFiles", () => {
    const files = [fakeFile("a.pdf", 100), fakeFile("b.pdf", 100), fakeFile("c.pdf", 100)];
    const result = validateUploadFiles(files, opts);
    expect(result.ok).toBe(false);
    if (!result.ok) {
      expect(result.code).toBe("maxFilesTotal");
      expect(result.params).toEqual({ maxFiles: 2, remaining: 2 });
    }
  });

  it("rejects a disallowed file extension", () => {
    const result = validateUploadFiles([fakeFile("script.exe", 100)], opts);
    expect(result.ok).toBe(false);
    if (!result.ok) {
      expect(result.code).toBe("unsupportedType");
      expect(result.params).toEqual({ filename: "script.exe", extension: "EXE", kind: "extension", allowed: "PDF, JPG" });
    }
  });

  it("rejects a file over the size limit", () => {
    const result = validateUploadFiles([fakeFile("gross.pdf", 6 * 1024 * 1024)], opts);
    expect(result.ok).toBe(false);
    if (!result.ok) {
      expect(result.code).toBe("fileTooLarge");
      expect(result.params).toEqual({ filename: "gross.pdf", maxFileSizeMb: 5 });
    }
  });

  it("accepts a file exactly at the size limit", () => {
    const result = validateUploadFiles([fakeFile("genau.pdf", 5 * 1024 * 1024)], opts);
    expect(result).toEqual({ ok: true });
  });

  it("rejects unsupported formats even when allowedFileTypes is empty", () => {
    const result = validateUploadFiles([fakeFile("anything.xyz", 100)], { ...opts, allowedFileTypes: [] });
    expect(result.ok).toBe(false);
  });

  it("names the supported formats when the assignment has no restriction", () => {
    const result = validateUploadFiles([fakeFile("anything.xyz", 100)], { ...opts, allowedFileTypes: [] });
    expect(result.ok).toBe(false);
    if (!result.ok && result.code === "unsupportedType") {
      expect(result.params.extension).toBe("XYZ");
      expect(result.params.allowed).toContain("PDF");
      expect(result.params.allowed).toContain("DOCX");
    }
  });

  it("marks files without extension as kind missing", () => {
    const result = validateUploadFiles([fakeFile("README", 100)], opts);
    expect(result.ok).toBe(false);
    if (!result.ok && result.code === "unsupportedType") {
      expect(result.params).toMatchObject({ extension: "", kind: "missing" });
    }
  });

  it("checks extension case-insensitively", () => {
    const result = validateUploadFiles([fakeFile("beleg.PDF", 100)], opts);
    expect(result).toEqual({ ok: true });
  });

  it("accounts for files already uploaded in a previous session (cumulative limit)", () => {
    const result = validateUploadFiles([fakeFile("a.pdf", 100), fakeFile("b.pdf", 100)], { ...opts, alreadyUploaded: 1 });
    expect(result.ok).toBe(false);
    if (!result.ok) {
      expect(result.code).toBe("maxFilesTotal");
      expect(result.params).toEqual({ maxFiles: 2, remaining: 1 });
    }
  });

  it("accepts exactly the remaining capacity after previous uploads", () => {
    const result = validateUploadFiles([fakeFile("a.pdf", 100)], { ...opts, alreadyUploaded: 1 });
    expect(result).toEqual({ ok: true });
  });

  it("allows any number of files when maxFiles is null (unlimited)", () => {
    const files = Array.from({ length: 50 }, (_, i) => fakeFile(`f${i}.pdf`, 100));
    const result = validateUploadFiles(files, { ...opts, maxFiles: null, alreadyUploaded: 1000 });
    expect(result).toEqual({ ok: true });
  });
});


it("allows exactly 2 GiB of payload and rejects one additional byte", () => {
  const opts = { maxFiles: null, allowedFileTypes: [], maxFileSizeMb: 100, maxVideoSizeMb: 1024 };
  const files = [{ name: "a.mp4", size: 1024 ** 3 }, { name: "b.mov", size: 1024 ** 3 }] as File[];
  expect(validateUploadFiles(files, opts)).toEqual({ ok: true });
  expect(validateUploadFiles([...files, { name: "c.pdf", size: 1 } as File], opts)).toMatchObject({ ok: false, code: "selectionTooLarge" });
});

describe("Videos (1.10)", () => {
  const video = (name: string, size: number) => ({ name, size }) as File;

  it("misst Videos an ihrer eigenen Grenze, Dokumente an der Dateigrenze", () => {
    const opts = { maxFiles: null, allowedFileTypes: [], maxFileSizeMb: 20, maxVideoSizeMb: 500 };
    expect(validateUploadFiles([video("clip.MOV", 400 * 1024 ** 2)], opts)).toEqual({ ok: true });
    expect(validateUploadFiles([video("clip.mp4", 501 * 1024 ** 2)], opts)).toEqual({
      ok: false, code: "fileTooLarge", params: { filename: "clip.mp4", maxFileSizeMb: 500 },
    });
    expect(validateUploadFiles([video("bericht.pdf", 21 * 1024 ** 2)], opts)).toMatchObject({ ok: false, code: "fileTooLarge" });
  });

  it("lehnt Videos ab, wenn der Server keine annimmt", () => {
    const result = validateUploadFiles([video("clip.mp4", 10)], { maxFiles: null, allowedFileTypes: [], maxFileSizeMb: 20, maxVideoSizeMb: 0 });
    expect(result).toMatchObject({ ok: false, code: "unsupportedType" });
  });

  it("zeigt Videos nur in der Liste erlaubter Typen, wenn sie angenommen werden", () => {
    expect(supportedExtensions(0)).not.toContain("mp4");
    expect(supportedExtensions(100)).toEqual(expect.arrayContaining(["mp4", "mov", "m4v"]));
  });

  it("bietet «Standort mitsenden» auch für Videos an", () => {
    expect(mayCarryLocation(new File(["x"], "clip.mov"))).toBe(true);
    expect(isVideoFile(new File(["x"], "clip.MP4"))).toBe(true);
    expect(mayCarryLocation(new File(["x"], "bericht.pdf"))).toBe(false);
  });
});
it("keeps a hard request count even for unlimited assignments", () => {
  const files = Array.from({ length: 51 }, () => ({ name: "a.pdf", size: 1 }) as File);
  expect(validateUploadFiles(files, { maxFiles: null, allowedFileTypes: [], maxFileSizeMb: 100 }).ok).toBe(false);
});

describe("isImageFile", () => {
  it("erkennt Bilder per MIME-Typ oder Endung", () => {
    expect(isImageFile(new File(["x"], "foto.jpg", { type: "image/jpeg" }))).toBe(true);
    expect(isImageFile(new File(["x"], "IMG_0001.HEIC", { type: "" }))).toBe(true);
    expect(isImageFile(new File(["x"], "bericht.pdf", { type: "application/pdf" }))).toBe(false);
    expect(isImageFile(new File(["x"], "tabelle.xlsx", { type: "" }))).toBe(false);
  });
});

describe("canUploadMoreAfterSuccess", () => {
  it("bietet keinen weiteren Upload an, wenn das Element automatisch geschlossen wurde", () => {
    expect(canUploadMoreAfterSuccess({ maxFiles: null, uploadedSoFar: 1, elementClosed: true })).toBe(false);
    expect(canUploadMoreAfterSuccess({ maxFiles: 5, uploadedSoFar: 1, elementClosed: true })).toBe(false);
  });

  it("richtet sich sonst nach dem verbleibenden Kontingent", () => {
    expect(canUploadMoreAfterSuccess({ maxFiles: null, uploadedSoFar: 3, elementClosed: false })).toBe(true);
    expect(canUploadMoreAfterSuccess({ maxFiles: 3, uploadedSoFar: 2, elementClosed: false })).toBe(true);
    expect(canUploadMoreAfterSuccess({ maxFiles: 3, uploadedSoFar: 3, elementClosed: false })).toBe(false);
  });
});

describe("uploadedCountAfterSuccess", () => {
  // Der Server verwirft identische Dateien still und meldet sie trotzdem als empfangen
  // (files_received bleibt stabil, damit die Antwort Duplikate nicht verrät): der Zähler darf
  // deshalb nicht blind um die Zahl der gesendeten Dateien wachsen.
  const elements = [{ element_ref: "event-a", uploaded_count: 1 }, { element_ref: "event-b", uploaded_count: 7 }];

  it("übernimmt den Stand des Servers statt vorher + gesendet (Duplikat wurde verworfen)", () => {
    expect(uploadedCountAfterSuccess({ previous: 1, sent: 1, elements, elementRef: "event-a" })).toBe(1);
  });

  it("zählt gesendete Dateien dazu, wenn der Stand nicht lesbar ist (Fehler, Element inzwischen geschlossen)", () => {
    expect(uploadedCountAfterSuccess({ previous: 1, sent: 2, elements: null, elementRef: "event-a" })).toBe(3);
    expect(uploadedCountAfterSuccess({ previous: 1, sent: 2, elements, elementRef: "event-zu" })).toBe(3);
  });

  it("ignoriert unbrauchbare Zähler des Servers", () => {
    const kaputt = [{ element_ref: "event-a", uploaded_count: -1 }];
    expect(uploadedCountAfterSuccess({ previous: 1, sent: 1, elements: kaputt, elementRef: "event-a" })).toBe(2);
  });
});
