/**
 * Serverstand der Punkte und Blöcke in den lokalen Stand des Editors übernehmen (Collaboration 1.7,
 * Nachladen nach einer Lücke in den Revisionen bzw. nach structure_changed).
 *
 * Regeln (Entscheid 3 im Collaboration-Audit):
 * - Punkte und Blöcke, die es auf dem Server nicht mehr gibt, verschwinden; neue kommen dazu.
 * - Reihenfolge, Titel und Sichtbarkeit kommen vom Server.
 * - Ein Block mit eigenen, noch nicht gespeicherten Änderungen behält seinen lokalen Text bzw. seine
 *   lokale Konfiguration; alle anderen übernehmen den Serverstand. Eine fremde Änderung am selben
 *   Block meldet danach der normale Konfliktweg (409) beim Speichern.
 */
import type { ProtocolElement } from "@/types/api";

type Block = ProtocolElement["blocks"][number];

export type MergeGuards = {
  /** true: der lokale Text des Blocks ist noch nicht gespeichert */
  keepText: (blockId: string, localText: string) => boolean;
  /** true: für den Block läuft oder wartet eine eigene Konfigurations-Speicherung */
  keepConfig: (blockId: string) => boolean;
};

export type MergeResult = {
  elements: ProtocolElement[];
  /** Blöcke, deren Text vom Server übernommen wurde (für Entwurfsspeicher und Baseline) */
  textUpdates: Map<string, string>;
  /** Übernommene config_version je Block */
  configVersions: Map<string, number | undefined>;
};

const TEXT_TYPES = new Set(["text", "static_text"]);

export function mergeServerElements(current: ProtocolElement[], fresh: ProtocolElement[], guards: MergeGuards): MergeResult {
  const textUpdates = new Map<string, string>();
  const configVersions = new Map<string, number | undefined>();
  const currentById = new Map(current.map((element) => [element.id, element]));

  const noteText = (block: Block) => {
    if (TEXT_TYPES.has(block.element_type_code ?? "")) textUpdates.set(block.id, block.text_content ?? "");
  };

  const elements = fresh.map((freshElement) => {
    const existing = currentById.get(freshElement.id);
    if (!existing) {
      freshElement.blocks.forEach(noteText);
      return freshElement;
    }
    const localBlocks = new Map(existing.blocks.map((block) => [block.id, block]));
    const blocks = freshElement.blocks.map((freshBlock) => {
      const local = localBlocks.get(freshBlock.id);
      if (!local) {
        noteText(freshBlock);
        return freshBlock;
      }
      const keepText = guards.keepText(freshBlock.id, local.text_content ?? "");
      const keepConfig = guards.keepConfig(freshBlock.id);
      if (!keepText) noteText(freshBlock);
      if (!keepConfig) configVersions.set(freshBlock.id, freshBlock.config_version);
      return {
        ...freshBlock,
        ...(keepText
          ? { text_content: local.text_content, tracked_dirty: local.tracked_dirty, tracked_baseline_content: local.tracked_baseline_content }
          : {}),
        ...(keepConfig ? { configuration_snapshot_json: local.configuration_snapshot_json, config_version: local.config_version } : {}),
      };
    });
    return { ...freshElement, blocks };
  });

  return { elements: elements.sort((left, right) => left.sort_index - right.sort_index), textUpdates, configVersions };
}
