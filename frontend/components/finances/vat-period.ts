/** Zeitraum der MWST-Auswertung (1.19): Quartal, Halbjahr, Jahr oder frei (ISO-Daten JJJJ-MM-TT). */
export type VatPeriodKind = "quarter" | "semester" | "year" | "free";

const ISO = /^\d{4}-\d{2}-\d{2}$/;

function lastDay(year: number, month: number): string {
  // month 1..12; Tag 0 des Folgemonats = letzter Tag (UTC, ohne Zeitzonen-Verschiebung)
  const day = new Date(Date.UTC(year, month, 0)).getUTCDate();
  return `${year}-${String(month).padStart(2, "0")}-${String(day).padStart(2, "0")}`;
}

/** Von/bis zum gewählten Zeitraum; null bei ungültiger freier Eingabe (leer, Ende vor Beginn). */
export function vatPeriodRange(input: {
  kind: VatPeriodKind;
  year: number;
  quarter: number;
  semester: number;
  from: string;
  to: string;
}): { from: string; to: string } | null {
  if (input.kind === "quarter") {
    const first = (input.quarter - 1) * 3 + 1;
    return { from: `${input.year}-${String(first).padStart(2, "0")}-01`, to: lastDay(input.year, first + 2) };
  }
  if (input.kind === "semester") {
    return input.semester === 1
      ? { from: `${input.year}-01-01`, to: `${input.year}-06-30` }
      : { from: `${input.year}-07-01`, to: `${input.year}-12-31` };
  }
  if (input.kind === "year") return { from: `${input.year}-01-01`, to: `${input.year}-12-31` };
  if (!ISO.test(input.from) || !ISO.test(input.to) || input.to < input.from) return null;
  return { from: input.from, to: input.to };
}
