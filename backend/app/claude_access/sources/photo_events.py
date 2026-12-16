"""Fotos nach Termin (Claude 1.11): Termin je Foto und Suche über den Termin.

Verknüpfung Foto ↔ Termin aus dem bestehenden Modell (wie die Fotoseite der App):
- Galerie-Upload: ``gallery_image.event_id`` (beim Upload gewählt oder per Aufnahmedatum zugeordnet,
  ``photo_event_link_service``; auch Uploads auf ein Abgabe-Element mit Termin),
- Abgabe: ``submission_upload.event_id`` (Element «Termin» eines Auftrags),
- Protokollbild: ``protocol.event_id`` (Protokoll zum Termin; nur abgeschlossene, für die Person lesbare Protokolle).

Der Termin-Bezug gibt nie etwas frei: gesucht wird immer innerhalb der Fotoliste der Verbindung
(``photos._filters``: Quelle, Alben/Einzelfotos/«alle», Default-Deny, Partner nie, Rechte der Person).
Der Bereich «Termine» der Verbindung ist nicht nötig. Termin-Angaben (Titel, Datum, ID) gehen aber
nur hinaus und sind nur suchbar, wenn die Person Termine lesen darf (``meetings.read`` des gekürzten
Benutzers, wie ``GET /events``), der Verein Termine für Claude erlaubt (Obergrenze) und - hat die
Verbindung einen Bereich «Termine» - der Termin dort freigegeben ist (``_event_conditions``); sonst verhält sich ein Termin-Filter wie «keine Treffer» und die
Freitextsuche bleibt bei Dateiname, Bezug und Tags. Titel laufen durch die Namensmaskierung des
Bereichs Fotos (immer an, solange die Verbindung dort keinen Schalter hat).
"""
from __future__ import annotations

import uuid
from dataclasses import dataclass
from datetime import date

from sqlalchemy import func, literal, select
from sqlalchemy.orm import Session

from app.claude_access.context import ToolContext
from app.claude_access.sources import photos as photo_source
from app.core.permissions import P
from app.core.sql_like import LIKE_ESCAPE, contains_pattern
from app.models import Event, Protocol, StoredFile
from app.models.entities import (
    GalleryImage,
    ProtocolElement,
    ProtocolElementBlock,
    ProtocolImage,
    SubmissionAssignment,
    SubmissionUpload,
    SubmissionUploadFile,
)

# Höchstens so viele Termine je Suche und so viele verknüpfte Fotos als Kandidaten
MAX_EVENTS = 50
MAX_LINKED_FILES = 2000
# Freitext + Termin-Titel: höchstens so weit blättern
MAX_MERGE_OFFSET = 500


@dataclass(frozen=True)
class EventArgs:
    text: str | None = None
    event_id: uuid.UUID | None = None
    on_date: date | None = None

    def given(self) -> bool:
        return bool(self.text) or self.event_id is not None or self.on_date is not None


@dataclass(frozen=True)
class PhotoEvent:
    public_id: uuid.UUID
    title: str
    event_date: date
    event_end_date: date | None


def _event_conditions(principal: ToolContext) -> list | None:
    """Welche Termine über Fotos sichtbar sind (None = keine). Leserecht ``meetings.read`` und
    Vereins-Obergrenze «Termine» (Security-Review 1.11: der Verein hat Termine für Claude bewusst
    aus- oder eingeschaltet). Hat die Verbindung einen Bereich «Termine», gilt dessen Freigabe
    (Default-Deny, Zeitraum, Tags) auch hier; ohne diesen Bereich alle Termine des Vereins."""
    if not principal.user.can(P.MEETINGS_READ) or not principal.tenant_allows("events"):
        return None
    # Harte Grenze K4: Termine an Fotos höchstens «intern» (Titel/Datum gehen mit hinaus)
    conditions: list = [Event.tenant_id == principal.tenant_id, principal.clearance.allows(Event)]
    filters = principal.filters("events")
    if filters is None:
        return conditions
    if not filters.has_release():
        return None
    if filters.date_from is not None:
        conditions.append(func.coalesce(Event.event_end_date, Event.event_date) >= filters.date_from)
    if filters.date_to is not None:
        conditions.append(Event.event_date <= filters.date_to)
    if not filters.all_events:
        conditions.append(func.lower(Event.tag).in_([tag.lower() for tag in filters.tags_any]))
    return conditions


def events_readable(principal: ToolContext) -> bool:
    """Termin-Angaben nur, wenn die Person Termine lesen darf und der Verein Termine erlaubt."""
    return _event_conditions(principal) is not None


def matching_event_ids(db: Session, principal: ToolContext, args: EventArgs) -> list[int]:
    conditions = _event_conditions(principal)
    if conditions is None:
        return []
    statement = select(Event.id).where(*conditions)
    if args.text:
        statement = statement.where(Event.title.ilike(contains_pattern(args.text), escape=LIKE_ESCAPE))
    if args.event_id is not None:
        statement = statement.where(Event.public_id == args.event_id)
    if args.on_date is not None:
        statement = statement.where(Event.event_date <= args.on_date,
                                    func.coalesce(Event.event_end_date, Event.event_date) >= args.on_date)
    return list(db.scalars(statement.order_by(Event.event_date.desc(), Event.id.desc()).limit(MAX_EVENTS)))


def _links(db: Session, principal: ToolContext):
    """(stored_file.id, event.id, Rang) aller Verknüpfungen des Mandanten; Rang 0 = Galerie, 1 =
    Abgabe, 2 = Protokoll (der kleinste gilt, wenn ein Foto mehrfach verknüpft ist). Protokoll-
    Verknüpfungen nur aus Protokollen, die die Person über Claude lesen darf (abgeschlossen,
    ``photos.protocol_scope``): sonst bekäme ein Foto den Termin eines Entwurfs, der dasselbe Bild
    nutzt, und die Termin-Suche träfe darüber (Berechtigungs-Konsistenz B-6)."""
    tenant_id = principal.tenant_id
    protocol_scope = photo_source.protocol_scope(db, principal)
    gallery = (select(GalleryImage.stored_file_id.label("file_id"), GalleryImage.event_id.label("event_id"), literal(0).label("rank"))
               .where(GalleryImage.tenant_id == tenant_id, GalleryImage.event_id.is_not(None)))
    submission = (select(SubmissionUploadFile.stored_file_id.label("file_id"), SubmissionUpload.event_id.label("event_id"),
                         literal(1).label("rank"))
                  .join(SubmissionUpload, SubmissionUpload.id == SubmissionUploadFile.upload_id)
                  .join(SubmissionAssignment, SubmissionAssignment.id == SubmissionUpload.assignment_id)
                  .where(SubmissionAssignment.tenant_id == tenant_id, SubmissionUpload.event_id.is_not(None),
                         SubmissionUploadFile.stored_file_id.is_not(None)))
    protocol = (select(ProtocolImage.stored_file_id.label("file_id"), Protocol.event_id.label("event_id"),
                       literal(2).label("rank"))
                .join(ProtocolElementBlock, ProtocolElementBlock.id == ProtocolImage.protocol_element_block_id)
                .join(ProtocolElement, ProtocolElement.id == ProtocolElementBlock.protocol_element_id)
                .join(Protocol, Protocol.id == ProtocolElement.protocol_id)
                .where(Protocol.tenant_id == tenant_id, Protocol.event_id.is_not(None), protocol_scope.readable(Protocol.id),
                       principal.clearance.allows(Protocol)))  # K4: nie über ein vertrauliches Protokoll
    return gallery.union_all(submission, protocol).subquery()


def linked_file_ids(db: Session, principal: ToolContext, event_ids: list[int]) -> list[uuid.UUID]:
    """Public-IDs der mit diesen Terminen verknüpften Dateien (nur Kandidaten - die Fotoliste der
    Verbindung entscheidet, was davon sichtbar ist)."""
    if not event_ids:
        return []
    links = _links(db, principal)
    statement = (select(StoredFile.public_id).join(links, links.c.file_id == StoredFile.id)
                 .where(StoredFile.tenant_id == principal.tenant_id, links.c.event_id.in_(event_ids))
                 .group_by(StoredFile.public_id).order_by(func.max(StoredFile.id).desc()).limit(MAX_LINKED_FILES))
    return list(db.scalars(statement))


def events_for(db: Session, principal: ToolContext, photo_ids: list[uuid.UUID]) -> dict[uuid.UUID, PhotoEvent]:
    """Termin je Foto (Public-ID) - leer, wenn die Person keine Termine lesen darf."""
    conditions = _event_conditions(principal) if photo_ids else None
    if conditions is None:
        return {}
    links = _links(db, principal)
    rows = db.execute(
        select(StoredFile.public_id, links.c.rank, Event.public_id.label("event_public_id"), Event.title, Event.event_date, Event.event_end_date)
        .join(links, links.c.file_id == StoredFile.id)
        .join(Event, Event.id == links.c.event_id)
        .where(StoredFile.tenant_id == principal.tenant_id, *conditions, StoredFile.public_id.in_(photo_ids))
        .order_by(links.c.rank)
    ).all()
    result: dict[uuid.UUID, PhotoEvent] = {}
    for row in rows:
        result.setdefault(row.public_id, PhotoEvent(row.event_public_id, row.title, row.event_date, row.event_end_date))
    return result


def _sort_key(item) -> tuple:
    return (item.group_date or date.min, str(item.id))


def search(db: Session, principal: ToolContext, args: photo_source.SearchArgs, event: EventArgs, *, offset: int, limit: int) -> list:
    """Fotosuche mit Termin: ``event`` grenzt auf Fotos verknüpfter Termine ein (UND zu allen
    übrigen Filtern), ``args.query`` trifft zusätzlich Termin-Titel (ODER zu Dateiname, Bezug,
    Tags). Immer innerhalb der Fotoliste der Verbindung."""
    readable = events_readable(principal)
    if event.given() and not readable:
        return []
    candidates: list[uuid.UUID] | None = None
    if event.given():
        candidates = linked_file_ids(db, principal, matching_event_ids(db, principal, event))
        if not candidates:
            return []
    title_ids: list[uuid.UUID] = []
    if args.query and readable:
        title_ids = linked_file_ids(db, principal, matching_event_ids(db, principal, EventArgs(text=args.query)))
        if candidates is not None:
            allowed = set(candidates)
            title_ids = [file_id for file_id in title_ids if file_id in allowed]
    if candidates is None and not title_ids:
        return photo_source.search(db, principal, args, offset=offset, limit=limit)
    filters = photo_source._filters(db, principal, args)
    if filters is None:
        return []
    service = photo_source._file_service()
    common = {"sort_by": "group_date", "sort_dir": "desc", **filters}
    if not args.query:
        return service.list_tenant_files(db, principal.tenant_id, skip=offset, limit=limit, file_ids=candidates, **common)
    # Treffer der Freitextsuche ∪ Fotos der Termine mit passendem Titel, neueste zuerst. Zwei Listen
    # bis offset+limit: darum hier nur bis MAX_MERGE_OFFSET blättern (Last, Security-Review 1.11)
    if offset >= MAX_MERGE_OFFSET:
        return []
    window = offset + limit
    by_text = service.list_tenant_files(db, principal.tenant_id, skip=0, limit=window, search=args.query, file_ids=candidates, **common)
    by_title = service.list_tenant_files(db, principal.tenant_id, skip=0, limit=window, file_ids=title_ids, **common) if title_ids else []
    merged = {item.id: item for item in [*by_text, *by_title]}
    return sorted(merged.values(), key=_sort_key, reverse=True)[offset:window]
