// CSV-Import der Kunden (1.19 P5, Brief Nr. 71): einfacher, getesteter Parser im Browser (Semikolon,
// Komma oder Tab, Anführungszeichen mit "" als Escape, BOM). Die Werte prüft das Backend je Partner.

export const IMPORT_FIELDS = ["name", "street", "building_number", "postal_code", "town", "country", "email"] as const;
export type ImportField = (typeof IMPORT_FIELDS)[number];
export const IMPORT_MAX_ROWS = 500;

/** Erkennungswörter je Zielfeld (Kleinschreibung, ohne Akzente) für die Vorbelegung der Zuordnung. */
const HEADER_HINTS: Record<ImportField, string[]> = {
  name: ["name", "firma", "kunde", "company", "organisation", "nom", "nome", "ragione sociale"],
  street: ["strasse", "straße", "street", "adresse", "address", "rue", "via"],
  building_number: ["nr", "nr.", "hausnummer", "number", "no", "numero", "n°"],
  postal_code: ["plz", "postleitzahl", "zip", "postal code", "postcode", "npa", "cap"],
  town: ["ort", "stadt", "city", "town", "localite", "localita", "ville", "citta"],
  country: ["land", "country", "pays", "paese"],
  email: ["e-mail", "email", "mail"],
};

function fold(value: string): string {
  return value.normalize("NFKD").replace(/[̀-ͯ]/g, "").trim().toLowerCase();
}

function detectDelimiter(firstLine: string): string {
  const counts = [";", ",", "\t"].map((d) => [d, firstLine.split(d).length] as const);
  return counts.sort((a, b) => b[1] - a[1])[0][0];
}

export function parseCsv(input: string): string[][] {
  const text = input.replace(/^﻿/, "");
  const delimiter = detectDelimiter(text.split(/\r?\n/, 1)[0] ?? "");
  const rows: string[][] = [];
  let row: string[] = [];
  let cell = "";
  let quoted = false;
  for (let i = 0; i < text.length; i += 1) {
    const char = text[i];
    if (quoted) {
      if (char === '"' && text[i + 1] === '"') { cell += '"'; i += 1; }
      else if (char === '"') quoted = false;
      else cell += char;
    } else if (char === '"' && cell === "") {
      quoted = true;
    } else if (char === delimiter) {
      row.push(cell); cell = "";
    } else if (char === "\n" || char === "\r") {
      if (char === "\r" && text[i + 1] === "\n") i += 1;
      row.push(cell); cell = "";
      if (row.some((value) => value.trim() !== "")) rows.push(row);
      row = [];
    } else {
      cell += char;
    }
  }
  row.push(cell);
  if (row.some((value) => value.trim() !== "")) rows.push(row);
  return rows.map((r) => r.map((value) => value.trim()));
}

/** Vorbelegung der Zuordnung: Spaltenindex je Zielfeld oder -1. */
export function guessMapping(headers: string[]): Record<ImportField, number> {
  const folded = headers.map(fold);
  const mapping = {} as Record<ImportField, number>;
  for (const field of IMPORT_FIELDS) {
    mapping[field] = folded.findIndex((header) => HEADER_HINTS[field].includes(header));
  }
  return mapping;
}

/** Werte einer Datenzeile nach der Zuordnung (leer, wenn das Feld nicht zugeordnet ist). */
export function rowValues(cells: string[], mapping: Record<ImportField, number>): Record<ImportField, string> {
  const out = {} as Record<ImportField, string>;
  for (const field of IMPORT_FIELDS) {
    const index = mapping[field];
    out[field] = index >= 0 ? (cells[index] ?? "").trim() : "";
  }
  return out;
}
