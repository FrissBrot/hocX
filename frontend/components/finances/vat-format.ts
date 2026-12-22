/** MWST-Satz (1.19) in Basispunkten als Prozent-Text ohne überflüssige Nullen: 810 -> «8.1», 800 -> «8». */
export function ratePercent(rateBp: number): string {
  return (rateBp / 100).toFixed(2).replace(/0+$/, "").replace(/\.$/, "");
}
