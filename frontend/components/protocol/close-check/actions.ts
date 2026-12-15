// Übernehmen eines Hinweises über die vorhandenen Wege (kein zweiter Dialog, Entscheid 22):
// Pendenz = quick-todos, Termin = Block «Termin verknüpfen» (new_event bzw. event_id) im selben Punkt,
// Vertraulich = PUT classification. Die Abschluss-Check-Route selbst schreibt nur Entscheide.

import { browserApiFetch } from "@/lib/api/client";

export type TodoDraft = { task: string; assigneeId: string | null; dueDate: string | null };
export type EventDraft = { title: string; date: string; time: string };

type CreatedBlock = { id: string; created_event?: { id: string; title?: string | null } | null };

export async function createTodo(protocolId: string, draft: TodoDraft): Promise<{ todoId: string; blockId: string }> {
  const created = await browserApiFetch<{ todo_id: string; block_id: string }>(`/api/protocols/${protocolId}/quick-todos`, {
    method: "POST",
    body: JSON.stringify({ task: draft.task.trim() }),
  });
  // Person und Frist liefert der Schnellweg nicht: gleich danach an der neuen Pendenz setzen
  const patch: Record<string, unknown> = {};
  if (draft.assigneeId) patch.assigned_participant_ids = [draft.assigneeId];
  if (draft.dueDate) patch.due_date = draft.dueDate;
  if (Object.keys(patch).length > 0) {
    await browserApiFetch(`/api/protocol-todos/${created.todo_id}`, { method: "PATCH", body: JSON.stringify(patch) });
  }
  return { todoId: created.todo_id, blockId: created.block_id };
}

/** Termin anlegen und im selben Punkt verknüpfen; ohne Punkt (Sitzungsnotizen) nur im Kalender anlegen. */
export async function createEvent(elementId: string | null, draft: EventDraft): Promise<{ blockId: string | null; eventId: string | null }> {
  const body = { title: draft.title.trim(), event_date: draft.date, ...(draft.time ? { start_time: draft.time } : {}) };
  if (!elementId) {
    const event = await browserApiFetch<{ id: string }>("/api/events", { method: "POST", body: JSON.stringify(body) });
    return { blockId: null, eventId: event.id };
  }
  const block = await browserApiFetch<CreatedBlock>(`/api/protocol-elements/${elementId}/blocks`, {
    method: "POST",
    body: JSON.stringify({ element_type: "event_link", new_event: body }),
  });
  return { blockId: block.id, eventId: block.created_event?.id ?? null };
}

export async function linkEvent(elementId: string, eventId: string): Promise<void> {
  await browserApiFetch(`/api/protocol-elements/${elementId}/blocks`, {
    method: "POST",
    body: JSON.stringify({ element_type: "event_link", event_id: eventId }),
  });
}

/** Angelegten Termin samt Block wieder entfernen (der Server lehnt ab, wenn er inzwischen verändert wurde). */
export async function removeCreatedEvent(blockId: string): Promise<void> {
  await browserApiFetch(`/api/protocol-element-blocks/${blockId}?with_created_event=true`, { method: "DELETE" });
}

export async function raiseClassification(protocolId: string, level: number): Promise<number> {
  const info = await browserApiFetch<{ level: number }>(`/api/protocols/${protocolId}/classification`, {
    method: "PUT",
    body: JSON.stringify({ classification: level }),
  });
  window.dispatchEvent(new CustomEvent("hocx:protocol-classification", { detail: { protocolId, level: info.level } }));
  return info.level;
}
