// Bussen ein-/ausschaltbar (1.15): welche Protokoll-Blöcke nur aus Bussen bestehen.
//
// Ist das Bussen-System aus (useFinesEnabled() aus lib/fines.tsx), zeigen Editor, Mobile und
// Vorlagen diese Blöcke nicht an - die Daten bleiben erhalten und erscheinen nach dem
// Wiedereinschalten wieder. Anwesenheitsblöcke bleiben sichtbar, nur ihre Bussen-Teile fallen weg.

/** Diagrammarten des Statistik-Blocks, die Bussen zeigen (chart-block.tsx). */
export const FINE_CHART_TYPES: ReadonlySet<string> = new Set(["fines_by_participant", "fines_by_type"]);

type BlockLike = { element_type_code?: string | null; configuration_snapshot_json?: unknown };

/** Block zeigt nur Bussen: Bussenliste oder ein Bussen-Diagramm. */
export function isFineBlock(block: BlockLike): boolean {
  if (block.element_type_code === "fine_list") return true;
  if (block.element_type_code !== "chart") return false;
  const config = block.configuration_snapshot_json;
  const chartType = config && typeof config === "object" ? (config as { chart_type?: unknown }).chart_type : null;
  return typeof chartType === "string" && FINE_CHART_TYPES.has(chartType);
}

/** Punkt besteht nur aus Bussen-Blöcken (bei «aus» fällt er ganz weg statt leer zu erscheinen). */
export function hasOnlyFineBlocks(blocks: readonly BlockLike[]): boolean {
  return blocks.length > 0 && blocks.every(isFineBlock);
}

// element-types/registry.json: 14 fine_list, 15 chart
const FINE_LIST_TYPE_ID = 14;
const CHART_TYPE_ID = 15;

type DefinitionBlockLike = { element_type_id: number; configuration_json?: unknown };

/** Wie isFineBlock, für Blöcke eines Bausteins (element_type_id statt Code, configuration_json). */
export function isFineDefinitionBlock(block: DefinitionBlockLike): boolean {
  if (block.element_type_id === FINE_LIST_TYPE_ID) return true;
  if (block.element_type_id !== CHART_TYPE_ID) return false;
  const config = block.configuration_json;
  const chartType = config && typeof config === "object" ? (config as { chart_type?: unknown }).chart_type : null;
  return typeof chartType === "string" && FINE_CHART_TYPES.has(chartType);
}

/** Baustein besteht nur aus Bussen-Blöcken (bei «aus» in der Bausteinliste ausgeblendet). */
export function isFineOnlyDefinition(blocks: readonly DefinitionBlockLike[]): boolean {
  return blocks.length > 0 && blocks.every(isFineDefinitionBlock);
}
