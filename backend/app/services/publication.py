"""Veröffentlichen und Zurückziehen - eine Regel für alle Inhaltsarten (hocX 1.16, Paket K9).

``published_at``/``published_by`` (Migration 1250, ``models.PublicationMixin``) sind der bewusste
Schritt «veröffentlichen» und zugleich die ganze Schnittstelle für ein späteres hocX CMS: der
Kanal ``public`` (``content_access.Clearance.public``) zeigt nur Objekte mit wirksamer Stufe
«öffentlich» (0) UND ``published_at``; Dateien zusätzlich nur, wenn jeder Zusammenhang öffentlich
ist (``content_access.public_stored_file_clause``). Eine Website- oder CMS-Oberfläche gibt es noch
nicht; das CMS liest später ausschliesslich über diesen Kanal und wird als
``public_links.Provider`` mit Kanal ``public`` registriert (``public_links.register`` verlangt dafür
den Prüfpunkt ``content_access:public_stored_file_clause`` bzw. ``Clearance.allows``).

Arten: Protokoll, Termin, Datei/Bild, Album, Abgabe-Auftrag. Nicht: Sitzungsvorlage (Standardstufe,
eine Einstellung) und Dokument-Export (veröffentlicht wird seine Datei).

**Veröffentlichen** (``publish``), in dieser Reihenfolge:

1. **Recht:** das Bearbeiten-Recht der Art (prüft die Route wie beim Ändern der Stufe) UND
   ``sharing.public`` (Inhalte ohne Anmeldung zugänglich machen); Objekt lesbar und gesperrt.
2. **Stufe:** Veröffentlichen setzt die gewählte Stufe auf «öffentlich». Liegt sie darüber, ist das
   ein Herabstufen nach der einen Regel (``classification_change.ensure_lowering_allowed``:
   Begründung, Sitzung mit MFA-Nachweis, Step-up). Schon «öffentlich»: Sitzung mit MFA-Nachweis und
   Step-up (Plan F7: Veröffentlichen ist eine Step-up-Aktion).
3. **Inhalt:** eine Mindeststufe aus dem Inhalt über «öffentlich» verhindert es (409
   ``publication_blocked_by_content``) - bei offenen Protokollen auch der Inhalt selbst (Bussen,
   Personaldaten, nicht öffentliche Bilder); ein abgeschlossenes Protokoll behält seine Stufe
   (Vermerk im PDF, 409 ``classification_protocol_final``); eine Datei mit nicht öffentlichem
   Zusammenhang (Protokoll, Export, Abgabe-Auftrag) und ein Abgabe-Album eines nicht öffentlichen
   Auftrags ebenso (409 ``publication_follows_context``). Der Kanal ``public`` zeigt Protokolle
   ohnehin erst abgeschlossen; beim Abschluss setzt die Mindeststufe aus dem Inhalt, und der
   Trigger zieht zurück, wenn sie über «öffentlich» liegt.
4. **Audit** ``<art>.published`` mit vorheriger Stufe (und Begründung beim Senken).

**Zurückziehen** (``withdraw``): Bearbeiten-Recht der Art genügt (weniger Sichtbarkeit), leert
``published_at``/``published_by``, Audit ``<art>.unpublished``. Die Stufe bleibt «öffentlich»; ein
erneutes Veröffentlichen ist wieder ein bewusster Schritt. Hochstufen zieht immer zurück (Trigger
``hocx_publication_guard``, auch über die Mindeststufe aus dem Inhalt) - ohne eigenen Audit-Eintrag,
das Hochstufen selbst steht im Audit.

Ein Ereignis «zurückgezogen» für das CMS kommt mit der geplanten Outbox (1.20).
"""
from __future__ import annotations

from dataclasses import dataclass
from datetime import UTC, datetime
from typing import Any

from fastapi import HTTPException, status
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.core.permissions import P
from app.core.security import CurrentUser, require_permission
from app.services import classification_change, content_access
from app.services.audit_service import AuditService

# Art -> entity_type im Audit
KINDS: dict[str, str] = {
    "protocol": "protocol",
    "event": "event",
    "file": "stored_file",
    "album": "photo_album",
    "submission_assignment": "submission_assignment",
}

audit = AuditService()


@dataclass(frozen=True)
class PublicationState:
    published: bool
    published_at: datetime | None
    classification: int


def state(obj: Any) -> PublicationState:
    return PublicationState(
        published=obj.published_at is not None,
        published_at=obj.published_at,
        classification=content_access.effective_level(obj.classification, obj.classification_min),
    )


def _conflict(code: str) -> HTTPException:
    return HTTPException(status_code=status.HTTP_409_CONFLICT, detail={"code": code, "message": code})


def _ensure_step_up(user: CurrentUser, *, kind: str, lowering: bool, reason: str | None) -> str | None:
    from app.auth_security.step_up import MFA, require_recent_auth

    action = f"{kind}.publish"
    if lowering:
        return classification_change.ensure_lowering_allowed(user, action=action, reason=reason)
    if not user.mfa_verified:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail={"code": "classification_mfa_required", "message": "Veröffentlichen nur mit zweitem Faktor"},
        )
    require_recent_auth(user, kind=MFA, action=action)
    return None


def _ensure_publishable(db: Session, obj: Any) -> None:
    from app.models.entities import PhotoAlbum, Protocol, SubmissionAssignment
    from app.services import protocol_classification

    if int(obj.classification_min) > content_access.PUBLIC:
        raise _conflict("publication_blocked_by_content")
    if isinstance(obj, Protocol):
        if obj.status == protocol_classification.FINAL_PROTOCOL_STATUS and int(obj.classification) != content_access.PUBLIC:
            raise _conflict("classification_protocol_final")
        # Offene Protokolle haben noch keine Mindeststufe (die setzt erst der Abschluss): den Inhalt
        # jetzt prüfen - Bussen/Personaldaten ohne Ausnahme der Organisation (öffentlich ist nie
        # eine Ausnahme), jedes Bild muss selbst «öffentlich» sein
        reasons = protocol_classification.content_reasons(db, obj.id)
        if protocol_classification.content_level(reasons) > content_access.PUBLIC:
            raise _conflict("publication_blocked_by_content")
        if protocol_classification.image_level(db, obj.id) > content_access.PUBLIC:
            raise _conflict("publication_blocked_by_content")
    if isinstance(obj, PhotoAlbum) and obj.submission_assignment_id is not None:
        # Automatisches Abgabe-Album: folgt der Stufe seines Auftrags
        assignment = db.get(SubmissionAssignment, obj.submission_assignment_id)
        if assignment is None or content_access.effective_level(assignment.classification, assignment.classification_min) > content_access.PUBLIC:
            raise _conflict("publication_follows_context")


def _file_targets(db: Session, files: list[Any]) -> list[Any]:
    """Dateien plus Begleitdateien (Clip eines Live Photos, Fassungen desselben Ablage-Dokuments):
    sie tragen dieselbe Stufe und werden gemeinsam veröffentlicht bzw. zurückgezogen."""
    from app.models import StoredFile
    from app.services.file_classification import companions

    if not files:
        return []
    extra = companions(db, [stored.id for stored in files])
    if not extra:
        return list(files)
    tenant_id = files[0].tenant_id
    rows = list(db.scalars(
        select(StoredFile).where(StoredFile.id.in_(extra), StoredFile.tenant_id == tenant_id)
        .order_by(StoredFile.id).with_for_update().execution_options(populate_existing=True)
    ))
    return [*files, *rows]


def _ensure_files_public_in_every_context(db: Session, files: list[Any]) -> None:
    from app.models import StoredFile

    ids = [stored.id for stored in files]
    public = set(db.scalars(select(StoredFile.id).where(
        StoredFile.id.in_(ids), content_access.stored_file_within(content_access.PUBLIC, include_own=False),
    )))
    if public != set(ids):
        raise _conflict("publication_follows_context")


def publish(db: Session, user: CurrentUser, kind: str, objects: list[Any], *, reason: str | None) -> list[Any]:
    """Objekte einer Art veröffentlichen (ohne Commit; Lesbarkeit, Sperre und das Bearbeiten-Recht
    der Art prüft die Route vorher). Liefert die geänderten Objekte."""
    if kind not in KINDS:
        raise ValueError(f"unbekannte Art {kind!r}")
    require_permission(user, P.SHARING_PUBLIC)
    if kind == "file":
        objects = _file_targets(db, objects)
    for obj in objects:
        _ensure_publishable(db, obj)
    if kind == "file":
        # Vor jeder Änderung: jeder Zusammenhang (Protokoll, Export, Abgabe-Auftrag) öffentlich
        _ensure_files_public_in_every_context(db, objects)
    before = {obj.id: int(obj.classification) for obj in objects}
    lowering = any(level > content_access.PUBLIC for level in before.values())
    cleaned = _ensure_step_up(user, kind=kind, lowering=lowering, reason=reason)
    now = datetime.now(UTC)
    changed = []
    for obj in objects:
        if obj.published_at is not None and before[obj.id] == content_access.PUBLIC:
            continue
        obj.classification = content_access.PUBLIC
        obj.published_at = now
        obj.published_by = user.user_id
        db.add(obj)
        changed.append(obj)
    db.flush()
    for obj in changed:
        details: dict[str, Any] = {"from": before[obj.id], "to": content_access.PUBLIC}
        if before[obj.id] > content_access.PUBLIC:
            details["reason"] = cleaned
        audit.log(db, action=f"{kind}.published", actor=user, entity_type=KINDS[kind], entity_id=_audit_id(obj),
                  details={**details, **_audit_ref(obj)}, commit=False)
    return changed


def withdraw(db: Session, user: CurrentUser, kind: str, objects: list[Any]) -> list[Any]:
    """Veröffentlichung zurückziehen (ohne Commit; Lesbarkeit und Bearbeiten-Recht prüft die
    Route). Die Stufe bleibt; nur ``published_at``/``published_by`` werden geleert."""
    if kind not in KINDS:
        raise ValueError(f"unbekannte Art {kind!r}")
    if kind == "file":
        objects = _file_targets(db, objects)
    changed = []
    for obj in objects:
        if obj.published_at is None:
            continue
        obj.published_at = None
        obj.published_by = None
        db.add(obj)
        changed.append(obj)
    db.flush()
    for obj in changed:
        audit.log(db, action=f"{kind}.unpublished", actor=user, entity_type=KINDS[kind], entity_id=_audit_id(obj),
                  details=_audit_ref(obj), commit=False)
    return changed


def _audit_id(obj: Any) -> int | None:
    # photo_album hat eine UUID als Primärschlüssel (Audit-Spalte entity_id ist bigint)
    return obj.id if isinstance(obj.id, int) else None


def _audit_ref(obj: Any) -> dict[str, str]:
    public_id = getattr(obj, "public_id", None) or getattr(obj, "id", None)
    return {"ref": str(public_id)} if public_id is not None else {}
