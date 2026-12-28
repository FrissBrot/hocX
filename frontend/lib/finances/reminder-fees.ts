import { parseAmountInput } from "@/lib/utils/amount";

/** Höchstgebühr je Mahnstufe (CHF 1000) und höchste Schwelle für kleine Überzahlungen (CHF 100), wie das Backend. */
export const MAX_FEE_RAPPEN = 100_000;
export const MAX_THRESHOLD_RAPPEN = 10_000;

function parseLimited(text: string, max: number, step: number): number | null {
  const value = text.trim();
  if (!value) return 0;
  if (/^0+([.,]0{1,2})?$/.test(value)) return 0;
  const amount = parseAmountInput(value);
  if (amount === null) return null;
  const rappen = Math.round(amount * 100 / step) * step;
  return rappen <= max ? rappen : null;
}

/** Mahngebühr in Rappen, auf 5 Rappen gerundet (Zahlbetrag/QR); leer oder 0 = keine; ungültig oder zu hoch = null. */
export function parseFeeRappen(text: string): number | null {
  return parseLimited(text, MAX_FEE_RAPPEN, 5);
}

/** Schwelle für kleine Überzahlungen in Rappen; leer oder 0 = aus; ungültig oder zu hoch = null. */
export function parseThresholdRappen(text: string): number | null {
  return parseLimited(text, MAX_THRESHOLD_RAPPEN, 1);
}
