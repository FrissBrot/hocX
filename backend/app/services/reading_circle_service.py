"""Kreise / Lesekreise (hocX 1.15, Paket K2).

Ein Kreis ist eine benannte Gruppe aus Rollen und Personen eines Mandanten (Tabellen ``circle``,
``circle_member``, Migration 1070). Verwendung «lesen»: Standard der Sitzungsvorlage
(``template.default_reading_circle_id``, übernimmt ein neues Protokoll per Trigger) und Lesekreis des
Protokolls (``protocol.reading_circle_id``). Wirkung: ``services/protocol_read_scope.py``.

Regeln:
- Alles nur im eigenen Mandanten: Kreise, Rollen und Personen werden per public_id mit ``tenant_id``
  aufgelöst; fremde und unbekannte IDs ergeben dieselbe Antwort (kein Existenz-Orakel). Die
  zusammengesetzten Fremdschlüssel der Datenbank halten dasselbe zusätzlich fest.
- Ein verwendeter Kreis lässt sich nicht löschen (409), nur archivieren: Löschen setzte Protokolle
  stillschweigend auf die (weitere) bisherige Regel zurück. Archivierte Kreise wirken weiter, sind
  aber nicht mehr neu wählbar.
- Jede Änderung wird auditiert (``circle.*``, ``protocol.reading_circle_changed``,
  ``template.reading_circle_changed``).
- 1.16 (L1): Mitglieder können zusätzlich aus einer Liste stammen (``services/circle_source_service.py``);
  hier werden nur die von Hand gesetzten ersetzt, abgeleitete Zeilen pflegt der Abgleich. Ein von
  Hand gesetzter Eintrag hat Vorrang. Kreise einer Gruppenliste heissen wie ihr Eintrag (Umbenennen
  dort) und lassen sich nur archivieren. Eingefrorene Kreise (L2, ``services/circle_freeze.py``) sind
  nicht neu wählbar, tragen den Namen ihres Ursprungs und zählen bei der Namensprüfung nicht.
"""
from __future__ import annotations

import uuid
from collections.abc import Iterable
from datetime import UTC, datetime

from fastapi import HTTPException, status
from sqlalchemy import func, select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from app.core.permissions import P
from app.core.security import CurrentUser
from app.models import Circle, CircleMember, ListEntry, Participant, Protocol, Template, TenantRole
from app.models.entities import CircleSource
from app.schemas.reading_circle import CircleMemberRead, CircleMemberRef, CircleRead
from app.services import role_service
from app.services.audit_service import AuditService

audit = AuditService()

_READ_PERMISSIONS = frozenset({str(P.MEETINGS_READ)})


def _not_found() -> HTTPException:
    return HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail={"code": "circle_not_found", "message": "Kreis nicht gefunden"})


def get_circle(db: Session, tenant_id: int, circle_id: uuid.UUID) -> Circle:
    circle = db.scalar(select(Circle).where(Circle.public_id == circle_id, Circle.tenant_id == tenant_id))
    if circle is None:
        raise _not_found()
    return circle


def resolve_assignable(db: Session, tenant_id: int, circle_id: uuid.UUID | None, *, current: int | None) -> int | None:
    """Kreis für eine Zuordnung (Protokoll/Vorlage): eigener Mandant; archivierte nur, wenn sie schon
    zugeordnet sind (unverändert speichern bleibt möglich)."""
    if circle_id is None:
        return None
    circle = get_circle(db, tenant_id, circle_id)
    if circle.frozen_from_id is not None and circle.id != current:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail={"code": "circle_frozen", "message": "Eingefrorene Kreise lassen sich nicht neu zuordnen."},
        )
    if circle.archived_at is not None and circle.id != current:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail={"code": "circle_archived", "message": "Archivierte Kreise lassen sich nicht neu zuordnen."},
        )
    return circle.id


def _resolve_members(db: Session, tenant_id: int, refs: Iterable[CircleMemberRef]) -> tuple[list[int], list[int]]:
    """Rollen- und Personen-IDs aus public_ids - nur des eigenen Mandanten, sonst 400 (gleiche
    Antwort für fremde und unbekannte IDs)."""
    role_refs = list(dict.fromkeys(ref.id for ref in refs if ref.kind == "role"))
    user_refs = list(dict.fromkeys(ref.id for ref in refs if ref.kind == "user"))
    role_ids = [role.id for role in role_service.resolve_roles(db, tenant_id, role_refs)]
    user_ids: list[int] = []
    if user_refs:
        user_ids = list(db.scalars(select(Participant.id).where(Participant.tenant_id == tenant_id, Participant.public_id.in_(user_refs))))
        if len(user_ids) != len(user_refs):
            raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail={"code": "circle_member_unknown", "message": "Unbekannte Person"})
    return role_ids, user_ids


def _replace_members(db: Session, circle: Circle, role_ids: list[int], user_ids: list[int]) -> None:
    """Ersetzt die von Hand gesetzten Mitglieder. Abgeleitete Zeilen (Quelle) bleiben, ausser für
    Personen, die jetzt von Hand gesetzt sind (Vorrang); fehlende ergänzt danach der Abgleich."""
    db.query(CircleMember).filter(
        CircleMember.circle_id == circle.id, CircleMember.tenant_id == circle.tenant_id, CircleMember.source_id.is_(None)
    ).delete(synchronize_session=False)
    if user_ids:
        db.query(CircleMember).filter(
            CircleMember.circle_id == circle.id, CircleMember.tenant_id == circle.tenant_id, CircleMember.source_id.is_not(None),
            CircleMember.user_id.in_(user_ids),
        ).delete(synchronize_session=False)
    for role_id in role_ids:
        db.add(CircleMember(tenant_id=circle.tenant_id, circle_id=circle.id, kind="role", role_id=role_id))
    for user_id in user_ids:
        db.add(CircleMember(tenant_id=circle.tenant_id, circle_id=circle.id, kind="user", user_id=user_id))
    db.flush()


def _conflict_name() -> HTTPException:
    return HTTPException(status_code=status.HTTP_409_CONFLICT, detail={"code": "circle_name_taken", "message": "Ein Kreis mit diesem Namen besteht bereits."})


def _ensure_unique_name(db: Session, tenant_id: int, name: str, *, excluding_id: int | None = None) -> None:
    """Vorabprüfung (wie uq_circle_tenant_name: ohne Gross-/Kleinschreibung); die Datenbank fängt
    gleichzeitige Anlagen zusätzlich ab."""
    statement = select(Circle.id).where(
        Circle.tenant_id == tenant_id, Circle.frozen_from_id.is_(None), func.lower(func.btrim(Circle.name)) == name.strip().lower()
    )
    if excluding_id is not None:
        statement = statement.where(Circle.id != excluding_id)
    if db.scalar(statement.limit(1)) is not None:
        raise _conflict_name()


def list_circles(db: Session, tenant_id: int, *, include_archived: bool = True, include_frozen: bool = False) -> list[CircleRead]:
    statement = select(Circle).where(Circle.tenant_id == tenant_id)
    if not include_frozen:
        statement = statement.where(Circle.frozen_from_id.is_(None))
    if not include_archived:
        statement = statement.where(Circle.archived_at.is_(None))
    circles = list(db.scalars(statement.order_by(func.lower(Circle.name), Circle.id)))
    return _reads(db, tenant_id, circles)


def read_circle(db: Session, circle: Circle) -> CircleRead:
    return _reads(db, circle.tenant_id, [circle])[0]


def _reads(db: Session, tenant_id: int, circles: list[Circle]) -> list[CircleRead]:
    if not circles:
        return []
    ids = [circle.id for circle in circles]
    members = list(db.scalars(select(CircleMember).where(CircleMember.tenant_id == tenant_id, CircleMember.circle_id.in_(ids)).order_by(CircleMember.id)))
    role_ids = {m.role_id for m in members if m.role_id is not None}
    user_ids = {m.user_id for m in members if m.user_id is not None}
    roles = {row.id: row for row in db.scalars(select(TenantRole).where(TenantRole.tenant_id == tenant_id, TenantRole.id.in_(role_ids)))} if role_ids else {}
    people = {row.id: row for row in db.scalars(select(Participant).where(Participant.tenant_id == tenant_id, Participant.id.in_(user_ids)))} if user_ids else {}
    role_perms = role_service.role_permissions(db, role_ids)
    user_roles = role_service.roles_by_user(db, user_ids) if user_ids else {}
    user_role_perms = role_service.role_permissions(db, {r.id for rs in user_roles.values() for r in rs})
    protocol_counts = dict(db.execute(
        select(Protocol.reading_circle_id, func.count()).where(Protocol.tenant_id == tenant_id, Protocol.reading_circle_id.in_(ids)).group_by(Protocol.reading_circle_id)
    ).all())
    template_counts = dict(db.execute(
        select(Template.default_reading_circle_id, func.count())
        .where(Template.tenant_id == tenant_id, Template.default_reading_circle_id.in_(ids))
        .group_by(Template.default_reading_circle_id)
    ).all())
    from app.services import circle_source_service

    sources = circle_source_service.sources_by_id(db, tenant_id, {circle.source_id for circle in circles})
    entry_ids = {circle.source_entry_id for circle in circles if circle.source_entry_id is not None}
    entry_public = dict(db.execute(select(ListEntry.id, ListEntry.public_id).where(ListEntry.id.in_(entry_ids))).all()) if entry_ids else {}
    frozen_ids = {circle.frozen_from_id for circle in circles if circle.frozen_from_id is not None}
    frozen_public = dict(db.execute(
        select(Circle.id, Circle.public_id).where(Circle.tenant_id == tenant_id, Circle.id.in_(frozen_ids))
    ).all()) if frozen_ids else {}
    by_circle: dict[int, list[CircleMemberRead]] = {circle_id: [] for circle_id in ids}
    for member in members:
        if member.kind == "role" and member.role_id in roles:
            role = roles[member.role_id]
            by_circle[member.circle_id].append(CircleMemberRead(
                kind="role", id=role.public_id, label=role.name, system_key=role.system_key,
                lacks_read=not (_READ_PERMISSIONS & role_perms.get(role.id, frozenset())),
            ))
        elif member.kind == "user" and member.user_id in people:
            person = people[member.user_id]
            perms = frozenset().union(*(user_role_perms.get(r.id, frozenset()) for r in user_roles.get(person.id, [])))
            by_circle[member.circle_id].append(CircleMemberRead(
                kind="user", id=person.public_id, label=person.display_name, lacks_read=not (_READ_PERMISSIONS & perms),
                from_source=member.source_id is not None, lacks_login=not person.login_enabled, frozen=bool(member.frozen),
            ))
    return [
        CircleRead(
            id=circle.public_id, name=circle.name, description=circle.description, archived=circle.archived_at is not None,
            members=by_circle[circle.id], protocol_count=int(protocol_counts.get(circle.id, 0)), template_count=int(template_counts.get(circle.id, 0)),
            source=sources.get(circle.source_id) if circle.source_id is not None else None,
            source_entry_id=entry_public.get(circle.source_entry_id) if circle.source_entry_id is not None else None,
            frozen=circle.frozen_from_id is not None, frozen_at=circle.frozen_at,
            frozen_from_id=frozen_public.get(circle.frozen_from_id) if circle.frozen_from_id is not None else None,
        )
        for circle in circles
    ]


def member_options(db: Session, tenant_id: int) -> dict:
    """Rollen und aktive Personen des eigenen Mandanten (nur Namen) für die Mitgliederauswahl - wer
    Kreise verwaltet, braucht dafür weder «Benutzer & Rollen verwalten» noch die Personenliste."""
    roles = db.scalars(select(TenantRole).where(TenantRole.tenant_id == tenant_id).order_by(TenantRole.id))
    people = db.scalars(
        select(Participant).where(Participant.tenant_id == tenant_id, Participant.is_active.is_(True)).order_by(func.lower(Participant.display_name))
    )
    return {
        "roles": [{"id": role.public_id, "name": role.name, "system_key": role.system_key} for role in roles],
        "people": [{"id": person.public_id, "display_name": person.display_name} for person in people],
    }


def create_circle(db: Session, actor: CurrentUser, *, name: str, description: str | None, members: list[CircleMemberRef]) -> Circle:
    tenant_id = actor.current_tenant_id
    _ensure_unique_name(db, tenant_id, name)
    role_ids, user_ids = _resolve_members(db, tenant_id, members)
    circle = Circle(tenant_id=tenant_id, name=name, description=(description or "").strip() or None, created_by=actor.user_id)
    db.add(circle)
    try:
        db.flush()
    except IntegrityError as exc:
        # Gleichzeitige Anlage mit demselben Namen (uq_circle_tenant_name)
        db.rollback()
        raise _conflict_name() from exc
    _replace_members(db, circle, role_ids, user_ids)
    audit.log(db, action="circle.created", actor=actor, entity_type="circle", entity_id=circle.id,
              details={"roles": len(role_ids), "people": len(user_ids)})
    db.commit()
    return circle


def update_circle(db: Session, actor: CurrentUser, circle: Circle, *, fields: set[str], name: str | None, description: str | None,
                  archived: bool | None) -> Circle:
    changes: dict[str, object] = {}
    if "name" in fields and name is not None and name != circle.name:
        if circle.source_entry_id is not None or circle.source_key is not None:
            # Kreis einer Gruppenliste: der Name kommt aus dem Eintrag (der Abgleich setzte ihn zurück)
            raise HTTPException(
                status_code=status.HTTP_409_CONFLICT,
                detail={"code": "circle_name_from_list", "message": "Der Name kommt aus der Gruppenliste; dort umbenennen."},
            )
        _ensure_unique_name(db, circle.tenant_id, name, excluding_id=circle.id)
        circle.name = name
        changes["name"] = True
    if "description" in fields:
        cleaned = (description or "").strip() or None
        if cleaned != circle.description:
            circle.description = cleaned
            changes["description"] = True
    if "archived" in fields and archived is not None and archived != (circle.archived_at is not None):
        circle.archived_at = datetime.now(UTC) if archived else None
        changes["archived"] = archived
    if not changes:
        return circle
    circle.updated_at = datetime.now(UTC)
    try:
        db.flush()
    except IntegrityError as exc:
        db.rollback()
        raise _conflict_name() from exc
    audit.log(db, action="circle.updated", actor=actor, entity_type="circle", entity_id=circle.id, details=changes)
    db.commit()
    return circle


def replace_members(db: Session, actor: CurrentUser, circle: Circle, members: list[CircleMemberRef]) -> Circle:
    _ensure_not_frozen(circle)
    role_ids, user_ids = _resolve_members(db, circle.tenant_id, members)
    _replace_members(db, circle, role_ids, user_ids)
    circle.updated_at = datetime.now(UTC)
    # Anwesenheit pro Termin (1.16): kommende Termine mit diesem Einladungskreis nachführen
    from app.services import event_attendance_service
    from app.services.event_service import swiss_today

    event_attendance_service.sync_events(
        db, event_attendance_service.open_events_for_circle(db, circle.tenant_id, circle.id, today=swiss_today()),
    )
    audit.log(db, action="circle.members_replaced", actor=actor, entity_type="circle", entity_id=circle.id,
              details={"roles": len(role_ids), "people": len(user_ids)}, commit=False)
    from app.services import circle_source_service

    circle_source_service.sync_circle(db, circle, actor=actor, reason="members_replaced")
    # Rollen und von Hand gesetzte Personen bleiben in eingefrorenen Ständen lebend (1.16, L2)
    from app.services import circle_freeze

    circle_freeze.mirror_live_members(db, circle)
    db.commit()
    return circle


def _ensure_not_frozen(circle: Circle) -> None:
    if circle.frozen_from_id is not None:
        # Eingefrorene Stände ändert nur Paket L2 («nachträglich zulassen/entfernen», auditiert)
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail={"code": "circle_frozen", "message": "Eingefrorene Kreise lassen sich hier nicht ändern."},
        )


def delete_circle(db: Session, actor: CurrentUser, circle: Circle) -> None:
    in_use = db.scalar(select(func.count()).select_from(Protocol).where(Protocol.tenant_id == circle.tenant_id, Protocol.reading_circle_id == circle.id))
    in_use = int(in_use or 0) + int(db.scalar(
        select(func.count()).select_from(Template).where(Template.tenant_id == circle.tenant_id, Template.default_reading_circle_id == circle.id)
    ) or 0)
    in_use += int(db.scalar(
        select(func.count()).select_from(Circle).where(Circle.tenant_id == circle.tenant_id, Circle.frozen_from_id == circle.id)
    ) or 0)
    # Projekte (1.19 P1): ein Projekt mit Kreis würde ohne ihn für alle sichtbar - also «in Gebrauch»
    from app.models.project_entities import Project

    in_use += int(db.scalar(
        select(func.count()).select_from(Project).where(Project.tenant_id == circle.tenant_id, Project.circle_id == circle.id)
    ) or 0)
    if in_use:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail={"code": "circle_in_use", "message": "Der Kreis wird verwendet und kann nur archiviert werden."},
        )
    source = None
    if circle.source_id is not None:
        source = db.scalar(select(CircleSource).where(CircleSource.id == circle.source_id, CircleSource.tenant_id == circle.tenant_id))
        if source is not None and source.kind != "list_column":
            # Kreis einer Gruppenliste: entstünde beim nächsten Abgleich neu - archivieren oder Satz lösen
            raise HTTPException(
                status_code=status.HTTP_409_CONFLICT,
                detail={"code": "circle_from_set", "message": "Kreise einer Gruppenliste lassen sich nur archivieren."},
            )
    audit.log(db, action="circle.deleted", actor=actor, entity_type="circle", entity_id=circle.id, commit=False)
    db.delete(circle)
    db.flush()
    if source is not None:
        # Personenspalte gehört nur zu diesem Kreis: Quelle mit entfernen
        db.delete(source)
    db.commit()


def set_protocol_circle(db: Session, actor: CurrentUser, protocol: Protocol, circle_id: uuid.UUID | None) -> Protocol:
    from app.services import circle_freeze

    if circle_freeze.is_origin_of(db, protocol.tenant_id, protocol.reading_circle_id, circle_id):
        # Eingefrorener Stand: den Ursprung erneut wählen ändert nichts (kein Neu-Einfrieren auf heute)
        return protocol
    new_id = resolve_assignable(db, protocol.tenant_id, circle_id, current=protocol.reading_circle_id)
    if new_id == protocol.reading_circle_id:
        return protocol
    previous = protocol.reading_circle_id
    protocol.reading_circle_id = new_id
    db.flush()
    audit.log(db, action="protocol.reading_circle_changed", actor=actor, entity_type="protocol", entity_id=protocol.id,
              details={"from_circle": previous, "to_circle": new_id, "status": protocol.status}, commit=False)
    # Abgeschlossenes Protokoll: Kreis mit Liste sofort einfrieren, alten Stand ggf. entfernen (1.16, L2)
    circle_freeze.after_assignment(db, actor, protocol, previous)
    db.commit()
    return protocol


def set_template_circle(db: Session, actor: CurrentUser, template: Template, circle_id: uuid.UUID | None) -> Template:
    new_id = resolve_assignable(db, template.tenant_id, circle_id, current=template.default_reading_circle_id)
    if new_id == template.default_reading_circle_id:
        return template
    previous = template.default_reading_circle_id
    template.default_reading_circle_id = new_id
    db.flush()
    audit.log(db, action="template.reading_circle_changed", actor=actor, entity_type="template", entity_id=template.id,
              details={"from_circle": previous, "to_circle": new_id})
    db.commit()
    return template
