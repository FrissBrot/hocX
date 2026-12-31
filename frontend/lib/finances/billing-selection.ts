/**
 * Zwischentotal der Auswahl im Ablauf «Verrechnen» (1.19, Schritt 1, «exkl. MWST»).
 *
 * Nur eine Anzeige vor der Vorschau: verbindlich sind die Beträge der Server-Vorschau (Schritt 2). Die Rechnung folgt
 * genau dem Server (`project_billing_math.time_lines`): je Gruppe (Tätigkeit, Satz) die gerundeten Minuten der
 * gewählten Einträge summieren, in Stunden-Hundertstel umrechnen (Minuten × 5 / 3, exakt) und einmal kaufmännisch auf
 * den Rappen runden (`invoice_math.line_amount_rappen`); Positionen von Hand mit ihrem Serverbetrag. Ganz gewählte
 * Gruppen nehmen den Betrag des Servers selbst.
 */

export type SelectionGroup = { rate_rappen: number; amount_rappen: number; entry_ids: string[] };
export type SelectionEntry = { id: string; rounded_minutes: number };
export type SelectionCharge = { id: string; amount_rappen: number };

/** Betrag einer Zeitzeile wie der Server: Stunden-Hundertstel × Satz, kaufmännisch gerundet. `null`, wenn die
 *  Minuten keine exakten Hundertstel ergeben (der Server lehnt das ab). */
export function timeLineRappen(minutes: number, rateRappen: number): number | null {
  if (!Number.isInteger(minutes) || !Number.isInteger(rateRappen) || minutes < 0 || rateRappen < 0 || minutes % 3 !== 0) return null;
  const hundredths = (minutes * 5) / 3;
  return Math.floor((hundredths * rateRappen + 50) / 100);
}

/** Summe der gewählten Leistungen in Rappen (ohne MWST) oder `null`, wenn sich eine Gruppe nicht rechnen lässt. */
export function selectionNetRappen(
  groups: SelectionGroup[],
  entries: SelectionEntry[],
  selectedEntries: ReadonlySet<string>,
  charges: SelectionCharge[],
  selectedCharges: ReadonlySet<string>,
): number | null {
  const minutesById = new Map(entries.map((entry) => [entry.id, entry.rounded_minutes]));
  let total = 0;
  for (const group of groups) {
    const chosen = group.entry_ids.filter((id) => selectedEntries.has(id));
    if (chosen.length === 0) continue;
    if (chosen.length === group.entry_ids.length) {
      total += group.amount_rappen;
      continue;
    }
    let minutes = 0;
    for (const id of chosen) {
      const value = minutesById.get(id);
      if (value === undefined) return null;
      minutes += value;
    }
    const amount = timeLineRappen(minutes, group.rate_rappen);
    if (amount === null) return null;
    total += amount;
  }
  for (const charge of charges) {
    if (selectedCharges.has(charge.id)) total += charge.amount_rappen;
  }
  return total;
}
