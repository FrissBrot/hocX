/** Nummer wie «PR-14» (lückenlos je Organisation). Ohne Komponenten-Abhängigkeiten, damit Bereiche wie
 *  Geschäftspartner sie nutzen können, ohne die Projekt-Bausteine (und deren CSS-Bündel) zu importieren. */
export function projectNumber(number: number): string {
  return `PR-${number}`;
}
