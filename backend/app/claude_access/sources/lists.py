"""Listen für den KI-Assistenten (hocX 1.17, Paket W; Plan A2 1.3).

Leserecht wie die App: Listen sieht nur, wer ``meetings.edit`` hat (``GET /lists``). Das Recht kommt
nie in den gekürzten Benutzer, sondern gilt als Lesenachweis (``ToolContext.read_proofs``,
``executor.run_tool``). Nur aktive Listen des eigenen Mandanten, höchstens auf der Stufe des Kanals
(1.18, P5): «intern»; eine vertrauliche Liste nur in einer bestätigten Frage
(``AssistantPrincipal.clearance``), sonst ist sie unsichtbar (dieselbe Antwort wie eine unbekannte).
Zweite Linie: RESTRICTIVE-Policies der Rolle ``hocx_assistant`` (Migration 1540).

Spalten: nur bekannte Feldtypen; Spalten, deren Titel auf Kontaktangaben oder vertrauliche
Personenangaben deutet (E-Mail, Telefon, Adresse, Geburtsdatum, IBAN, AHV, Gesundheit …), fallen
weg - die Werkzeugausgabe nennt nur ihre Anzahl. Personen gehen als Platzhalter hinaus (Kennung
der Person, nie der Name), Termine nur mit Titel, wenn ``events_list`` den Termin zeigt (Bereich, Filter,
höchstens «intern»); Freitext
läuft durch die Maskierung (Namen und Kontaktmuster).
"""
from __future__ import annotations

import uuid
from dataclasses import dataclass

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.claude_access.context import ToolContext
from app.claude_access.policy import NotFound
from app.claude_access.sources import events as event_source
from app.core.sql_like import LIKE_ESCAPE, contains_pattern
from app.models import AppUser, Event, ListColumn, ListDefinition, ListEntry
from app.services import list_classification

ALLOWED_TYPES = frozenset({"text", "participant", "participants", "event", "number", "date", "choice", "boolean"})
# Kontakt- und vertrauliche Personenangaben (Titel ohne Akzente, klein); dieselbe Erkennung speist den
# Hinweis «Prüfen, ob vertraulich» in der Listenübersicht (services/list_classification.py)
_SENSITIVE_TITLE = list_classification.SENSITIVE_TITLE
_fold = list_classification.fold


def column_allowed(column: ListColumn) -> bool:
    return column.value_type in ALLOWED_TYPES and not _SENSITIVE_TITLE.search(_fold(column.title))


def search(db: Session, ctx: ToolContext, query: str | None, *, offset: int, limit: int,
           words: list[list[str]] | None = None) -> list[ListDefinition]:
    """Aktive Listen; ``query`` als Teil des Namens oder (1.19, QW8) ``words``: je Wort eine Gruppe von
    Schreibweisen (Wortstamm, Synonyme), alle Wörter müssen im Namen stehen («Sponsoren» findet «Sponsoring»)."""
    from sqlalchemy import and_, func, or_

    from app.core.sql_like import escape_like

    statement = select(ListDefinition).where(
        ListDefinition.tenant_id == ctx.tenant_id, ListDefinition.is_active.is_(True), ctx.clearance.allows(ListDefinition),
    )
    if words:
        name = func.hocx_search_fold(ListDefinition.name)
        statement = statement.where(and_(*[
            or_(*[name.like(func.concat("%", func.hocx_search_fold(escape_like(option)), "%"), escape=LIKE_ESCAPE) for option in group])
            for group in words]))
    elif query:
        statement = statement.where(ListDefinition.name.ilike(contains_pattern(query), escape=LIKE_ESCAPE))
    return list(db.scalars(statement.order_by(ListDefinition.name, ListDefinition.id).offset(offset).limit(limit)))


def entry_counts(db: Session, ids: list[int]) -> dict[int, int]:
    from sqlalchemy import func

    if not ids:
        return {}
    return dict(db.execute(select(ListEntry.list_definition_id, func.count()).where(ListEntry.list_definition_id.in_(ids))
                           .group_by(ListEntry.list_definition_id)).all())


@dataclass(frozen=True)
class ListContent:
    definition: ListDefinition
    columns: list[ListColumn]
    hidden_columns: int
    entries: list[ListEntry]
    entry_count: int
    event_titles: dict[int, tuple[str, object]]
    person_ids: set[int]


def get(db: Session, ctx: ToolContext, list_id: uuid.UUID, *, offset: int, limit: int) -> ListContent:
    definition = db.scalar(select(ListDefinition).where(ListDefinition.public_id == list_id, ListDefinition.tenant_id == ctx.tenant_id,
                                                        ListDefinition.is_active.is_(True), ctx.clearance.allows(ListDefinition)))
    if definition is None:
        raise NotFound()
    columns_all = list(db.scalars(select(ListColumn).where(ListColumn.list_definition_id == definition.id)
                                  .order_by(ListColumn.sort_index, ListColumn.id)))
    columns = [column for column in columns_all if column_allowed(column)]
    entries = list(db.scalars(select(ListEntry).where(ListEntry.list_definition_id == definition.id)
                              .order_by(ListEntry.sort_index, ListEntry.id).offset(offset).limit(limit)))
    event_ids: set[int] = set()
    person_ids: set[int] = set()
    for entry in entries:
        for column in columns:
            value = (entry.values_json or {}).get(column.key) or {}
            if column.value_type == "event" and isinstance(value.get("event_id"), int):
                event_ids.add(value["event_id"])
            elif column.value_type == "participant" and isinstance(value.get("participant_id"), int):
                person_ids.add(value["participant_id"])
            elif column.value_type == "participants":
                person_ids.update(pid for pid in (value.get("participant_ids") or []) if isinstance(pid, int))
    events: dict[int, tuple[str, object]] = {}
    statement = event_source._query(ctx) if event_ids else None
    if statement is not None:
        # Termintitel nur, wenn events_list den Termin zeigt (Bereich, Filter, Stufe des Kanals) - sonst
        # verriete die Liste einen vertraulichen oder nicht freigegebenen Titel
        events = {row.id: (row.title, row.event_date) for row in db.execute(
            statement.with_only_columns(Event.id, Event.title, Event.event_date).where(Event.id.in_(event_ids)))}
    # Nur Personen des eigenen Mandanten (Werte könnten fremde IDs tragen: nie auflösen)
    known = set(db.scalars(select(AppUser.id).where(AppUser.id.in_(person_ids), AppUser.tenant_id == ctx.tenant_id))) if person_ids else set()
    count = entry_counts(db, [definition.id]).get(definition.id, 0)
    return ListContent(definition=definition, columns=columns, hidden_columns=len(columns_all) - len(columns), entries=entries,
                       entry_count=count, event_titles=events, person_ids=known)


def person_names(db: Session, ctx: ToolContext, ids: set[int]) -> dict[int, str]:
    """Namen nur ohne Maskierung (Assistent: nie)."""
    if not ids:
        return {}
    rows = db.execute(select(AppUser.id, AppUser.display_name, AppUser.first_name, AppUser.last_name)
                      .where(AppUser.id.in_(ids), AppUser.tenant_id == ctx.tenant_id)).all()
    return {row.id: row.display_name or f"{row.first_name or ''} {row.last_name or ''}".strip() for row in rows}


def source_file(db: Session, ctx: ToolContext, definition: ListDefinition) -> dict | None:
    """Quelldatei der letzten Übernahme aus «Dateien» (1.20, Konzept §14.6): nur, wenn der Assistent die Datei selbst
    lesen dürfte (``files.verify``: Bereich, Stufe, Quelle) - sonst nichts, auch kein Hinweis."""
    from app.claude_access.sources import files as files_source
    from app.models import ImportBatch, StoredFile

    row = db.execute(
        select(StoredFile.public_id, StoredFile.original_name, ImportBatch.created_at)
        .join(StoredFile, StoredFile.id == ImportBatch.source_stored_file_id)
        .where(ImportBatch.tenant_id == ctx.tenant_id, ImportBatch.target == "list", ImportBatch.list_definition_id == definition.id,
               StoredFile.tenant_id == ctx.tenant_id, StoredFile.deleted_at.is_(None))
        .order_by(ImportBatch.created_at.desc())
        .limit(1)
    ).first()
    if row is None or row.public_id not in files_source.verify(db, ctx, [row.public_id]):
        return None
    return {"id": str(row.public_id), "name": row.original_name, "uebernommen_am": row.created_at.date().isoformat()}
