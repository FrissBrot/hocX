/**
 * Links der Assistenten-Quellen (1.19, «Quellen markieren»): hocX-Seite mit Fundstelle bzw. PDF im
 * Browser-Viewer mit Seite und Suchbegriff.
 *
 * PDF-Fragment (geprüft Dezember 2026, Quellen im Kommentar von `pdfFragment`):
 * - Chrome/Edge (Chromium-PDF-Viewer, `open_pdf_params_parser.ts`): `page`, `search` (+ `phrase=true`) und
 *   Textfragment `:~:text=`; ein Textfragment hat Vorrang vor `search`. Edge mit eigenem Viewer: mindestens `page`.
 * - Firefox (pdf.js): `page`, `search` und `phrase=true`; unbekannte Schlüssel wie `:~:text` werden ignoriert.
 * - Safari (PDFKit): nur `page`; Suche und Textfragmente in PDFs werden nicht unterstützt.
 * Reihenfolge darum `#page=N&search=…&phrase=true&:~:text=…`: `page` zuerst (Safari), das `&` vor `:~:` hält
 * den Suchbegriff von pdf.js sauber, Chromium liest die Parameter vor `:~:` und das Textfragment danach.
 * Das Fragment geht nie an den Server (auch nicht im Referer), steht aber im Verlauf des eigenen Browsers.
 */
import { safeAppPath } from "@/lib/assistant/api";

export type AssistantSourceAnchor = {
  quote?: string | null;
  block?: string | null;
  element?: string | null;
  field?: string | null;
  entry?: string | null;
  page?: number | null;
};

// Nur der Datei-Pfad der Ablage (relativ, ohne Query): PDF-Fassung oder PDF-Original einer Version
const PDF_PATH = /^\/api\/documents\/[0-9a-f-]{36}\/versions\/[0-9a-f-]{36}\/files\/(?:pdf|original)$/;
const SEARCH_WORDS = 6;
const TEXT_EDGE_WORDS = 4;

function words(quote: string | null | undefined): string[] {
  return (quote ?? "").normalize("NFC").split(/\s+/).map((word) => word.trim()).filter(Boolean);
}

/** Wert im Fragment: wie `encodeURIComponent`, zusätzlich `-` (Trenner im Textfragment) und `'()*!~`. */
export function encodeFragmentValue(value: string): string {
  return encodeURIComponent(value).replace(/[-'()*!~]/g, (char) => `%${char.charCodeAt(0).toString(16).toUpperCase()}`);
}

/** Textfragment (`text=…`): kurze Ausschnitte ganz, lange als Anfang,Ende (robuster über Zeilenumbrüche). */
export function textDirective(quote: string | null | undefined): string | null {
  const list = words(quote);
  if (list.length === 0) return null;
  if (list.length <= TEXT_EDGE_WORDS * 2) return `text=${encodeFragmentValue(list.join(" "))}`;
  const start = list.slice(0, TEXT_EDGE_WORDS).join(" ");
  const end = list.slice(-TEXT_EDGE_WORDS).join(" ");
  return `text=${encodeFragmentValue(start)},${encodeFragmentValue(end)}`;
}

/** Fragment für den PDF-Viewer des Browsers (siehe Modulkommentar), leer ohne Seite und Ausschnitt. */
export function pdfFragment(anchor: AssistantSourceAnchor | null | undefined): string {
  const parts: string[] = [];
  const page = anchor?.page;
  if (typeof page === "number" && Number.isInteger(page) && page > 0 && page < 100_000) parts.push(`page=${page}`);
  const list = words(anchor?.quote);
  if (list.length > 0) {
    parts.push(`search=${encodeFragmentValue(list.slice(0, SEARCH_WORDS).join(" "))}`, "phrase=true");
  }
  const directive = textDirective(anchor?.quote);
  if (parts.length === 0 && !directive) return "";
  return `#${parts.join("&")}${directive ? `${parts.length > 0 ? "&" : ""}:~:${directive}` : ""}`;
}

/** Adresse der PDF-Fassung mit Fragment; null, wenn der Pfad keiner der Ablage ist. */
export function pdfSourceHref(pdfPath: string | null | undefined, anchor: AssistantSourceAnchor | null | undefined, apiBase: string): string | null {
  if (!pdfPath || !PDF_PATH.test(pdfPath)) return null;
  return `${apiBase}${pdfPath}${pdfFragment(anchor)}`;
}

/** Kennung einer Datei aus dem Quellen-Pfad (`/files?open=<id>`, `/photos?open=<id>`). */
export function openRequestId(path: string | null | undefined): string | null {
  const safe = safeAppPath(path);
  if (!safe) return null;
  const match = /^\/(?:files|photos)\?open=([0-9a-f-]{36})$/.exec(safe);
  return match ? match[1] : null;
}
