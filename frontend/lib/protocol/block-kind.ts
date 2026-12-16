// Art eines Protokoll-Blocks für den Editor (Blöcke im Protokoll-Editor, 1.16) - wie
// backend/app/services/protocol_block_service.py::block_kind. «Termin verknüpfen» (event_link) und
// «Liste anzeigen» (list) sind Formular-Blöcke (Typ form), ebenso «Personen anzeigen» (people, 1.17).

type BlockLike = {
  element_type_code?: string | null;
  origin?: string;
  configuration_snapshot_json?: unknown;
};

/** Im Editor anlegbare Arten (Backend: EDITOR_BLOCK_TYPES). */
export const EDITOR_BLOCK_TYPES = ["text", "todo", "image", "event_link", "event_list", "list", "people"] as const;
export type EditorBlockType = (typeof EDITOR_BLOCK_TYPES)[number];

function config(block: BlockLike): Record<string, unknown> {
  const value = block.configuration_snapshot_json;
  return value && typeof value === "object" && !Array.isArray(value) ? (value as Record<string, unknown>) : {};
}

export type EventLinkField = { field: string; label: string; enabled: boolean };

export function blockKind(block: BlockLike): string {
  const code = block.element_type_code ?? "";
  if (code !== "form") return code;
  const cfg = config(block);
  if (cfg.event_link === true && cfg.repeat_source_type === "event" && block.origin === "protocol") return "event_link";
  const rows = Array.isArray(cfg.rows) ? cfg.rows : [];
  if (cfg.people_block === true && rows.length === 0 && (cfg.linked_list_id == null || cfg.linked_list_id === "")) return "people";
  if (cfg.linked_list_id != null && cfg.linked_list_id !== "" && rows.length === 0 && !cfg.repeat_source_type) return "list";
  return code;
}

export function isEditorBlockType(kind: string): kind is EditorBlockType {
  return (EDITOR_BLOCK_TYPES as readonly string[]).includes(kind);
}
