"use client";

import { ProtocolBlockLinkDialog } from "@/components/protocol/protocol-block-link-dialog";
import { type BlockLinkRequest, type BlockOpsContext, addBlock, createEventAndLink, linkEvent, resetBlockToTemplate, saveBlockSettings } from "@/components/protocol/protocol-block-ops";
import { ProtocolBlockSettings } from "@/components/protocol/protocol-block-settings";
import { blockEventPublicId } from "@/components/protocol/protocol-editor-shared";
import type { EventSummary, ParticipantSummary, ProtocolElement, StructuredListDefinition } from "@/types/api";

// Dialoge «Einstellungen» und «Termin verknüpfen»/«Liste anzeigen» des Protokoll-Editors (Blöcke im
// Editor, 1.16). Lädt erst beim ersten Öffnen per import() (Budget der Protokollseite).

type Props = {
  ctx: BlockOpsContext;
  elements: ProtocolElement[];
  events: EventSummary[];
  lists: StructuredListDefinition[];
  participants: ParticipantSummary[];
  templateHref: string | null;
  settingsBlockId: string | null;
  linkRequest: BlockLinkRequest | null;
  onCloseLink: () => void;
};

export function ProtocolBlockDialogs({ ctx, elements, events, lists, participants, templateHref, settingsBlockId, linkRequest, onCloseLink }: Props) {
  const settingsElement = settingsBlockId ? elements.find((element) => element.blocks.some((block) => block.id === settingsBlockId)) : undefined;
  const settingsBlock = settingsElement?.blocks.find((block) => block.id === settingsBlockId);
  const eventId = settingsBlock ? blockEventPublicId(settingsBlock) : undefined;
  return (
    <>
      {settingsBlock && settingsElement ? (
        <ProtocolBlockSettings
          key={settingsBlock.id}
          block={settingsBlock}
          templateHref={templateHref}
          onClose={() => ctx.setSettingsBlockId(null)}
          onSave={(patch) => saveBlockSettings(ctx, settingsBlock.id, patch)}
          onReset={() => resetBlockToTemplate(ctx, settingsBlock.id)}
          participants={participants}
          lists={lists}
          linkedEvent={eventId ? events.find((event) => event.id === eventId) : undefined}
          onChangeEvent={() => {
            ctx.setSettingsBlockId(null);
            void ctx.openLinkDialog({ mode: "event", elementId: settingsElement.id, agendaTitle: settingsElement.section_name_snapshot, changeBlockId: settingsBlock.id });
          }}
        />
      ) : null}
      {linkRequest?.mode === "event" ? (
        <ProtocolBlockLinkDialog
          mode="event"
          elementId={linkRequest.elementId}
          agendaTitle={linkRequest.agendaTitle}
          pickOnly={Boolean(linkRequest.changeBlockId)}
          onClose={onCloseLink}
          onLinkEvent={(event, fields) => linkEvent(ctx, linkRequest, event, fields)}
          onCreateEvent={(draft, fields) => createEventAndLink(ctx, linkRequest, draft, fields)}
        />
      ) : linkRequest?.mode === "list" ? (
        <ProtocolBlockLinkDialog
          mode="list"
          lists={lists}
          onClose={onCloseLink}
          onPickList={(listId) => addBlock(ctx, linkRequest.elementId, "list", linkRequest.afterBlockId, { list_id: listId })}
        />
      ) : null}
    </>
  );
}
