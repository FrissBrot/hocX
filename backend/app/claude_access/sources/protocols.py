"""Protokolle für den Claude-Zugriff (Plan 2.3, 4.1; Entscheid 11: nur abgeschlossene).

Lesbar ist, was die App dem gekürzten Benutzer zeigt (``AccessService.protocol_read_scope``) -
geschnitten mit «abgeschlossen» (auch eingeschränkte Leser sehen nie Entwürfe) und den Filtern der
Verbindung (Vorlagen, Sitzungsdatum). Text kommt aus ``element_blocks`` (``render``).
"""
from __future__ import annotations

import uuid
from dataclasses import dataclass
from datetime import date

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.claude_access import render
from app.claude_access.masking import Masker, masker_for_tenant
from app.claude_access.context import ToolContext
from app.claude_access.policy import NotFound, register_verifier
from app.core.sql_like import LIKE_ESCAPE, contains_pattern
from app.models import Protocol, Template
from app.services.access_service import FINAL_PROTOCOL_STATUS, AccessService


@dataclass(frozen=True)
class ListArgs:
    template_id: uuid.UUID | None = None
    date_from: date | None = None
    date_to: date | None = None
    query: str | None = None
    # Sortierrichtung nach Sitzungsdatum: "newest" (neueste zuerst, Standard) oder "oldest" (älteste zuerst)
    order: str = "newest"


def _base(db: Session, principal: ToolContext):
    """Alle Protokolle, die die Verbindung zeigt - als Select (ohne Sortierung/Paging)."""
    filters = principal.filters("protocols")
    # 1.11: ohne Freigabe (Vorlagen oder «alle») zeigt der Bereich nichts
    if filters is None or not filters.has_release() or principal.area_denial("protocols") is not None:
        return None
    scope = AccessService().protocol_read_scope(db, principal.user)
    statement = select(Protocol).where(
        Protocol.tenant_id == principal.tenant_id, Protocol.status == FINAL_PROTOCOL_STATUS,
        # Harte Grenze K4: höchstens «intern» (Kanal connector), unabhängig von der Leseregel der App
        principal.clearance.allows(Protocol),
    )
    if scope is not None:
        # Ohne meetings.read_drafts ist scope nie None; sonst gilt die Regel der App (final/assigned/none)
        statement = statement.where(scope.readable(Protocol.id))
    if not filters.all_templates:
        statement = statement.where(Protocol.template_id.in_(
            select(Template.id).where(Template.public_id.in_(filters.template_ids), Template.tenant_id == principal.tenant_id)))
    if filters.date_from is not None:
        statement = statement.where(Protocol.protocol_date >= filters.date_from)
    if filters.date_to is not None:
        statement = statement.where(Protocol.protocol_date <= filters.date_to)
    return statement


def list_protocols(db: Session, principal: ToolContext, args: ListArgs, *, offset: int, limit: int) -> list[tuple[Protocol, str]]:
    statement = _base(db, principal)
    if statement is None:
        return []
    if args.template_id is not None:
        statement = statement.where(Protocol.template_id.in_(
            select(Template.id).where(Template.public_id == args.template_id, Template.tenant_id == principal.tenant_id)))
    if args.date_from is not None:
        statement = statement.where(Protocol.protocol_date >= args.date_from)
    if args.date_to is not None:
        statement = statement.where(Protocol.protocol_date <= args.date_to)
    if args.query:
        pattern = contains_pattern(args.query)
        if principal.mask_names_for("protocols"):
            # Mit Namensmaskierung nur in der Nummer suchen: eine Suche im unmaskierten Titel verriete
            # über die Treffer, in welchen Titeln ein Name steht (Security-Review 1.8, N2)
            statement = statement.where(Protocol.protocol_number.ilike(pattern, escape=LIKE_ESCAPE))
        else:
            statement = statement.where(Protocol.protocol_number.ilike(pattern, escape=LIKE_ESCAPE) | Protocol.title.ilike(pattern, escape=LIKE_ESCAPE))
    if args.order == "oldest":
        order = (Protocol.protocol_date.asc(), Protocol.id.asc())
    else:
        order = (Protocol.protocol_date.desc(), Protocol.id.desc())
    rows = list(db.scalars(statement.order_by(*order).offset(offset).limit(limit)))
    names = _template_names(db, principal.tenant_id, {row.template_id for row in rows})
    return [(row, names.get(row.template_id, "")) for row in rows]


def count(db: Session, principal: ToolContext) -> int:
    from sqlalchemy import func

    statement = _base(db, principal)
    if statement is None:
        return 0
    return int(db.scalar(select(func.count()).select_from(statement.with_only_columns(Protocol.id).subquery())) or 0)


def _template_names(db: Session, tenant_id: int, ids: set[int]) -> dict[int, str]:
    if not ids:
        return {}
    return dict(db.execute(select(Template.id, Template.name).where(Template.id.in_(ids), Template.tenant_id == tenant_id)).all())


def verify(db: Session, principal: ToolContext, ids: list[uuid.UUID]) -> set[uuid.UUID]:
    statement = _base(db, principal)
    if statement is None or not ids:
        return set()
    return set(db.scalars(statement.with_only_columns(Protocol.public_id).where(Protocol.public_id.in_(list(dict.fromkeys(ids))))))


register_verifier("protocols", verify)


def get_protocol(db: Session, principal: ToolContext, protocol_id: uuid.UUID) -> tuple[Protocol, str]:
    """Protokoll der Verbindung oder NotFound - fremde, unbekannte, Entwürfe und ausgefilterte
    ergeben dieselbe Antwort."""
    statement = _base(db, principal)
    if statement is None:
        raise NotFound()
    protocol = db.scalar(statement.where(Protocol.public_id == protocol_id))
    if protocol is None or not AccessService().can_read_protocol(db, principal.user, protocol.id):
        raise NotFound()
    return protocol, _template_names(db, principal.tenant_id, {protocol.template_id}).get(protocol.template_id, "")


def masker(db: Session, tenant_id: int) -> Masker:
    """Neuer Masker des Mandanten (Vorschau, Tests). Werkzeuge nutzen ``ctx.masker(db)``."""
    return masker_for_tenant(db, tenant_id)


def _image_refs(db: Session, ctx, protocol: Protocol) -> dict[str, list[tuple[uuid.UUID, str]]]:
    content = ctx.protocol_content(protocol)
    refs: dict[str, list[tuple[uuid.UUID, str]]] = {}
    for element in content.elements:
        for block in content.blocks(element.id):
            images = content.images(block.id)
            if images:
                refs[str(block.public_id)] = [
                    (row.StoredFile.public_id, row.ProtocolImage.caption or row.ProtocolImage.title or row.StoredFile.original_name)
                    for row in images
                ]
    return refs


@dataclass(frozen=True)
class RenderedProtocol:
    markdown: str
    photo_ids: list[uuid.UUID]


def render_markdown(db: Session, principal: ToolContext, protocol: Protocol, template_name: str, *, section: str | None = None,
                    mask: bool | None = None) -> RenderedProtocol:
    from app.claude_access.sources import photos
    from app.documents.providers.protocol import element_blocks

    language = principal.language
    ctx = render.build_context(db, tenant_id=principal.tenant_id, user=principal.user, language=language, protocol=protocol)
    elements = element_blocks(ctx, protocol)
    refs = _image_refs(db, ctx, protocol)
    all_photo_ids = [photo_id for items in refs.values() for photo_id, _ in items]
    visible = photos.verify(db, principal, all_photo_ids) if principal.area_denial("photos") is None else set()
    title = protocol.title or protocol.protocol_number
    header = [f"# Protokoll {protocol.protocol_number}: {title}", f"Datum: {protocol.protocol_date.isoformat()} · Vorlage: {template_name}"]
    masking = principal.masker(db) if (principal.mask_names_for("protocols") if mask is None else mask) else None
    text, referenced = render.render_protocol(elements, header=header, language=language, image_refs=refs, visible_photo_ids=visible,
                                              section=section, title_view=masking.mask_unnumbered if masking else None)
    if masking is not None:
        text = masking.mask(text)
    return RenderedProtocol(markdown=text, photo_ids=referenced)


def dispatch_info(db: Session, principal: ToolContext, *, protocol_id: int | None = None, event_id: int | None = None, kind: str) -> dict | None:
    """Versand aus hocX (1.19 D3): wann zuletzt und an wie viele Personen - nur Zahlen, keine Namen,
    kein Betreff/Text (die Werkzeug-Rolle liest nur diese Spalten, Migration 2240)."""
    from app.models import MeetingDispatch

    query = select(MeetingDispatch.created_at, MeetingDispatch.recipient_count).where(
        MeetingDispatch.tenant_id == principal.tenant_id, MeetingDispatch.kind == kind, MeetingDispatch.is_test.is_(False),
    )
    query = query.where(MeetingDispatch.protocol_id == protocol_id) if protocol_id is not None else query.where(MeetingDispatch.event_id == event_id)
    rows = db.execute(query.order_by(MeetingDispatch.created_at.desc())).all()
    if not rows:
        return None
    from app.core.swiss_date import swiss_date

    return {"zuletzt_am": swiss_date(rows[0].created_at).isoformat(), "an_personen": int(rows[0].recipient_count), "anzahl_versaende": len(rows)}
