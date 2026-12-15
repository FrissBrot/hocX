// Hinweis «umwandeln?» im Spaltendialog (1.17, L4). Eigene Datei, damit die Muster nicht im Bundle der
// Seiten landen, die nur Feldwerte anzeigen (Bundle-Budget /templates).
import { parseNumberInput } from "@/lib/fields/field-values";

// Spaltenköpfe, unter denen Ziffern Kennungen sind (wie field_values.parse.is_identifier_header)
const IDENTIFIER_TITLE = /(?:^|[^a-zà-ü])(?:plz|postleitzahl|zip|postcode|npa|cap|tel|telefon|phone|natel|handy|mobile|nr|nummer|no|num[ée]ro|id|iban|ahv|avs|kennung)(?:$|[^a-zà-ü])/i;
const DATE_TEXT = /^(?:\d{1,2}\.\d{1,2}\.(?:\d{2}|\d{4})|\d{4}-\d{2}-\d{2})$/;

/** Sieht eine Textspalte nach Zahlen bzw. Daten aus? Nur ein Hinweis «umwandeln?» im
 * Spaltendialog, nie automatisch (Entscheid F9). Alle gefüllten Werte müssen passen; führende
 * Nullen (Postleitzahl, Telefon, Mitgliedernummer) und Spalten wie «PLZ» oder «Nr.» nie als Zahl. */
export function looksLike(texts: string[], title?: string): "number" | "date" | null {
  const filled = texts.map((text) => text.trim()).filter(Boolean);
  if (!filled.length) return null;
  if (filled.every((text) => DATE_TEXT.test(text))) return "date";
  if (!IDENTIFIER_TITLE.test(title ?? "") && filled.every((text) => parseNumberInput(text))) return "number";
  return null;
}
