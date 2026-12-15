// Abläufe «Blöcke im Protokoll-Editor» (1.16): anlegen, verknüpfen, sortieren, löschen, einstellen.
// Eigenes Modul, das der Editor erst bei der ersten Block-Aktion per import() lädt (Budget der
// Protokollseite, CLAUDE.md «Bundle-Budgets nicht erhöhen»). Der Server verteilt structure_changed
// an andere Editoren; hier nur der eigene Zustand.

import type { Dispatch, MutableRefObject, SetStateAction } from "react";

import type { BlockSettingsPatch } from "@/components/protocol/protocol-block-settings";
import type { useConfirm } from "@/contexts/confirm-context";
import type { useToast } from "@/contexts/toast-context";
import type { NewEventDraft } from "@/components/protocol/protocol-block-new-event";
import { ApiError, browserApiFetch } from "@/lib/api/client";
import type { EditorBlockType, EventLinkField } from "@/lib/protocol/block-kind";
import type { EventSummary, ProtocolElement } from "@/types/api";

type Block = ProtocolElement["blocks"][number];

/** Offener Auswahl-Dialog «Termin verknüpfen»/«Liste anzeigen» (neuer Block bzw. Termin wechseln) */
export type BlockLinkRequest =
  | { mode: "event"; elementId: string; agendaTitle: string; afterBlockId?: string; changeBlockId?: string }
  | { mode: "list"; elementId: string; afterBlockId?: string };

export type BlockOpsContext = {
  elementsRef: MutableRefObject<ProtocolElement[]>;
  setElements: Dispatch<SetStateAction<ProtocolElement[]>>;
  reloadElementsFromServer: () => Promise<unknown>;
  updateBlockInState: (blockId: string, updater: (current: Block) => Block) => void;
  showToast: ReturnType<typeof useToast>;
  confirm: ReturnType<typeof useConfirm>;
  /** Übersetzung im Namensraum protocols.editor */
  t: (key: string, values?: Record<string, string | number>) => string;
  activateBlock: (blockId: string | null) => void;
  openBlockSettings: (blockId: string) => Promise<void>;
  openLinkDialog: (request: BlockLinkRequest) => Promise<void>;
  setEvents: Dispatch<SetStateAction<EventSummary[]>>;
  setSettingsBlockId: (blockId: string | null) => void;
};

/** Nach Einstellen/Zurücksetzen nur Titel, Ausgabe, Konfiguration und Herkunft übernehmen: die
 * Einzelantwort der API trägt keine Typcodes und keine Inhalte (Text, Anzeige, Pendenz). */
export function mergeBlockSettings(block: Block, updated: Block): Block {
  return {
    ...block,
    title_snapshot: updated.title_snapshot,
    display_title_snapshot: updated.display_title_snapshot,
    block_title_snapshot: updated.block_title_snapshot,
    export_visible_snapshot: updated.export_visible_snapshot,
    is_editable_snapshot: updated.is_editable_snapshot,
    configuration_snapshot_json: updated.configuration_snapshot_json,
    public_reference_ids: updated.public_reference_ids ?? block.public_reference_ids,
    config_version: updated.config_version,
    origin: updated.origin,
    config_customized: updated.config_customized,
  };
}

function message(err: unknown, fallback: string) {
  return err instanceof Error ? err.message : fallback;
}

export async function addBlock(ctx: BlockOpsContext, elementId: string, type: EditorBlockType, afterBlockId?: string, extra: Record<string, unknown> = {}): Promise<boolean> {
  // «Termin verknüpfen» und «Liste anzeigen» brauchen zuerst eine Auswahl (Dialog, Teil 2)
  if (type === "event_link" && !extra.event_id) {
    const element = ctx.elementsRef.current.find((entry) => entry.id === elementId);
    await ctx.openLinkDialog({ mode: "event", elementId, agendaTitle: element?.section_name_snapshot ?? "", afterBlockId });
    return false;
  }
  if (type === "list" && !extra.list_id) {
    await ctx.openLinkDialog({ mode: "list", elementId, afterBlockId });
    return false;
  }
  try {
    const created = await browserApiFetch<Block>(`/api/protocol-elements/${elementId}/blocks`, {
      method: "POST",
      body: JSON.stringify({ element_type: type, ...(afterBlockId ? { after_block_id: afterBlockId } : {}), ...extra }),
    });
    await ctx.reloadElementsFromServer();
    // Text und Pendenzen gleich zum Schreiben öffnen, Bild und Terminliste einstellen; verknüpfte
    // Termine und Listen sind nach der Auswahl schon fertig
    if (type === "text" || type === "todo") ctx.activateBlock(created.id);
    else if (type === "image" || type === "event_list" || type === "people") await ctx.openBlockSettings(created.id);
    return true;
  } catch (err: unknown) {
    ctx.showToast(message(err, ctx.t("blocks.addFailed")), "error");
    return false;
  }
}

export async function linkEvent(
  ctx: BlockOpsContext, request: Extract<BlockLinkRequest, { mode: "event" }>, event: EventSummary, fields: EventLinkField[] | null,
): Promise<boolean> {
  // Termin aus der Auswahl kennt der Editor danach (die Liste kann unvollständig geladen sein)
  ctx.setEvents((current) => (current.some((entry) => entry.id === event.id) ? current : [...current, event]));
  if (request.changeBlockId) {
    const ok = await saveBlockSettings(ctx, request.changeBlockId, { event_id: event.id });
    if (ok) ctx.setSettingsBlockId(request.changeBlockId);
    return ok;
  }
  return addBlock(ctx, request.elementId, "event_link", request.afterBlockId, { event_id: event.id, ...(fields ? { event_fields: fields } : {}) });
}

/** 1.17: Termin anlegen und im selben Aufruf verknüpfen; Toast mit «Rückgängig» (Server prüft:
 * dieselbe Person, höchstens 10 Minuten, Termin unberührt - sonst bleibt der Termin im Kalender). */
export async function createEventAndLink(
  ctx: BlockOpsContext, request: Extract<BlockLinkRequest, { mode: "event" }>, draft: NewEventDraft, fields: EventLinkField[],
): Promise<boolean> {
  const { newEventPayload } = await import("@/components/protocol/protocol-block-new-event");
  let created: Block & { created_event?: EventSummary | null };
  try {
    created = await browserApiFetch<Block & { created_event?: EventSummary | null }>(`/api/protocol-elements/${request.elementId}/blocks`, {
      method: "POST",
      body: JSON.stringify({
        element_type: "event_link",
        ...(request.afterBlockId ? { after_block_id: request.afterBlockId } : {}),
        new_event: newEventPayload(draft),
        event_fields: fields,
      }),
    });
  } catch (err: unknown) {
    ctx.showToast(message(err, ctx.t("blocks.newEvent.createFailed")), "error");
    return false;
  }
  const event = created.created_event ?? null;
  if (event) ctx.setEvents((current) => (current.some((entry) => entry.id === event.id) ? current : [...current, event]));
  await ctx.reloadElementsFromServer();
  ctx.showToast(ctx.t("blocks.newEvent.created"), "success", {
    action: { label: ctx.t("blocks.newEvent.undo"), onClick: () => void undoCreatedEvent(ctx, created.id, event?.id ?? null) },
  });
  return true;
}

async function undoCreatedEvent(ctx: BlockOpsContext, blockId: string, eventId: string | null) {
  try {
    await browserApiFetch(`/api/protocol-element-blocks/${blockId}?with_created_event=true`, { method: "DELETE" });
  } catch (err: unknown) {
    const refused = err instanceof ApiError && err.status === 409;
    ctx.showToast(refused ? ctx.t("blocks.newEvent.undoRefused") : message(err, ctx.t("blocks.newEvent.undoFailed")), "error");
    return;
  }
  ctx.setElements((current) => current.map((element) => ({ ...element, blocks: element.blocks.filter((block) => block.id !== blockId) })));
  if (eventId) ctx.setEvents((current) => current.filter((entry) => entry.id !== eventId));
  ctx.showToast(ctx.t("blocks.newEvent.undone"), "info");
}

export async function deleteBlock(ctx: BlockOpsContext, blockId: string, title: string, mode: "delete" | "unlink" = "delete") {
  const ok = await ctx.confirm(mode === "unlink" ? {
    title: ctx.t("blocks.unlinkTitle"),
    message: ctx.t("blocks.unlinkMessage", { title }),
    // Design «Popups im Editor»: blau, der Termin bleibt bestehen
    icon: "link",
    confirmLabel: ctx.t("blocks.unlinkAction"),
  } : {
    title: ctx.t("blocks.deleteTitle", { title }),
    message: ctx.t("blocks.deleteMessage"),
    tone: "danger",
    icon: "delete",
    confirmLabel: ctx.t("blocks.deleteAction"),
  });
  if (!ok) return;
  try {
    await browserApiFetch(`/api/protocol-element-blocks/${blockId}`, { method: "DELETE" });
    ctx.setElements((current) => current.map((element) => ({ ...element, blocks: element.blocks.filter((block) => block.id !== blockId) })));
  } catch (err: unknown) {
    ctx.showToast(message(err, ctx.t("blocks.deleteFailed")), "error");
  }
}

async function saveBlockOrder(ctx: BlockOpsContext, elementId: string, next: string[], expected: string[]) {
  const element = ctx.elementsRef.current.find((entry) => entry.id === elementId);
  if (!element) return;
  const byId = new Map(element.blocks.map((block) => [block.id, block]));
  ctx.setElements((current) => current.map((entry) => (entry.id === elementId ? { ...entry, blocks: next.map((id) => byId.get(id)!) } : entry)));
  try {
    await browserApiFetch(`/api/protocol-elements/${elementId}/block-order`, {
      method: "PUT",
      body: JSON.stringify({ block_ids: next, expected_block_ids: expected }),
    });
  } catch (err: unknown) {
    await ctx.reloadElementsFromServer();
    ctx.showToast(message(err, ctx.t("orderSaveFailed")), "error");
  }
}

export async function moveBlock(ctx: BlockOpsContext, elementId: string, blockId: string, delta: -1 | 1) {
  const element = ctx.elementsRef.current.find((entry) => entry.id === elementId);
  if (!element) return;
  const expected = element.blocks.map((block) => block.id);
  const index = expected.indexOf(blockId);
  const target = index + delta;
  if (index < 0 || target < 0 || target >= expected.length) return;
  const next = [...expected];
  [next[index], next[target]] = [next[target], next[index]];
  await saveBlockOrder(ctx, elementId, next, expected);
}

/** Ziehen am Griff: nach unten gezogen hinter das Ziel, nach oben davor. */
export function reorderBlock(ctx: BlockOpsContext, elementId: string, sourceId: string, targetId: string) {
  const element = ctx.elementsRef.current.find((entry) => entry.id === elementId);
  if (!element) return;
  const ids = element.blocks.map((block) => block.id);
  const from = ids.indexOf(sourceId);
  const to = ids.indexOf(targetId);
  if (from < 0 || to < 0 || from === to) return;
  const next = ids.filter((id) => id !== sourceId);
  next.splice(next.indexOf(targetId) + (to > from ? 1 : 0), 0, sourceId);
  void saveBlockOrder(ctx, elementId, next, ids);
}

export async function saveBlockSettings(ctx: BlockOpsContext, blockId: string, patch: BlockSettingsPatch): Promise<boolean> {
  try {
    const updated = await browserApiFetch<Block>(`/api/protocol-element-blocks/${blockId}/settings`, {
      method: "PATCH",
      body: JSON.stringify(patch),
    });
    ctx.updateBlockInState(blockId, (block) => mergeBlockSettings(block, updated));
    return true;
  } catch (err: unknown) {
    ctx.showToast(message(err, ctx.t("blocks.settingsFailed")), "error");
    return false;
  }
}

export async function resetBlockToTemplate(ctx: BlockOpsContext, blockId: string) {
  const ok = await ctx.confirm({ title: ctx.t("blocks.resetTitle"), message: ctx.t("blocks.resetMessage"), confirmLabel: ctx.t("blocks.resetAction"), icon: "reverse" });
  if (!ok) return;
  try {
    const updated = await browserApiFetch<Block>(`/api/protocol-element-blocks/${blockId}/reset-to-template`, { method: "POST" });
    ctx.updateBlockInState(blockId, (block) => mergeBlockSettings(block, updated));
  } catch (err: unknown) {
    ctx.showToast(message(err, ctx.t("blocks.settingsFailed")), "error");
  }
}
