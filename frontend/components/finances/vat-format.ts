/** MWST-Satz (1.19) in Basispunkten als Prozent-Text ohne überflüssige Nullen: 810 -> «8.1», 800 -> «8». */
export function ratePercent(rateBp: number): string {
  return (rateBp / 100).toFixed(2).replace(/0+$/, "").replace(/\.$/, "");
}

/**
 * Rundung des Zahlbetrags auf 5 Rappen (1.19, alle Rechnungen) - nur zur Anzeige im Editor, gleiche Regel wie der
 * Server (`invoice_math.payable_rounding_rappen`): Rest 1/2 ab-, 3/4 aufrunden. Massgebend bleibt der Server.
 */
export function payableRounding(grossRappen: number): number {
  if (!Number.isInteger(grossRappen) || grossRappen < 0) return 0;
  const rest = grossRappen % 5;
  if (rest === 0) return 0;
  return rest <= 2 ? -rest : 5 - rest;
}

type DatedRate = { code: string; rate_bp: number; valid_from: string };

/**
 * Satz eines Codes an einem Datum (ISO JJJJ-MM-TT): die Zeile mit dem jüngsten «gültig ab» <= Datum, wie der Server
 * (`invoice_vat_service.rate_for`). null = an diesem Datum noch kein Satz.
 */
export function rateAt(rates: DatedRate[], code: string, isoDate: string): number | null {
  let best: DatedRate | null = null;
  for (const rate of rates) {
    if (rate.code !== code || rate.valid_from > isoDate) continue;
    if (!best || rate.valid_from > best.valid_from) best = rate;
  }
  return best ? best.rate_bp : null;
}
