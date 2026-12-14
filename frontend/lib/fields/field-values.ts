// Feldwerte (hocX 1.17, L2): ein Ort im Frontend für «Wert -> Text», leer?, Sortierung, Summe und
// Zahleingabe der Feldtypen. Gegenstück zu backend/app/services/field_values (gleiche Regeln:
// Schweizer Format fest, 1’234.50 und TT.MM.JJJJ; Entscheid F1). Neutral benannt, damit später auch
// Personen-Attribute es nutzen. Verweis-Typen (Person, Termin) lösen die Aufrufer selbst auf.
import { formatDate } from "@/lib/utils/format";
import type { ListColumnConfig, ListChoiceOption, StructuredListValueType } from "@/types/api";

export type FieldValue = Record<string, unknown>;
/** Spalte bzw. Feld, so weit die Wertlogik es braucht. */
export type FieldLike = { value_type: StructuredListValueType; config?: ListColumnConfig | null; is_required?: boolean };

export const FIELD_TYPES: StructuredListValueType[] = ["text", "number", "date", "choice", "boolean", "participant", "participants", "event"];
/** Typen ohne Verweis (Menü-Gruppe «Inhalt») und Verweis-Typen («Verknüpfung»). */
export const CONTENT_TYPES: StructuredListValueType[] = ["text", "number", "date", "choice", "boolean"];
export const REFERENCE_TYPES: StructuredListValueType[] = ["participant", "participants", "event"];
/** Ja/Nein kann keine Pflicht sein (leer = Nein, Entscheid F10). */
export const isRequirable = (type: StructuredListValueType) => type !== "boolean";
export const isSummable = (type: StructuredListValueType) => type === "number";

export const MAX_DECIMALS = 4;
export const MAX_UNIT = 12;
export const MAX_OPTIONS = 50;
export const MAX_OPTION_LABEL = 100;
const THOUSANDS = "’"; // ’

export function optionsOf(field: FieldLike | null | undefined): ListChoiceOption[] {
  const options = field?.config?.options;
  return Array.isArray(options) ? options.filter((option) => option && typeof option.id === "string" && typeof option.label === "string") : [];
}

function decimalsOf(field: FieldLike): number | null {
  const decimals = field.config?.decimals;
  return typeof decimals === "number" && Number.isInteger(decimals) && decimals >= 0 && decimals <= MAX_DECIMALS ? decimals : null;
}

function unitOf(field: FieldLike): string {
  const unit = field.config?.unit;
  return typeof unit === "string" ? unit.trim().slice(0, MAX_UNIT) : "";
}

// ── Zahlen (Dezimaltext, exakt; nie über float rechnen) ──────────────────────────────────────

/** Gespeicherte Zahl als Dezimaltext («1234.5») oder null. */
export function numberText(value: FieldValue | null | undefined): string | null {
  const raw = value?.number_value;
  if (typeof raw === "number" && Number.isFinite(raw)) return decimalString(raw);
  if (typeof raw === "string" && /^-?\d+(\.\d+)?$/.test(raw.trim())) return raw.trim();
  return null;
}

function decimalString(value: number): string {
  // Ohne Exponentialschreibweise; JSON-Zahlen sind höchstens 15 Ziffern mit 4 Nachkommastellen
  const text = String(value);
  if (!/e/i.test(text)) return text;
  return value.toFixed(MAX_DECIMALS).replace(/\.?0+$/, "");
}

type Scaled = { units: bigint; scale: number };

function toScaled(text: string): Scaled {
  const negative = text.startsWith("-");
  const [integer, fraction = ""] = text.replace(/^-/, "").split(".");
  const units = BigInt(`${integer}${fraction}` || "0");
  return { units: negative ? -units : units, scale: fraction.length };
}

function rescale(value: Scaled, scale: number): bigint {
  return value.units * BigInt(10) ** BigInt(scale - value.scale);
}

function scaledText(units: bigint, scale: number): string {
  const negative = units < BigInt(0);
  const digits = (negative ? -units : units).toString().padStart(scale + 1, "0");
  const integer = scale ? digits.slice(0, -scale) : digits;
  const fraction = scale ? digits.slice(-scale) : "";
  return `${negative ? "-" : ""}${integer}${fraction ? `.${fraction}` : ""}`;
}

/** Kaufmännisch runden (halb weg von null), wie ROUND_HALF_UP im Backend. */
function roundText(text: string, decimals: number): string {
  const value = toScaled(text);
  if (value.scale <= decimals) return scaledText(rescale(value, decimals), decimals);
  const divisor = BigInt(10) ** BigInt(value.scale - decimals);
  const negative = value.units < BigInt(0);
  const absolute = negative ? -value.units : value.units;
  let rounded = absolute / divisor;
  if ((absolute % divisor) * BigInt(2) >= divisor) rounded += BigInt(1);
  return scaledText(negative ? -rounded : rounded, decimals);
}

/** Zahl fest schweizerisch: ’ als Tausendertrenner, Dezimalpunkt; `decimals` rundet, sonst wie gespeichert. */
export function formatNumber(text: string, options: { decimals?: number | null; unit?: string } = {}): string {
  let value = options.decimals != null ? roundText(text, options.decimals) : text.replace(/(\.\d*?)0+$/, "$1").replace(/\.$/, "");
  if (/^-[0.]+$/.test(value)) value = value.slice(1); // «-0.00» nach dem Runden
  const negative = value.startsWith("-");
  const [integer, fraction] = value.replace(/^-/, "").split(".");
  const grouped = integer.replace(/\B(?=(\d{3})+(?!\d))/g, THOUSANDS);
  const result = `${negative ? "-" : ""}${grouped}${fraction ? `.${fraction}` : ""}`;
  return options.unit ? `${result} ${options.unit}` : result;
}

/** Zahl im Format der Spalte (Nachkommastellen, Einheit). */
export function formatFieldNumber(field: FieldLike, text: string, { withUnit = true } = {}): string {
  return formatNumber(text, { decimals: decimalsOf(field), unit: withUnit ? unitOf(field) : "" });
}

const GROUPED = /^-?\d{1,3}(?:[’'   ]\d{3})+(?:[.,]\d+)?$/;
const PLAIN = /^-?\d+(?:[.,]\d+)?$/;

/** Zahleingabe lesen wie `parse_number` im Backend: 1234, 1234.5, 1234,5, 1'234.50, 1’234.50,
 * 1 234,50, -12. Nie führende Null (Telefon, PLZ), nie mehr als 15 Ziffern. Ergebnis: Dezimaltext
 * («1234.5»), "" für leer, null für ungültig. Prüft zusätzlich die Grenzen des Typs (< 10¹², ≤ 4
 * Nachkommastellen). */
export function parseNumberInput(input: string): string | null {
  let text = input.trim();
  if (!text) return "";
  if (text.length > 32) return null;
  if (GROUPED.test(text)) text = text.replace(/[’'   ]/g, "").replace(",", ".");
  else if (PLAIN.test(text)) text = text.replace(",", ".");
  else return null;
  const unsigned = text.replace(/^-/, "");
  const [integer, fraction = ""] = unsigned.split(".");
  if (integer.length > 1 && integer.startsWith("0")) return null;
  if ((integer + fraction).length > 15 || integer.length > 12 || fraction.length > MAX_DECIMALS) return null;
  return text;
}

/** Text für das Eingabefeld einer gespeicherten Zahl (ohne Einheit, ohne Runden). */
export function numberInputText(value: FieldValue | null | undefined): string {
  const text = numberText(value);
  return text == null ? "" : formatNumber(text);
}

/** Exakte Summe gefüllter Zahlwerte als Dezimaltext und Anzahl; null für andere Typen. */
export function totalOf(field: FieldLike, values: Iterable<FieldValue | null | undefined>): { total: string; count: number } | null {
  if (!isSummable(field.value_type)) return null;
  const parts: Scaled[] = [];
  for (const value of values) {
    const text = numberText(value);
    if (text != null) parts.push(toScaled(text));
  }
  const scale = parts.reduce((highest, part) => Math.max(highest, part.scale), 0);
  const units = parts.reduce((sum, part) => sum + rescale(part, scale), BigInt(0));
  return { total: scaledText(units, scale), count: parts.length };
}

// ── leer, Anzeige, Sortierung ───────────────────────────────────────────────────────────────

function isoDate(value: FieldValue | null | undefined): string | null {
  const raw = value?.date_value;
  return typeof raw === "string" && /^\d{4}-\d{2}-\d{2}$/.test(raw) ? raw : null;
}

export function optionOf(field: FieldLike, value: FieldValue | null | undefined): ListChoiceOption | null {
  const id = value?.option_id;
  return typeof id === "string" ? optionsOf(field).find((option) => option.id === id) ?? null : null;
}

/** Leer? Gleiche Regel wie `is_empty` im Backend; Ja/Nein: nicht angehakt = leer. */
export function isEmptyValue(field: FieldLike, value: FieldValue | null | undefined): boolean {
  const v = value ?? {};
  switch (field.value_type) {
    case "participant": return !v.participant_id;
    case "participants": return !Array.isArray(v.participant_ids) || !v.participant_ids.some(Boolean);
    case "event": return !v.event_id;
    case "number": return numberText(v) == null;
    case "date": return isoDate(v) == null;
    case "choice": return !v.option_id;
    case "boolean": return v.bool_value !== true;
    default: return !String(v.text_value ?? "").trim();
  }
}

/** Pflichtfelder ohne Wert (Keys), wie `missing_required` im Backend. */
export function missingRequired<T extends FieldLike & { id: string }>(fields: T[], values: Record<string, FieldValue | undefined>): T[] {
  return fields.filter((field) => field.is_required && isRequirable(field.value_type) && isEmptyValue(field, values[field.id]));
}

/** Anzeigetext der Typen ohne Verweis; Verweis-Typen geben "" (der Aufrufer kennt die Namen). */
export function displayText(field: FieldLike, value: FieldValue | null | undefined, words: { yes: string; no?: string }): string {
  const v = value ?? {};
  switch (field.value_type) {
    case "number": {
      const text = numberText(v);
      return text == null ? "" : formatFieldNumber(field, text);
    }
    case "date": {
      const iso = isoDate(v);
      return iso ? formatDate(iso) : "";
    }
    case "choice": return optionOf(field, v)?.label ?? "";
    case "boolean": return v.bool_value === true ? words.yes : words.no ?? "";
    case "text": return String(v.text_value ?? "").trim();
    default: return "";
  }
}

/** Typisierter Vergleich zweier Werte einer Spalte (aufsteigend), wie `sort_key` im Backend: Zahl
 * numerisch, Datum chronologisch, Auswahl in Optionsreihenfolge, Ja vor Nein. Leere Werte gibt
 * die Funktion als `null` zurück, damit der Aufrufer sie unabhängig von der Richtung ans Ende legt. */
export function compareTyped(field: FieldLike, left: FieldValue | null | undefined, right: FieldValue | null | undefined): number | null {
  switch (field.value_type) {
    case "number": {
      const a = numberText(left);
      const b = numberText(right);
      if (a == null || b == null) return null;
      const scale = Math.max(toScaled(a).scale, toScaled(b).scale);
      const diff = rescale(toScaled(a), scale) - rescale(toScaled(b), scale);
      return diff === BigInt(0) ? 0 : diff < BigInt(0) ? -1 : 1;
    }
    case "date": {
      const a = isoDate(left);
      const b = isoDate(right);
      return a == null || b == null ? null : a.localeCompare(b);
    }
    case "choice": {
      const ids = optionsOf(field).map((option) => option.id);
      const a = ids.indexOf(String(left?.option_id ?? ""));
      const b = ids.indexOf(String(right?.option_id ?? ""));
      return a < 0 || b < 0 ? null : a - b;
    }
    case "boolean":
      return (left?.bool_value === true ? 0 : 1) - (right?.bool_value === true ? 0 : 1);
    default:
      return null;
  }
}

/** Typ, für den die Sortierung typisiert läuft (sonst Text). */
export const hasTypedSort = (type: StructuredListValueType) => type === "number" || type === "date" || type === "choice" || type === "boolean";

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

/** Umwandlung statt Leeren beim Typwechsel (1.17, L4): Text <-> Zahl, Datum, Auswahl, Ja/Nein. */
export function canConvert(from: StructuredListValueType, to: StructuredListValueType): boolean {
  if (from === to) return false;
  if (from === "text") return to === "number" || to === "date" || to === "choice" || to === "boolean";
  return to === "text" && (from === "number" || from === "date" || from === "choice" || from === "boolean");
}
