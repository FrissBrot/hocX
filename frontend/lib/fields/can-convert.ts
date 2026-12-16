// Eigene Datei: nur der Spalten-Dialog der Listen braucht sie (Bundle-Budget /templates).
import type { StructuredListValueType } from "@/types/api";

/** Umwandlung statt Leeren beim Typwechsel (1.17, L4): Text <-> Zahl, Datum, Auswahl, Ja/Nein. */
const CONVERTIBLE = new Set<StructuredListValueType>(["number", "date", "choice", "boolean"]);
export function canConvert(from: StructuredListValueType, to: StructuredListValueType): boolean {
  return from === "text" ? CONVERTIBLE.has(to) : to === "text" && CONVERTIBLE.has(from);
}
