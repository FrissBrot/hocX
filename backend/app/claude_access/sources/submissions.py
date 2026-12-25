"""Abgaben für den Claude-Zugriff (1.10, Plan 2.3/3/5).

Nur einzeln gewählte Aufträge (Pflicht, keine «alle»): die eingereichten Dateien stammen meist von
Aussenstehenden ohne Konto und sind die riskanteste Quelle für Prompt-Injection (Plan 5). Lesbar ist
ein Auftrag, wenn ihn die Person in der App lesen darf (Reichweite von ``submissions.read``,
«nur zugewiesene») und seine Dateien für sie sichtbar sind (``readable_assignment_ids``).

Ausgabe: Auftrag (Titel, Frist), Elemente (Bezeichnung, Zeitfenster, Status, Zeitpunkt) und
Dateiliste (Name, Typ). Keine Verantwortlichen, keine einreichenden Personen, keine Links. Dateien
nur als extrahierter Text (Dokumente) bzw. verkleinertes Bild ohne Metadaten (Fotos).
"""
from __future__ import annotations

import uuid

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.claude_access.context import ToolContext
from app.claude_access.policy import NotFound, register_verifier
from app.models import StoredFile, SubmissionAssignment, SubmissionUpload, SubmissionUploadFile


def _visible_ids(db: Session, user) -> set[int] | None:
    """Aufträge, deren Inhalt die Person lesen darf (None = alle des Mandanten)."""
    from app.services import context_visibility_service
    from app.services import submission_reviewer_service as reviewers

    visible = reviewers.visible_assignment_ids(db, user)
    readable = context_visibility_service.readable_assignment_ids(db, user)
    if visible is None:
        return readable
    if readable is None:
        return visible
    return visible & readable


def _assignments(db: Session, tenant_id: int, user, public_ids: list[uuid.UUID]) -> list[SubmissionAssignment]:
    from app.core.permissions import P

    if not public_ids or not user.can(P.SUBMISSIONS_READ):
        return []
    from sqlalchemy.orm import lazyload

    # Abgabe-Links nicht mitladen (sonst lazy="selectin"): hocx_connector liest submission_assignment_link und die
    # Link-Tokens bewusst nicht, die Werkzeuge brauchen sie nicht.
    rows = list(db.scalars(select(SubmissionAssignment).options(lazyload(SubmissionAssignment.links)).where(
        SubmissionAssignment.public_id.in_(list(dict.fromkeys(public_ids))), SubmissionAssignment.tenant_id == tenant_id,
    )))
    visible = _visible_ids(db, user)
    return [row for row in rows if visible is None or row.id in visible]


def all_readable(db: Session, user, public_ids: list[uuid.UUID]) -> bool:
    """Beim Speichern: jeder gewählte Auftrag gehört zum Mandanten und ist lesbar (sonst dieselbe
    Meldung wie ein unbekannter - kein Orakel)."""
    unique = set(public_ids)
    return {row.public_id for row in _assignments(db, user.current_tenant_id, user, list(unique))} == unique


def selected(db: Session, principal: ToolContext) -> list[SubmissionAssignment]:
    filters = principal.filters("submissions")
    if filters is None or principal.area_denial("submissions") is not None:
        return []
    clearance = principal.clearance
    rows = [row for row in _assignments(db, principal.tenant_id, principal.user, list(filters.assignment_ids))
            if clearance.can_see_object(row)]  # Harte Grenze K4: Aufträge höchstens «intern»
    return sorted(rows, key=lambda row: (row.title or "").lower())


def verify(db: Session, principal: ToolContext, ids: list[uuid.UUID]) -> set[uuid.UUID]:
    """Nachprüfung: Aufträge der Verbindung und Dateien darin (beide Arten von IDs)."""
    if not ids:
        return set()
    assignments = selected(db, principal)
    allowed = {row.public_id for row in assignments}
    rest = [value for value in ids if value not in allowed]
    if rest and assignments:
        allowed |= set(db.scalars(
            select(StoredFile.public_id)
            .join(SubmissionUploadFile, SubmissionUploadFile.stored_file_id == StoredFile.id)
            .join(SubmissionUpload, SubmissionUpload.id == SubmissionUploadFile.upload_id)
            .where(StoredFile.public_id.in_(rest), StoredFile.tenant_id == principal.tenant_id, principal.clearance.allows(StoredFile),
                   SubmissionUpload.assignment_id.in_([row.id for row in assignments]), SubmissionUploadFile.delete_comment.is_(None),
                   SubmissionUploadFile.withdrawn_at.is_(None))
        ))
    return allowed & set(ids)


register_verifier("submissions", verify)


def new_file_counts_24h(db: Session, principal: ToolContext, assignments) -> dict[int, int]:
    """Meldung bei neuen Abgaben (1.19 D4): neue Dateien der letzten 24 Stunden je Abgabe, nur bis zur
    Freigabestufe der Verbindung und ohne gelöschte/zurückgezogene (wie ``verify``). Nur Zahlen."""
    from datetime import UTC, datetime, timedelta

    from app.notifications.submissions import new_file_counts

    return new_file_counts(
        db, [row.id for row in assignments], since=datetime.now(UTC) - timedelta(hours=24), file_filter=principal.clearance.allows(StoredFile),
    )


def get_assignment(db: Session, principal: ToolContext, assignment_id: uuid.UUID) -> SubmissionAssignment:
    row = next((item for item in selected(db, principal) if item.public_id == assignment_id), None)
    if row is None:
        raise NotFound()
    return row


def elements(db: Session, assignment: SubmissionAssignment) -> list:
    from app.services.submission_service import SubmissionService

    return SubmissionService().get_assignment_elements(db, assignment)


def get_file(db: Session, principal: ToolContext, file_id: uuid.UUID) -> StoredFile:
    if file_id not in verify(db, principal, [file_id]):
        raise NotFound()
    stored_file = db.scalar(select(StoredFile).where(StoredFile.public_id == file_id, StoredFile.tenant_id == principal.tenant_id))
    if stored_file is None or stored_file.scan_status != "clean":
        raise NotFound()
    return stored_file


def count(db: Session, principal: ToolContext) -> int:
    return len(selected(db, principal))


def scope_for_sources(db: Session, principal: ToolContext, sources: tuple[str, ...]) -> tuple[tuple[str, ...], tuple[int, ...] | None]:
    """Quelle «Abgabebox» in den Bereichen Fotos und Dateien (Security-Review 1.10, M2): nur, wenn
    der Bereich Abgaben für diese Verbindung gerade abrufbar ist, und nur aus den dort einzeln
    gewählten Aufträgen - sonst umginge ein Datei-/Fotofilter die Einzelwahl und die Obergrenze.
    Liefert (Quellen, interne Auftrags-IDs bzw. None ohne Abgabe-Quelle)."""
    if "submission_upload" not in sources:
        return sources, None
    ids = tuple(sorted(row.id for row in selected(db, principal)))
    if not ids:
        return tuple(source for source in sources if source != "submission_upload"), None
    return sources, ids


def labels_are_people(db, assignment) -> bool:
    """Liste mit Personen als Bezeichnung (Spaltentyp participant/participants): dann wäre die
    Elementliste eine Personenliste («wer hat abgegeben») - die gibt der Connector nie heraus,
    unabhängig von der Namensmaskierung (Security-Review 1.10-Integration)."""
    if assignment.source_type != "list" or not assignment.list_definition_id:
        return False
    from app.models import ListDefinition  # noqa: PLC0415 - nur hier gebraucht
    from app.services import list_columns

    definition = db.get(ListDefinition, assignment.list_definition_id)
    column = list_columns.label_column(definition) if definition is not None else None
    return column is not None and column.value_type in list_columns.PARTICIPANT_TYPES
