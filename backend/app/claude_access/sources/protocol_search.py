"""Volltextsuche in Protokollen (hocX 1.17, Paket W; Index ``protocol_search_doc``, Migration 1610).

Lesbar ist genau, was ``protocols_list`` zeigt: jede Indexzeile wird mit dem Protokoll verbunden und
über ``sources.protocols._base`` eingegrenzt - abgeschlossen (Entwürfe nie: weder Connector noch
Assistent haben je ``meetings.read_drafts``), Leseregel der App (``ProtocolReadScope``, Lesekreis),
Klassifizierung höchstens «intern» (``clearance``), Filter der Verbindung (Vorlagen, Zeitraum).
Der Index selbst trägt keine Leseregel; unter der Rolle ``hocx_connector`` blendet zusätzlich eine
RESTRICTIVE-Policy Zeilen aus Protokollen über «intern» aus.

Die Suche schreibt nie (der Index wird nur von Triggern beim Speichern gepflegt).
"""
from __future__ import annotations

import uuid
from dataclasses import dataclass
from datetime import date

from sqlalchemy import func, or_, select
from sqlalchemy.orm import Session

from app.claude_access.context import ToolContext
from app.claude_access.sources import protocols as protocol_source
from app.core.sql_like import LIKE_ESCAPE, escape_like
from app.models import Protocol, ProtocolElement, ProtocolElementBlock, ProtocolSearchDoc


@dataclass(frozen=True)
class Hit:
    protocol: Protocol
    element_public_id: uuid.UUID
    element_title: str | None
    block_public_id: uuid.UUID
    block_title: str | None
    body: str


def search(db: Session, ctx: ToolContext, words: list[str | list[str]], *, date_from: date | None, date_to: date | None,
           template_id: uuid.UUID | None, offset: int, limit: int) -> list[Hit]:
    base = protocol_source._base(db, ctx)
    if base is None or not words:
        return []
    if template_id is not None:
        from app.models import Template

        base = base.where(Protocol.template_id.in_(
            select(Template.id).where(Template.public_id == template_id, Template.tenant_id == ctx.tenant_id)))
    if date_from is not None:
        base = base.where(Protocol.protocol_date >= date_from)
    if date_to is not None:
        base = base.where(Protocol.protocol_date <= date_to)
    readable = base.with_only_columns(Protocol.id).subquery()
    statement = (
        select(ProtocolSearchDoc, Protocol, ProtocolElement.public_id, ProtocolElementBlock.public_id)
        .join(Protocol, Protocol.id == ProtocolSearchDoc.protocol_id)
        .join(ProtocolElement, ProtocolElement.id == ProtocolSearchDoc.protocol_element_id)
        .join(ProtocolElementBlock, ProtocolElementBlock.id == ProtocolSearchDoc.protocol_element_block_id)
        .where(ProtocolSearchDoc.tenant_id == ctx.tenant_id, Protocol.tenant_id == ctx.tenant_id,
               ProtocolSearchDoc.protocol_id.in_(select(readable.c.id)))
    )
    # Jedes Wort ist ein Text oder (1.19, QW8) eine Gruppe von Schreibweisen (Wortstamm, Synonyme): eine davon genügt
    for word in words:
        options = [word] if isinstance(word, str) else list(word)
        statement = statement.where(or_(*[
            ProtocolSearchDoc.haystack.like(func.concat("%", func.hocx_search_fold(escape_like(option)), "%"), escape=LIKE_ESCAPE)
            for option in options]))
    rows = db.execute(
        statement.order_by(Protocol.protocol_date.desc(), Protocol.id.desc(), ProtocolSearchDoc.element_sort,
                           ProtocolSearchDoc.block_sort, ProtocolSearchDoc.id)
        .offset(offset).limit(limit)
    ).all()
    return [
        Hit(protocol=protocol, element_public_id=element_public_id,
            element_title=doc.element_title, block_public_id=block_public_id, block_title=doc.block_title, body=doc.body)
        for doc, protocol, element_public_id, block_public_id in rows
    ]



def blocks_of(db: Session, ctx: ToolContext, protocol: Protocol, *, limit: int = 80) -> list[tuple[uuid.UUID, uuid.UUID, str]]:
    """Texte der Blöcke eines (schon geprüften) Protokolls aus dem Suchindex, in Dokumentreihenfolge:
    (Traktandum, Block, Text) - nur für Fundstellen-Anker (1.19), nie für die Ausgabe an den Anbieter."""
    rows = db.execute(
        select(ProtocolElement.public_id, ProtocolElementBlock.public_id, ProtocolSearchDoc.body)
        .select_from(ProtocolSearchDoc)
        .join(ProtocolElement, ProtocolElement.id == ProtocolSearchDoc.protocol_element_id)
        .join(ProtocolElementBlock, ProtocolElementBlock.id == ProtocolSearchDoc.protocol_element_block_id)
        .where(ProtocolSearchDoc.tenant_id == ctx.tenant_id, ProtocolSearchDoc.protocol_id == protocol.id)
        .order_by(ProtocolSearchDoc.element_sort, ProtocolSearchDoc.block_sort, ProtocolSearchDoc.id)
        .limit(limit)
    ).all()
    return [(element_id, block_id, body or "") for element_id, block_id, body in rows]
