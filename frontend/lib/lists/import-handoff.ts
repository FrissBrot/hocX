// Übergabe einer Import-Quelle an die Listen-Seite (1.20, T1/I7): Datei-Detail unter «Dateien» und Assistent-Dock
// öffnen «Neue Liste aus Datei» auf /lists (dort sind die Listen-Stile geladen). Nur im Speicher des Tabs, nie in
// URL, Speicher oder Verlauf; ein Neuladen verwirft sie (dann öffnet sich nichts).

import type { ListImportSource } from "@/lib/lists/list-import";
import type { StructuredListValueType } from "@/types/api";

export type ListImportHandoff = {
  source: ListImportSource;
  initialName?: string;
  initialTypes?: Record<string, StructuredListValueType> | null;
  origin?: "dialog" | "assistant";
  /** Liste angelegt bzw. ergänzt (z. B. Ergebnis-Karte im Dock mit «Rückgängig»). */
  onCreated?: (result: { listId: string; batchId: string | null; created: number; appended: boolean }) => void;
};

export const LIST_IMPORT_HANDOFF_PATH = "/lists?import=handoff";

let pending: ListImportHandoff | null = null;

export function setListImportHandoff(handoff: ListImportHandoff): void {
  pending = handoff;
}

export function takeListImportHandoff(): ListImportHandoff | null {
  const handoff = pending;
  pending = null;
  return handoff;
}
