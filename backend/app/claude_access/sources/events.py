"""Termine für den Claude-Zugriff (1.10, Plan 2.3/5).

Lesbar ist, was die Terminliste der App zeigt (``GET /events``: alle Termine des Mandanten mit
``meetings.read``), eingegrenzt durch die Verbindung (Zeitraum, Termin-Tags). Personenlisten
(Organisation, Leitung, Teilnehmende, Spezialrollen) gehen nie hinaus, nur ihre Anzahl
(Datensparsamkeit); Namen in Freitexten je nach Maskierung.
"""
from __future__ import annotations

import uuid
from dataclasses import dataclass
from datetime import date

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.claude_access.context import ToolContext
from app.claude_access.policy import register_verifier
from app.core.sql_like import LIKE_ESCAPE, contains_pattern
from app.models import Event, EventCategory


@dataclass(frozen=True)
class ListArgs:
    date_from: date | None = None
    date_to: date | None = None
    tag: str | None = None
    # 1.16 (W6): Suche im Titel (nur ohne Namensmaskierung, siehe tools/events.py), Kategorie-Code,
    # abgesagte ausblenden
    query: str | None = None
    category: str | None = None
    exclude_cancelled: bool = False


def _query(principal: ToolContext, args: ListArgs | None = None):
    filters = principal.filters("events")
    # 1.11: ohne Freigabe (Tags oder «alle») zeigt der Bereich nichts
    if filters is None or not filters.has_release() or principal.area_denial("events") is not None:
        return None
    args = args or ListArgs()
    # Harte Grenze K4: höchstens «intern» (Kanal connector)
    statement = select(Event).where(Event.tenant_id == principal.tenant_id, principal.clearance.allows(Event))
    # Zeitraum: die Grenzen der Verbindung gelten immer, die Werkzeug-Argumente grenzen weiter ein
    froms = [value for value in (filters.date_from, args.date_from) if value is not None]
    tos = [value for value in (filters.date_to, args.date_to) if value is not None]
    if froms:
        # Mehrtägige Termine zählen, solange sie in den Zeitraum hineinreichen
        statement = statement.where(func.coalesce(Event.event_end_date, Event.event_date) >= max(froms))
    if tos:
        statement = statement.where(Event.event_date <= min(tos))
    if not filters.all_events:
        statement = statement.where(func.lower(Event.tag).in_([tag.lower() for tag in filters.tags_any]))
    if args.tag:
        statement = statement.where(func.lower(Event.tag) == args.tag.lower())
    if args.query:
        statement = statement.where(Event.title.ilike(contains_pattern(args.query), escape=LIKE_ESCAPE))
    if args.category:
        statement = statement.where(Event.event_category_id.in_(
            select(EventCategory.id).where(func.lower(EventCategory.code) == args.category.lower())))
    if args.exclude_cancelled:
        statement = statement.where(Event.is_cancelled.is_(False))
    return statement


def list_events(db: Session, principal: ToolContext, args: ListArgs, *, offset: int, limit: int) -> list[Event]:
    statement = _query(principal, args)
    if statement is None:
        return []
    return list(db.scalars(statement.order_by(Event.event_date.asc(), Event.start_time.asc().nulls_last(), Event.id.asc())
                           .offset(offset).limit(limit)))


def count(db: Session, principal: ToolContext) -> int:
    statement = _query(principal)
    if statement is None:
        return 0
    return int(db.scalar(select(func.count()).select_from(statement.with_only_columns(Event.id).subquery())) or 0)


def verify(db: Session, principal: ToolContext, ids: list[uuid.UUID]) -> set[uuid.UUID]:
    statement = _query(principal)
    if statement is None or not ids:
        return set()
    return set(db.scalars(statement.with_only_columns(Event.public_id).where(Event.public_id.in_(list(dict.fromkeys(ids))))))


register_verifier("events", verify)


def category_codes(db: Session, ids: set[int]) -> dict[int, str]:
    if not ids:
        return {}
    return dict(db.execute(select(EventCategory.id, EventCategory.code).where(EventCategory.id.in_(ids))).all())


def people_count(event: Event) -> int:
    """Anzahl der Personen in allen Rollen des Termins (ohne Namen)."""
    ids: set[int] = set()
    for column in (event.organizer_ids, event.leadership_ids, event.participant_ids, event.spezial1_ids, event.spezial2_ids, event.spezial3_ids):
        ids.update(int(value) for value in (column or []) if isinstance(value, int))
    return len(ids) or int(event.participant_count or 0)
