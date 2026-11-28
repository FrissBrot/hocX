import type { ImportSource } from "@/lib/files/file-import";

// Kennzeichen je Quelle (Kürzel statt Markenlogo): rein dekorativ, der Name steht immer daneben.
const MONOGRAM: Record<ImportSource, string> = {
  microsoft: "MS", // i18n-ok: Kürzel, aria-hidden
  dropbox: "Db", // i18n-ok: Kürzel, aria-hidden
  webdav: "DAV", // i18n-ok: Kürzel, aria-hidden
  google_drive: "GD", // i18n-ok: Kürzel, aria-hidden
  google_photos: "GF", // i18n-ok: Kürzel, aria-hidden
  zip: "ZIP", // i18n-ok: Kürzel, aria-hidden
  folder: "",
};

type Size = "sm" | "md" | "lg";

/** Kachel mit dem Kürzel einer Quelle (Ordner-Upload: Ordner-Symbol). */
export function ImportSourceMark({ source, size = "md" }: { source: ImportSource; size?: Size }) {
  return (
    <span className={`file-import-mark file-import-mark-${size} file-import-mark-${source}`} aria-hidden="true">
      {source === "folder" ? <ImportIcon name="upFolder" /> : MONOGRAM[source]}
    </span>
  );
}

/** hocX-Kennzeichen für die Verbindungsgrafik. */
export function ImportHocxMark() {
  return (
    <span className="file-import-mark file-import-mark-lg file-import-mark-hocx" aria-hidden="true">
      {"hX" /* i18n-ok: Kürzel, aria-hidden */}
    </span>
  );
}

const ICONS = {
  folder: "M3.5 7a1.5 1.5 0 011.5-1.5h4.5l2 2.5H19a1.5 1.5 0 011.5 1.5v8A1.5 1.5 0 0119 19H5a1.5 1.5 0 01-1.5-1.5z",
  file: "M6 3.5h8l4 4V20.5H6zM14 3.5v4h4",
  cloud: "M7 18.5a4.5 4.5 0 01-.6-9 6 6 0 0111.5 1.6A3.8 3.8 0 0117.5 18.5z",
  zip: "M6 3.5h12V20.5H6zM11 3.5v2h2v2h-2v2h2v2h-2",
  upFolder:
    "M3.5 7a1.5 1.5 0 011.5-1.5h4.5l2 2.5H19a1.5 1.5 0 011.5 1.5v8A1.5 1.5 0 0119 19H5a1.5 1.5 0 01-1.5-1.5zM12 16.5v-6M9.5 13l2.5-2.5 2.5 2.5",
  shield: "M12 3l7.5 3v5.5c0 4.6-3.1 8.1-7.5 9.5-4.4-1.4-7.5-4.9-7.5-9.5V6z",
  shieldCheck: "M12 3l7.5 3v5.5c0 4.6-3.1 8.1-7.5 9.5-4.4-1.4-7.5-4.9-7.5-9.5V6zM9 12l2 2 4-4",
  eye: "M2.5 12S6 5.5 12 5.5 21.5 12 21.5 12 18 18.5 12 18.5 2.5 12 2.5 12zM14.5 12a2.5 2.5 0 11-5 0 2.5 2.5 0 015 0z",
  check: "M5 12.5l4.5 4.5L19 7.5",
  trash: "M4 7h16M9 7V4h6v3M6 7l1 13h10l1-13",
  external: "M14 4h6v6M20 4l-9 9M18 14v5H5V6h5",
  chevron: "M9 5l7 7-7 7",
  back: "M15 5l-7 7 7 7",
  clock: "M20.5 12a8.5 8.5 0 11-17 0 8.5 8.5 0 0117 0zM12 7.5V12l3 2",
  key: "M14.5 9.5a4 4 0 11-8 0 4 4 0 018 0zM13.3 12.3L20 19M17 16l2-2",
  lock: "M7 11V8a5 5 0 019.6-2M5 11h14v10H5z",
} as const;

export type ImportIconName = keyof typeof ICONS;

/** Strich-Symbol (24er-Raster, currentColor), immer dekorativ. */
export function ImportIcon({ name, className }: { name: ImportIconName; className?: string }) {
  return (
    <svg className={className ? `file-import-icon ${className}` : "file-import-icon"} viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="2" strokeLinecap="round" strokeLinejoin="round" aria-hidden="true" focusable="false">
      <path d={ICONS[name]} />
    </svg>
  );
}
