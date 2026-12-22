/** Betrag aus der Eingabe (1'234.50, 12,5): höchstens 2 Nachkommastellen; null = ungültig oder 0. */
export function parseAmountInput(value: string): number | null {
  const normalized = value.replace(/['’\s]/g, "").replace(",", ".");
  if (!/^\d+(\.\d{1,2})?$/.test(normalized)) return null;
  const amount = Number(normalized);
  return amount > 0 ? amount : null;
}

/** Obergrenze der Betragsfelder (wie das Backend-Schema). */
export const MAX_AMOUNT = 1_000_000;

/**
 * Tarif-/Regelbetrag: leer = 0, sonst höchstens 2 Nachkommastellen und 0 bis MAX_AMOUNT.
 * null = ungültig (statt still 0).
 */
export function parseRateAmount(value: string): number | null {
  if (value.trim() === "") return 0;
  const normalized = value.replace(/['’\s]/g, "").replace(",", ".");
  if (!/^\d+(\.\d{1,2})?$/.test(normalized)) return null;
  const amount = Number(normalized);
  return amount <= MAX_AMOUNT ? amount : null;
}

/** Betrag in Rappen (ganzzahlig) aus der Eingabe; null = ungültig oder 0. */
export function parseAmountToRappen(value: string): number | null {
  const francs = parseAmountInput(value);
  return francs === null ? null : Math.round(francs * 100);
}
