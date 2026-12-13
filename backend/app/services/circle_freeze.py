"""Kreis beim Abschluss einfrieren (hocX 1.16, Paket L2; Konzept 2026-12-12 §1.5, Entscheid 4 a).

Der Kreis sieht keine Entwürfe - gelesen wird erst ab Abschluss. Für Kreise mit **Quelle** (Liste,
Paket L1) gilt darum der Stand beim Abschluss: Wer später in die Gruppe kommt, liest alte Protokolle
nicht; wer umgeteilt wird, behält sie. Rollen und von Hand gesetzte Personen bleiben **lebend** (neue
Vorstandsmitglieder lesen weiter die Akten). Kreise ohne Quelle verhalten sich wie bisher.

Umsetzung ohne Eingriff in die Leseregel (``protocol_read_scope.py``, ``circle_ids_for_user``):

- **Abschluss** (``on_protocol_status``): hocX legt eine eingefrorene Kopie des Kreises an
  (``frozen_from_id``, ``frozen_at``, ``member_hash``) und setzt ``protocol.reading_circle_id``
  darauf. Feste Personen (``circle_member.frozen``) = abgeleitete Mitglieder der Liste plus von Hand
  eingetragene, die die Liste ebenfalls nennt. Die übrigen Zeilen der Kopie (Rollen, von Hand
  gesetzte Personen) spiegeln den Ursprungskreis (``mirror_live_members``).
- **Wiederverwendung:** gleicher Ursprung und gleicher Hash der festen Personen = dieselbe Kopie.
- **Wiedereröffnen:** das Protokoll zeigt zurück auf den Ursprungskreis; eine Kopie ohne weiteres
  Protokoll wird gelöscht. Erneuter Abschluss friert den dann aktuellen Stand ein.
- **Nachträglich zulassen/entfernen** (nur ``reading_circles.manage``, Routen): ändert die festen
  Personen einer Kopie - für alle Protokolle mit diesem Stand - und rechnet den Hash neu.
- Alles idempotent: ein schon eingefrorenes Protokoll bleibt, ein offenes ohne Kopie bleibt.
- Jeder Schritt wird auditiert (``circle.frozen``, ``circle.frozen_released``,
  ``circle.frozen_member_admitted``, ``circle.frozen_member_removed``) - am Ursprungskreis, damit
  der Reiter «Verlauf» die Stände zeigt.

Gleiche «Linie» (Ursprung und seine Kopien) gilt beim Übernehmen von Inhalten aus dem Vorgänger
(``same_lineage``) als derselbe Kreis wie vor L2.

Mandantentrennung: alles über ``tenant_id`` des Protokolls bzw. Kreises; Personen per public_id im
eigenen Mandanten (fremde und unbekannte ergeben dieselbe Antwort).
"""
from __future__ import annotations

import hashlib
import uuid
from collections.abc import Iterable
from datetime import UTC, datetime

from fastapi import HTTPException, status
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.core.security import CurrentUser
from app.models import Circle, CircleMember, Participant, Protocol, Template
from app.services.audit_service import AuditService

audit = AuditService()

FINAL_STATUS = "abgeschlossen"
HASH_VERSION = "v1"


def _now() -> datetime:
    return datetime.now(UTC)


def member_hash(user_ids: Iterable[int]) -> str:
    """Hash der festen Personen (interne IDs, sortiert) - nur innerhalb eines Mandanten verglichen."""
    payload = HASH_VERSION + ":" + ",".join(str(i) for i in sorted(set(int(u) for u in user_ids)))
    return hashlib.sha256(payload.encode()).hexdigest()


def _circle(db: Session, tenant_id: int, circle_id: int | None) -> Circle | None:
    if circle_id is None:
        return None
    return db.scalar(select(Circle).where(Circle.id == circle_id, Circle.tenant_id == tenant_id))


def _frozen_users(db: Session, circle: Circle) -> set[int]:
    return set(db.scalars(select(CircleMember.user_id).where(
        CircleMember.tenant_id == circle.tenant_id, CircleMember.circle_id == circle.id, CircleMember.frozen.is_(True),
    )))


def _public_ids(db: Session, tenant_id: int, ids: Iterable[int]) -> list[str]:
    wanted = sorted(set(ids))
    if not wanted:
        return []
    mapping = dict(db.execute(select(Participant.id, Participant.public_id).where(Participant.tenant_id == tenant_id, Participant.id.in_(wanted))).all())
    return [str(mapping[pid]) for pid in wanted if pid in mapping]


# ── Linie (Ursprung + Kopien) ─────────────────────────────────────────────────────────────────


def lineage_id(db: Session, tenant_id: int, circle_id: int | None) -> int | None:
    """Ursprungskreis einer Kopie, sonst der Kreis selbst (None bleibt None)."""
    if circle_id is None:
        return None
    origin = db.scalar(select(Circle.frozen_from_id).where(Circle.id == circle_id, Circle.tenant_id == tenant_id))
    return int(origin) if origin is not None else circle_id


def same_lineage(db: Session, tenant_id: int, first: int | None, second: int | None) -> bool:
    """Gleicher Lesekreis im Sinn von K2 (vor L2 «dieselbe ID»): Ursprung und seine eingefrorenen
    Stände zählen als ein Kreis. Kein Kreis = nur gleich zu keinem Kreis."""
    if first == second:
        return True
    if first is None or second is None:
        return False
    return lineage_id(db, tenant_id, first) == lineage_id(db, tenant_id, second)


def lineage_ids(db: Session, tenant_id: int, circle_id: int) -> set[int]:
    """Ursprung und alle seine eingefrorenen Stände (für SQL-Filter ``IN``)."""
    root = lineage_id(db, tenant_id, circle_id)
    return {root, *db.scalars(select(Circle.id).where(Circle.tenant_id == tenant_id, Circle.frozen_from_id == root))}


def fines_circle_ids(db: Session, tenant_id: int, circle_id: int) -> set[int]:
    """Kreise, deren Bussen ins PDF eines Protokolls mit diesem Kreis gehören: Ist der Kreis ein
    eingefrorener Stand (abgeschlossenes Protokoll), nur genau dieser - andere Stände derselben Linie
    haben andere feste Leser (Security-Review L2). Sonst (offenes Protokoll) die ganze Linie wie vor L2."""
    origin = db.scalar(select(Circle.frozen_from_id).where(Circle.id == circle_id, Circle.tenant_id == tenant_id))
    return {circle_id} if origin is not None else lineage_ids(db, tenant_id, circle_id)


def is_origin_of(db: Session, tenant_id: int, current_id: int | None, candidate_public_id: uuid.UUID | None) -> bool:
    """Ist ``candidate`` der Ursprungskreis des aktuellen (eingefrorenen) Kreises? Dann ist «Ursprung
    erneut speichern» keine Änderung (kein stilles Neu-Einfrieren auf heute)."""
    if current_id is None or candidate_public_id is None:
        return False
    origin = db.scalar(select(Circle.frozen_from_id).where(Circle.id == current_id, Circle.tenant_id == tenant_id))
    if origin is None:
        return False
    return db.scalar(select(Circle.public_id).where(Circle.id == origin, Circle.tenant_id == tenant_id)) == candidate_public_id


# ── Spiegeln der lebenden Mitglieder ──────────────────────────────────────────────────────────


def _mirror(db: Session, origin: Circle, copy: Circle) -> None:
    """Rollen und von Hand gesetzte Personen des Ursprungs in die Kopie übernehmen (lebend);
    feste Personen der Kopie bleiben unberührt. Ohne Commit."""
    db.query(CircleMember).filter(
        CircleMember.tenant_id == copy.tenant_id, CircleMember.circle_id == copy.id, CircleMember.frozen.is_(False),
    ).delete(synchronize_session=False)
    fixed = _frozen_users(db, copy)
    for member in db.scalars(select(CircleMember).where(
        CircleMember.tenant_id == origin.tenant_id, CircleMember.circle_id == origin.id, CircleMember.source_id.is_(None),
    ).order_by(CircleMember.id)):
        if member.kind == "user" and member.user_id in fixed:
            continue
        db.add(CircleMember(tenant_id=copy.tenant_id, circle_id=copy.id, kind=member.kind, role_id=member.role_id, user_id=member.user_id))
    db.flush()


def mirror_live_members(db: Session, origin: Circle) -> int:
    """Nach einer Änderung der von Hand gesetzten Mitglieder eines Kreises: alle seine eingefrorenen
    Stände nachführen (Entscheid 4 a: Rollen und direkte Einträge bleiben lebend). Ohne Commit.
    Liefert die Zahl der nachgeführten Stände."""
    if origin.frozen_from_id is not None:
        return 0
    copies = list(db.scalars(select(Circle).where(Circle.tenant_id == origin.tenant_id, Circle.frozen_from_id == origin.id).order_by(Circle.id)))
    for copy in copies:
        _mirror(db, origin, copy)
    return len(copies)


# ── Einfrieren / Freigeben ────────────────────────────────────────────────────────────────────


def _fixed_people(db: Session, origin: Circle) -> set[int]:
    """Feste Personen beim Abschluss: abgeleitete Zeilen (Liste) plus von Hand eingetragene, die die
    Liste ebenfalls nennt (der Vorrang von Hand ändert nichts daran, dass sie aus der Liste kommen)."""
    from app.services import circle_source_service

    derived = set(db.scalars(select(CircleMember.user_id).where(
        CircleMember.tenant_id == origin.tenant_id, CircleMember.circle_id == origin.id, CircleMember.source_id.is_not(None),
    )))
    manual = set(db.scalars(select(CircleMember.user_id).where(
        CircleMember.tenant_id == origin.tenant_id, CircleMember.circle_id == origin.id, CircleMember.kind == "user",
        CircleMember.source_id.is_(None),
    )))
    return derived | (manual & circle_source_service.desired_users(db, origin))


def freeze_circle(db: Session, origin: Circle) -> tuple[Circle, bool]:
    """Eingefrorene Kopie für den heutigen Stand: gleiche vorhandene wiederverwenden, sonst anlegen.
    Liefert (Kopie, wiederverwendet). Ohne Commit."""
    people = _fixed_people(db, origin)
    digest = member_hash(people)
    existing = db.scalar(
        select(Circle).where(Circle.tenant_id == origin.tenant_id, Circle.frozen_from_id == origin.id, Circle.member_hash == digest)
        .order_by(Circle.id.desc()).limit(1)
    )
    if existing is not None:
        return existing, True
    copy = Circle(
        tenant_id=origin.tenant_id, name=origin.name, description=origin.description, frozen_from_id=origin.id, frozen_at=_now(),
        member_hash=digest, created_by=None,
    )
    db.add(copy)
    db.flush()
    for user_id in sorted(people):
        db.add(CircleMember(tenant_id=origin.tenant_id, circle_id=copy.id, kind="user", user_id=user_id, frozen=True))
    db.flush()
    _mirror(db, origin, copy)
    return copy, False


def freeze_protocol(db: Session, protocol: Protocol, *, actor: CurrentUser | None = None, actor_user_id: int | None = None) -> Circle | None:
    """Lesekreis eines (gerade) abgeschlossenen Protokolls einfrieren, wenn er eine Quelle hat.
    Idempotent: schon eingefroren, ohne Kreis oder Kreis ohne Quelle -> nichts. Ohne Commit."""
    circle = _circle(db, protocol.tenant_id, protocol.reading_circle_id)
    if circle is None or circle.frozen_from_id is not None or circle.source_id is None:
        return None
    copy, reused = freeze_circle(db, circle)
    protocol.reading_circle_id = copy.id
    db.add(protocol)
    db.flush()
    audit.log(
        db, action="circle.frozen", actor=actor, actor_user_id=actor_user_id, tenant_id=protocol.tenant_id, entity_type="circle",
        entity_id=circle.id, commit=False,
        details={"protocol": str(protocol.public_id), "frozen_circle": str(copy.public_id), "reused": reused,
                 "people": len(_frozen_users(db, copy))},
    )
    return copy


def _drop_if_unused(db: Session, copy: Circle) -> bool:
    used = db.scalar(select(func.count()).select_from(Protocol).where(Protocol.tenant_id == copy.tenant_id, Protocol.reading_circle_id == copy.id))
    used = int(used or 0) + int(db.scalar(
        select(func.count()).select_from(Template).where(Template.tenant_id == copy.tenant_id, Template.default_reading_circle_id == copy.id)
    ) or 0)
    if used:
        return False
    db.delete(copy)  # Mitglieder fallen per Fremdschlüssel (ON DELETE CASCADE) weg
    db.flush()
    return True


def release_protocol(db: Session, protocol: Protocol, *, actor: CurrentUser | None = None, actor_user_id: int | None = None) -> Circle | None:
    """Wiedereröffnen: das Protokoll zeigt zurück auf den Ursprungskreis; die Kopie fällt weg, wenn
    kein anderes Protokoll sie trägt. Idempotent. Ohne Commit. Liefert den Ursprungskreis."""
    copy = _circle(db, protocol.tenant_id, protocol.reading_circle_id)
    if copy is None or copy.frozen_from_id is None:
        return None
    origin = _circle(db, protocol.tenant_id, copy.frozen_from_id)
    protocol.reading_circle_id = copy.frozen_from_id
    db.add(protocol)
    db.flush()
    dropped = _drop_if_unused(db, copy)
    audit.log(
        db, action="circle.frozen_released", actor=actor, actor_user_id=actor_user_id, tenant_id=protocol.tenant_id, entity_type="circle",
        entity_id=copy.frozen_from_id, commit=False,
        details={"protocol": str(protocol.public_id), "frozen_circle": str(copy.public_id), "deleted": dropped},
    )
    return origin


def on_protocol_status(db: Session, protocol: Protocol, previous_status: str, new_status: str, *, actor_user_id: int | None = None) -> None:
    """Haken beim Statuswechsel (``ProtocolService._run_status_transition_hooks``, ohne Commit)."""
    if new_status == FINAL_STATUS and previous_status != FINAL_STATUS:
        freeze_protocol(db, protocol, actor_user_id=actor_user_id)
    elif previous_status == FINAL_STATUS and new_status != FINAL_STATUS:
        release_protocol(db, protocol, actor_user_id=actor_user_id)


def after_assignment(db: Session, actor: CurrentUser, protocol: Protocol, previous_id: int | None) -> None:
    """Lesekreis eines abgeschlossenen Protokolls getauscht (Route verlangt dafür das Kreis-Recht):
    der neue Kreis wird eingefroren, wenn er eine Quelle hat; ein nicht mehr verwendeter alter
    Stand fällt weg. Ohne Commit."""
    if protocol.status != FINAL_STATUS:
        return
    freeze_protocol(db, protocol, actor=actor)
    previous = _circle(db, protocol.tenant_id, previous_id)
    if previous is not None and previous.frozen_from_id is not None and previous.id != protocol.reading_circle_id:
        origin_id = previous.frozen_from_id
        public_id = previous.public_id
        dropped = _drop_if_unused(db, previous)
        audit.log(db, action="circle.frozen_released", actor=actor, tenant_id=protocol.tenant_id, entity_type="circle", entity_id=origin_id,
                  commit=False, details={"protocol": str(protocol.public_id), "frozen_circle": str(public_id), "deleted": dropped})


# ── Nachträglich zulassen / entfernen (nur reading_circles.manage, Routen) ─────────────────────


def _ensure_frozen(circle: Circle) -> None:
    if circle.frozen_from_id is None:
        raise HTTPException(status_code=status.HTTP_409_CONFLICT,
                            detail={"code": "circle_not_frozen", "message": "Nur eingefrorene Stände lassen sich so ändern."})


def _person(db: Session, tenant_id: int, person_id: uuid.UUID) -> Participant:
    person = db.scalar(select(Participant).where(Participant.tenant_id == tenant_id, Participant.public_id == person_id))
    if person is None:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail={"code": "circle_member_unknown", "message": "Unbekannte Person"})
    return person


def _rehash(db: Session, copy: Circle) -> None:
    copy.member_hash = member_hash(_frozen_users(db, copy))
    copy.updated_at = _now()
    db.flush()


def _protocol_count(db: Session, copy: Circle) -> int:
    return int(db.scalar(
        select(func.count()).select_from(Protocol).where(Protocol.tenant_id == copy.tenant_id, Protocol.reading_circle_id == copy.id)
    ) or 0)


def admit_member(db: Session, actor: CurrentUser, copy: Circle, person_id: uuid.UUID) -> Circle:
    """Person nachträglich zum eingefrorenen Stand zulassen (fest). Schon fest: nichts."""
    _ensure_frozen(copy)
    person = _person(db, copy.tenant_id, person_id)
    row = db.scalar(select(CircleMember).where(
        CircleMember.tenant_id == copy.tenant_id, CircleMember.circle_id == copy.id, CircleMember.kind == "user", CircleMember.user_id == person.id,
    ))
    if row is not None and row.frozen:
        return copy
    if row is not None:
        # Lebend gespiegelt (von Hand am Ursprung): jetzt fest, bleibt auch nach Entfernen dort
        row.frozen = True
    else:
        db.add(CircleMember(tenant_id=copy.tenant_id, circle_id=copy.id, kind="user", user_id=person.id, frozen=True))
    db.flush()
    _rehash(db, copy)
    audit.log(db, action="circle.frozen_member_admitted", actor=actor, entity_type="circle", entity_id=copy.frozen_from_id, commit=False,
              details={"frozen_circle": str(copy.public_id), "added": [str(person.public_id)], "protocols": _protocol_count(db, copy)})
    db.commit()
    return copy


def remove_member(db: Session, actor: CurrentUser, copy: Circle, person_id: uuid.UUID) -> Circle:
    """Feste Person aus dem eingefrorenen Stand entfernen. Lebende Einträge (Rollen, von Hand am
    Ursprung) ändert man am Ursprungskreis (409). Nicht Mitglied: nichts."""
    _ensure_frozen(copy)
    person = _person(db, copy.tenant_id, person_id)
    row = db.scalar(select(CircleMember).where(
        CircleMember.tenant_id == copy.tenant_id, CircleMember.circle_id == copy.id, CircleMember.kind == "user", CircleMember.user_id == person.id,
    ))
    if row is None:
        return copy
    live = db.scalar(select(CircleMember.id).where(
        CircleMember.tenant_id == copy.tenant_id, CircleMember.circle_id == copy.frozen_from_id, CircleMember.kind == "user",
        CircleMember.user_id == person.id, CircleMember.source_id.is_(None),
    ).limit(1))
    if not row.frozen or live is not None:
        # Von Hand im Ursprung eingetragen: liest lebend weiter - Entfernen hier hätte keine Wirkung
        raise HTTPException(status_code=status.HTTP_409_CONFLICT,
                            detail={"code": "circle_member_live", "message": "Die Person ist von Hand im Ursprungskreis eingetragen; dort entfernen."})
    db.delete(row)
    db.flush()
    _rehash(db, copy)
    audit.log(db, action="circle.frozen_member_removed", actor=actor, entity_type="circle", entity_id=copy.frozen_from_id, commit=False,
              details={"frozen_circle": str(copy.public_id), "removed": [str(person.public_id)], "protocols": _protocol_count(db, copy)})
    db.commit()
    return copy


def rehash_tenant(db: Session, tenant_id: int) -> int:
    """Nach Import/Klon: Hash aller Stände über die neuen Personen-IDs neu rechnen. Ohne Commit."""
    copies = list(db.scalars(select(Circle).where(Circle.tenant_id == tenant_id, Circle.frozen_from_id.is_not(None))))
    for copy in copies:
        copy.member_hash = member_hash(_frozen_users(db, copy))
    db.flush()
    return len(copies)


# ── Lesen (für die Oberfläche, Paket L3) ──────────────────────────────────────────────────────


def frozen_states(db: Session, origin: Circle) -> list[Circle]:
    """Eingefrorene Stände eines Kreises, neueste zuerst."""
    return list(db.scalars(
        select(Circle).where(Circle.tenant_id == origin.tenant_id, Circle.frozen_from_id == origin.id)
        .order_by(Circle.frozen_at.desc(), Circle.id.desc())
    ))


def protocol_numbers(db: Session, copy: Circle, *, limit: int = 50) -> list[tuple[uuid.UUID, str]]:
    """Protokolle mit diesem Stand (public_id, Nummer) - nur für Kreis-Verwaltende."""
    return [(row.public_id, row.protocol_number) for row in db.execute(
        select(Protocol.public_id, Protocol.protocol_number).where(Protocol.tenant_id == copy.tenant_id, Protocol.reading_circle_id == copy.id)
        .order_by(Protocol.protocol_date.desc(), Protocol.id.desc()).limit(limit)
    )]


def origin_of(db: Session, circle: Circle) -> Circle | None:
    return _circle(db, circle.tenant_id, circle.frozen_from_id) if circle.frozen_from_id is not None else None
