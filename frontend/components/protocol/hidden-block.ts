import type { ProtocolElement, StructuredListEntry } from "@/types/api";

/** Zähler der eingeklappten Kopfzeile eines ausgeblendeten Blocks (Design 1.19): Absätze, Pendenzen, Einträge. */
export function hiddenBlockCount(
  t: (key: string, values?: Record<string, number>) => string,
  block: ProtocolElement["blocks"][number],
  config: Record<string, unknown>,
  todoCount: number,
  listEntriesByDefinition: Record<string, StructuredListEntry[]>,
): string | null {
  const type = block.element_type_code;
  if (type === "text" || type === "static_text") {
    const paragraphs = String(block.text_content ?? "").split(/\n\s*\n/).filter((part) => part.trim()).length;
    return paragraphs ? t("editor.blocks.count.paragraphs", { count: paragraphs }) : null;
  }
  if (type === "todo") return todoCount ? t("editor.blocks.count.todos", { count: todoCount }) : null;
  if (type === "form" && (config.linked_list_id || config.people_block === true)) {
    const snapshot = config.list_snapshot as { entries?: unknown[] } | undefined;
    const entries = Array.isArray(snapshot?.entries)
      ? snapshot.entries.length
      : config.linked_list_id ? (listEntriesByDefinition[String(config.linked_list_id)] ?? []).length : 0;
    return t("editor.blocks.count.entries", { count: entries });
  }
  return null;
}
