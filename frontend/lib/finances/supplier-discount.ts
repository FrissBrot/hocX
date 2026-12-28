/** Höchster Skonto-Satz in Basispunkten (20 %), wie das Backend (SupplierInvoiceWrite.discount_bp). */
export const MAX_DISCOUNT_BP = 2000;

/**
 * Skonto-Satz aus dem Eingabefeld («2», «2,5», «2.25» Prozent) in Basispunkten.
 * leer oder 0 = kein Skonto (null); ungültig, negativ oder über 20 % = undefined (nicht still verwerfen).
 */
export function parseDiscountBp(text: string): number | null | undefined {
  const value = text.trim().replace(",", ".");
  if (!value) return null;
  if (!/^\d+(\.\d{1,2})?$/.test(value)) return undefined;
  const bp = Math.round(Number(value) * 100);
  if (bp === 0) return null;
  return bp <= MAX_DISCOUNT_BP ? bp : undefined;
}
