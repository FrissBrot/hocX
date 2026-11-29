import { describe, expect, it } from "vitest";

import {
  apiErrorCode,
  chunk,
  cloudSelectionMode,
  isPhotosPickerUri,
  photosPickerUrl,
  pickedFileIds,
  pickerTicket,
  safeReturnUrl,
  cleanRule,
  importProgress,
  isHiddenPath,
  moveItem,
  newRule,
  normalizeImportPath,
  pathedFromInput,
  isCloudSource,
  readCloudReturn,
  uploadBatches,
  cloudSubStep,
  connectionScopeMissing,
  isEmptyCancelledDraft,
  jobLimitShare,
  MAX_JOB_BYTES,
  MAX_JOB_FILES,
  plannedCount,
  wizardStep,
  type ImportJob,
} from "./file-import";

function fileOf(name: string, size: number, relative?: string): File {
  const file = new File([new Uint8Array(size)], name);
  if (relative) Object.defineProperty(file, "webkitRelativePath", { value: relative });
  return file;
}

describe("file-import helpers", () => {
  it("keeps relative folder paths and drops system files", () => {
    const files = [fileOf("a.jpg", 1, "Verein/Fotos/a.jpg"), fileOf(".DS_Store", 1, "Verein/.DS_Store"), fileOf("x", 1, "Verein/__MACOSX/x")];
    expect(pathedFromInput(files).map((entry) => entry.path)).toEqual(["Verein/Fotos/a.jpg"]);
    expect(isHiddenPath("a/Thumbs.db")).toBe(true);
    expect(isHiddenPath("a/b.pdf")).toBe(false);
  });

  it("normalizes paths like the backend", () => {
    expect(normalizeImportPath("Ordner\\Unter\\./a.pdf")).toBe("Ordner/Unter/a.pdf");
    expect(normalizeImportPath("../x/../a.pdf")).toBe("x/a.pdf");
    expect(normalizeImportPath("Café/a.jpg")).toBe("Café/a.jpg");
  });

  it("splits uploads by file count and bytes", () => {
    const files = [1, 2, 3, 4, 5].map((n) => ({ path: `p${n}`, file: fileOf(`f${n}`, n * 10) }));
    expect(uploadBatches(files, 2, 1000).map((batch) => batch.length)).toEqual([2, 2, 1]);
    expect(uploadBatches(files, 10, 35).map((batch) => batch.map((entry) => entry.path))).toEqual([["p1", "p2"], ["p3"], ["p4"], ["p5"]]);
    expect(chunk([1, 2, 3], 2)).toEqual([[1, 2], [3]]);
  });

  it("sends only the fields of the chosen action", () => {
    const rule = newRule("set_date");
    rule.action.tags = ["alt"];
    rule.action.date = "2019-07-01";
    rule.match.path_glob = "  *.jpg ";
    const cleaned = cleanRule(rule);
    expect(cleaned.action).toEqual({ type: "set_date", date: "2019-07-01" });
    expect(cleaned.match.path_glob).toBe("*.jpg");
    expect(cleaned.match.folder).toBeNull();
    const album = cleanRule({ ...newRule("add_to_album"), action: { type: "add_to_album", album_id: "id-1", album_name: "Neu" } });
    expect(album.action).toEqual({ type: "add_to_album", album_id: "id-1", album_name: null });
  });

  it("creates unique rule ids and moves rules", () => {
    expect(newRule().id).not.toBe(newRule().id);
    expect(moveItem(["a", "b", "c"], 0, 2)).toEqual(["b", "c", "a"]);
    expect(moveItem(["a", "b"], 0, 5)).toEqual(["a", "b"]);
  });

  it("computes progress from item counts", () => {
    const job = { counts: { imported: 2, duplicate: 1, failed: 1, queued: 4, skipped: 10 } } as unknown as ImportJob;
    expect(importProgress(job)).toBe(50);
    expect(importProgress({ counts: {} } as unknown as ImportJob)).toBe(0);
  });

  it("reads the error code of an api error", () => {
    expect(apiErrorCode({ detail: { code: "import_active" } })).toBe("import_active");
    expect(apiErrorCode(new Error("x"))).toBeNull();
  });
});

describe("Rückkehr vom Cloud-Anbieter", () => {
  it("liest Auftrag, Fehler und Abschluss-Token (nur aus dem Fragment)", () => {
    expect(readCloudReturn("?job=j1&cloud_error=cancelled", "")).toEqual({ job: "j1", error: "cancelled", notice: null, finish: null });
    expect(readCloudReturn("?job=j1&cloud_finish=nein", "#cloud_finish=abc")).toEqual({ job: "j1", error: null, notice: null, finish: "abc" });
    expect(readCloudReturn("?cloud_notice=admin_consent_done", "")).toMatchObject({ notice: "admin_consent_done" });
  });

  it("erkennt API-Quellen", () => {
    expect(isCloudSource("microsoft")).toBe(true);
    expect(isCloudSource("zip")).toBe(false);
    expect(isCloudSource("folder")).toBe(false);
  });
});

describe("Google-Auswahl", () => {
  it("erkennt die Auswahl-Art eines Anbieters", () => {
    expect(cloudSelectionMode(null)).toBe("tree");
    expect(cloudSelectionMode({ key: "google_drive", tiers: [], default_tier: "basic", info: { selection: "google_picker" } })).toBe("google_picker");
    expect(cloudSelectionMode({ key: "google_photos", tiers: [], default_tier: "basic", info: { selection: "photos_picker" } })).toBe("photos_picker");
    expect(cloudSelectionMode({ key: "microsoft", tiers: [], default_tier: "basic", info: { selection: "other" } })).toBe("tree");
  });

  it("nimmt nur gültige Datei-IDs aus der Picker-Antwort", () => {
    const docs = [
      { id: "abc_DEF-1", mimeType: "image/jpeg" },
      { id: "abc_DEF-1", mimeType: "image/jpeg" },
      { id: "folder1", mimeType: "application/vnd.google-apps.folder" },
      { id: "../x?y", mimeType: "text/plain" },
      { id: 5 },
      { id: "doc2", mimeType: "application/vnd.google-apps.document" },
    ];
    expect(pickedFileIds(docs, 200)).toEqual(["abc_DEF-1", "doc2"]);
    expect(pickedFileIds(docs, 1)).toEqual(["abc_DEF-1"]);
  });

  it("liest das Picker-Ticket nur aus dem Fragment und springt nur in den Wizard zurück", () => {
    const ticket = "Ab-_0123456789abcdefghijKLMN";
    expect(pickerTicket(`#ticket=${ticket}`)).toBe(ticket);
    expect(pickerTicket("#ticket=kurz")).toBeNull();
    expect(pickerTicket("#ticket=<script>alert(1)</script>xxxxxxxxxxxx")).toBeNull();
    expect(safeReturnUrl("https://hocx.example/files/import?job=1")).toBe("https://hocx.example/files/import?job=1");
    expect(safeReturnUrl("javascript:alert(1)")).toBeNull();
    expect(safeReturnUrl("https://hocx.example/admin")).toBeNull();
    expect(safeReturnUrl("https://user@evil.example/files/import")).toBeNull();
    expect(safeReturnUrl(5)).toBeNull();
    // http nur auf einer http-Seite (E2E-Stack), sonst nur https
    expect(safeReturnUrl("http://127.0.0.1:13000/files/import?job=1", "https:")).toBeNull();
    expect(safeReturnUrl("http://127.0.0.1:13000/files/import?job=1", "http:")).toBe("http://127.0.0.1:13000/files/import?job=1");
  });

  it("öffnet nur Auswahlseiten von Google Fotos", () => {
    const origin = "https://verein.hocx.test";
    expect(isPhotosPickerUri("https://photos.google.com/picker/abc", origin)).toBe(true);
    expect(isPhotosPickerUri("http://photos.google.com/picker/abc", origin)).toBe(false);
    expect(isPhotosPickerUri("https://photos.google.com.evil.example/x", origin)).toBe(false);
    expect(isPhotosPickerUri("javascript:alert(1)", origin)).toBe(false);
    expect(isPhotosPickerUri(`${origin}/api/cloud-import/fake-google/photos/s1`, origin)).toBe(true);
    expect(isPhotosPickerUri(`${origin}/files`, origin)).toBe(false);
  });

  it("hängt /autoclose genau einmal an", () => {
    expect(photosPickerUrl("https://photos.google.com/picker/abc")).toBe("https://photos.google.com/picker/abc/autoclose");
    expect(photosPickerUrl("https://photos.google.com/picker/abc/autoclose")).toBe("https://photos.google.com/picker/abc/autoclose");
  });
});

describe("Wizard-Führung", () => {
  const base: ImportJob = {
    id: "j", source: "microsoft", status: "draft", type_filter: "all", include_gps: true, folder_tags: false, albums_enabled: false, takeout: false,
    rules: [], total_items: 0, total_bytes: 0, archives: 0, error: null, is_owner: true, requested_by_name: "Anna",
    created_at: "2026-11-22T10:00:00Z", started_at: null, finished_at: null, last_progress_at: null, counts: {}, codes: {}, processed_bytes: 0, albums: [],
  };
  const connection = { provider: "microsoft", status: "active", account_label: "anna@verein.test", account_kind: null, tier: "basic", tiers: ["basic"] } as const;

  it("ordnet jeden Status einem Hauptschritt zu", () => {
    expect(wizardStep(null)).toBe("source");
    expect(wizardStep(base)).toBe("source");
    expect(wizardStep({ ...base, status: "listing" })).toBe("source");
    expect(wizardStep({ ...base, status: "ready" })).toBe("rules");
    for (const status of ["queued", "running", "needs_reauth", "cancel_requested"] as const) expect(wizardStep({ ...base, status })).toBe("import");
    for (const status of ["done", "failed", "cancelled"] as const) expect(wizardStep({ ...base, status })).toBe("report");
  });

  it("führt Cloud-Quellen durch Verbinden, Wählen und Auflisten", () => {
    expect(cloudSubStep(null)).toBe(0);
    expect(cloudSubStep({ ...base, source: "zip" })).toBe(0);
    expect(cloudSubStep(base)).toBe(1);
    expect(cloudSubStep({ ...base, connection: { ...connection, status: "needs_reauth" } })).toBe(1);
    // Zugriff bei der Anmeldung abgewählt: zurück zum Verbinden
    expect(cloudSubStep({ ...base, connection: { ...connection, tier: null } })).toBe(1);
    expect(connectionScopeMissing({ ...connection, tier: null })).toBe(true);
    expect(connectionScopeMissing({ ...connection, tier: null, tiers: [] })).toBe(false);
    expect(cloudSubStep({ ...base, connection })).toBe(2);
    expect(cloudSubStep({ ...base, status: "listing", connection })).toBe(3);
  });

  it("rechnet Umfang und geplante Dateien", () => {
    expect(jobLimitShare(0, 0)).toBe(0);
    expect(jobLimitShare(MAX_JOB_FILES / 2, 0)).toBe(50);
    expect(jobLimitShare(10, MAX_JOB_BYTES / 4)).toBe(25);
    expect(jobLimitShare(MAX_JOB_FILES * 2, 0)).toBe(100);
    expect(plannedCount({ ...base, counts: { imported: 5, duplicate: 2, failed: 1, queued: 3, skipped: 9, listed: 4 } })).toBe(11);
  });

  it("blendet nur leere, nie gestartete Abbrüche aus dem Verlauf aus", () => {
    expect(isEmptyCancelledDraft({ ...base, status: "cancelled" })).toBe(true);
    expect(isEmptyCancelledDraft({ ...base, status: "cancelled", total_items: 3 })).toBe(false);
    expect(isEmptyCancelledDraft({ ...base, status: "cancelled", started_at: "2026-11-22T10:05:00Z" })).toBe(false);
    expect(isEmptyCancelledDraft({ ...base, status: "done" })).toBe(false);
  });
});
