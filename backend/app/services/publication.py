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
   ``publication_blocked_by_content``) - bei Protokollen auch der Inhalt selbst (Bussen,
   Personaldaten, nicht öffentliche Bilder) und die beim Abschluss festgehaltene Inhaltsstufe; eine
   Datei mit nicht öffentlichem
   Zusammenhang (Protokoll, Export, Abgabe-Auftrag) und ein Abgabe-Album eines nicht öffentlichen
   Auftrags ebenso (409 ``publication_follows_context``). Der Kanal ``public`` zeigt Protokolle
   ohnehin erst abgeschlossen; beim Abschluss setzt die Mindeststufe aus dem Inhalt, und der
   Trigger zieht zurück, wenn sie über «öffentlich» liegt.
4. **Audit** ``<art>.published`` mit vorheriger Stufe (und Begründung beim Senken).
5. **Abgeschlossenes Protokoll** (K9-Zusatz, Entscheid 1): die Route legt in derselben Transaktion
   den Auftrag für eine neue PDF-Fassung mit Vermerk «Öffentlich» an (``documents.service``:
   ``public_mark``, neue Endfassung v1.n). Die bisherige Fassung bleibt im Verlauf (Version des
   Dokuments im Dateien-Tab) und auf der Prüfseite echt (als ersetzt); nichts wird überschrieben.

**Zurückziehen** (``withdraw``): Bearbeiten-Recht der Art genügt (weniger Sichtbarkeit), leert
``published_at``/``published_by``, Audit ``<art>.unpublished``. Die Stufe bleibt «öffentlich»; ein
erneutes Veröffentlichen ist wieder ein bewusster Schritt. Hochstufen zieht immer zurück (Trigger
``hocx_publication_guard``, auch über die Mindeststufe aus dem Inhalt) - ohne eigenen Audit-Eintrag,
das Hochstufen selbst steht im Audit.

**Prüfung bei jedem Statuswechsel Richtung Abschluss** (K9-Zusatz, Entscheid 2,
``withdraw_for_content``): ein veröffentlichtes Protokoll wird vor dem Statuswechsel neu geprüft -
Bussen, Personaldaten (ohne Ausnahme der Organisation) und Bilder, dieselben Kriterien wie die
Mindeststufe aus dem Inhalt. Liegt der Inhalt über «öffentlich», wird zurückgezogen: Audit
``protocol.unpublished`` mit Grund ``content_min_level`` und ein Hinweis in der Glocke an die Person,
die veröffentlicht hat (``protocol.unpublished``, nur in hocX, ab Inhaltsstufe über «intern» ohne
Titel - K7). Gilt für alle Protokolle, auch für den Bestand vor 1.15 ohne automatische Mindeststufe.

**Bilder folgen ihrem Protokoll** (1.17, K9-O1): Veröffentlichen eines Protokolls veröffentlicht
seine Bilder im selben Schritt mit (``_protocol_images``), sofern sie höchstens «intern» sind und
keine eigene Mindeststufe tragen - ein Bild «vertraulich» verhindert es weiter. Vorher liess sich
ein Protokoll mit Bildern kaum veröffentlichen: das Protokoll verlangte öffentliche Bilder, ein
Protokollbild wurde aber erst öffentlich, wenn sein Protokoll es schon war.

**Veröffentlichung folgt dem Zusammenhang** (1.17, K9-O1, Migration
``1430_publication_context_guard``): steigt ein Bild, eine Datei, ein Album, ein Abgabe-Auftrag,
ein Export oder ein Protokoll, zieht die Datenbank abhängige Veröffentlichungen sofort zurück
(abgeschlossene Protokolle mit dem Bild, Dateien im Zusammenhang), mit Audit. Der nächtliche Job
``publication_consistency`` (``run_consistency_job``) prüft abgeschlossene veröffentlichte Protokolle,
veröffentlichte Dateien und Abgabe-Alben - auch Bussen, die nach dem Abschluss an einem
veröffentlichten Protokoll entstehen, und den Bestand - und zieht mit Audit und Hinweis an die
Person, die veröffentlicht hat, zurück. Ein Zurückziehen durch die Trigger steht nur im Audit (ohne
Hinweis; das Hochstufen selbst ist auditiert). Termine haben keinen Zusammenhang; offene Protokolle
prüft der Statuswechsel.

Ein Ereignis «zurückgezogen» für das CMS kommt mit der geplanten Outbox (1.20).
"""
from __future__ import annotations

import logging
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

_logger = logging.getLogger(__name__)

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
        # Abgeschlossen (K9-Zusatz): die beim Abschluss festgehaltene Inhaltsstufe zählt mit
        if obj.status == protocol_classification.FINAL_PROTOCOL_STATUS and int(obj.classification_content or 0) > content_access.PUBLIC:
            raise _conflict("publication_blocked_by_content")
        # Offene Protokolle haben noch keine Mindeststufe (die setzt erst der Abschluss), Bestand vor
        # 1.15 auch abgeschlossen nicht: den Inhalt jetzt prüfen - Bussen/Personaldaten ohne Ausnahme
        # der Organisation (öffentlich ist nie eine Ausnahme), jedes Bild muss selbst «öffentlich» sein
        if protocol_content_level(db, obj, images_follow=True) > content_access.PUBLIC:
            raise _conflict("publication_blocked_by_content")
    if isinstance(obj, PhotoAlbum) and obj.submission_assignment_id is not None:
        # Automatisches Abgabe-Album: folgt der Stufe seines Auftrags
        assignment = db.get(SubmissionAssignment, obj.submission_assignment_id)
        if assignment is None or content_access.effective_level(assignment.classification, assignment.classification_min) > content_access.PUBLIC:
            raise _conflict("publication_follows_context")


def protocol_content_level(db: Session, protocol: Any, *, images_follow: bool = False) -> int:
    """Stufe, die der Inhalt eines Protokolls für «öffentlich» verlangt: Bussen und Personaldaten
    (ohne Ausnahme der Organisation/Vorlage), Bilder (eigene Stufe) und die Mindeststufe.
    ``images_follow``: beim Veröffentlichen zählen Bilder, die mitveröffentlicht werden
    (``_follows_protocol``), nicht - nur die übrigen (z. B. «vertraulich»)."""
    from app.services import protocol_classification

    reasons = protocol_classification.content_reasons(db, protocol.id)
    if images_follow:
        images = max(
            (content_access.effective_level(f.classification, f.classification_min)
             for f in _protocol_images(db, protocol, lock=False) if not _follows_protocol(f)),
            default=content_access.PUBLIC,
        )
    else:
        images = protocol_classification.image_level(db, protocol.id)
    return max(protocol_classification.content_level(reasons), images, int(protocol.classification_min or 0))


def _follows_protocol(stored: Any) -> bool:
    """Bild, das beim Veröffentlichen seines Protokolls mitveröffentlicht wird: höchstens «intern»
    und ohne eigene Mindeststufe (ein bewusst vertrauliches Bild wird nie still gesenkt)."""
    return int(stored.classification_min or 0) == content_access.PUBLIC and int(stored.classification) <= content_access.INTERNAL


def _protocol_images(db: Session, protocol: Any, *, lock: bool = True) -> list[Any]:
    """Dateien der Bilder eines Protokolls (nur im Mandanten des Protokolls)."""
    from app.models.entities import ProtocolElement, ProtocolElementBlock, ProtocolImage, StoredFile

    query = (
        select(StoredFile)
        .where(
            StoredFile.tenant_id == protocol.tenant_id,
            StoredFile.id.in_(
                select(ProtocolImage.stored_file_id)
                .join(ProtocolElementBlock, ProtocolElementBlock.id == ProtocolImage.protocol_element_block_id)
                .join(ProtocolElement, ProtocolElement.id == ProtocolElementBlock.protocol_element_id)
                .where(ProtocolElement.protocol_id == protocol.id)
            ),
        )
        .order_by(StoredFile.id)
    )
    if lock:
        query = query.with_for_update().execution_options(populate_existing=True)
    return list(db.scalars(query))


def withdraw_for_content(db: Session, protocol: Any, *, actor_user_id: int | None) -> bool:
    """Statuswechsel Richtung Abschluss (K9-Zusatz, Entscheid 2): veröffentlichtes Protokoll neu
    prüfen und bei Inhalt über «öffentlich» zurückziehen - mit Audit (Grund ``content_min_level``)
    und Hinweis an die Person, die veröffentlicht hat. In der Transaktion des Statuswechsels, vor
    ``apply_at_close`` (sonst zöge der Trigger still zurück). Liefert True, wenn zurückgezogen."""
    if protocol.published_at is None:
        return False
    level = protocol_content_level(db, protocol)
    if level <= content_access.PUBLIC:
        return False
    _withdraw_protocol_automatically(db, protocol, level=level, reason="content_min_level", actor_user_id=actor_user_id)
    return True


def withdraw_for_level(db: Session, protocol: Any, *, level: int) -> None:
    """Mindeststufe eines veröffentlichten Protokolls steigt ausserhalb eines Statuswechsels (Kontaktdaten
    im Block «Personen anzeigen», 1.17): zurückziehen mit Audit und Hinweis wie ``withdraw_for_content``."""
    if protocol.published_at is None or level <= content_access.PUBLIC:
        return
    _withdraw_protocol_automatically(db, protocol, level=level, reason="content_min_level", actor_user_id=None)


def _withdraw_protocol_automatically(db: Session, protocol: Any, *, level: int, reason: str, actor_user_id: int | None) -> None:
    """Automatisch zurückziehen: Audit ``protocol.unpublished`` (``automatic``) und ein Hinweis an
    die Person, die veröffentlicht hat - einmal je Veröffentlichung (``dedupe``)."""
    publisher = protocol.published_by
    published_at = protocol.published_at
    protocol.published_at = None
    protocol.published_by = None
    db.add(protocol)
    db.flush()
    audit.log(
        db, action="protocol.unpublished", tenant_id=protocol.tenant_id, actor_user_id=actor_user_id,
        entity_type=KINDS["protocol"], entity_id=protocol.id,
        details={"reason": reason, "level": level, "automatic": True, **_audit_ref(protocol)}, commit=False,
    )
    if publisher is not None:
        from app.notifications import publish as notify

        # Stufe des Inhalts im Hinweis: ab «vertraulich» ohne Titel (K7, inbox._protocol_subject)
        notify(
            db, kind="protocol.unpublished", tenant_id=protocol.tenant_id, recipient_ids=[publisher],
            subject_id=protocol.id, payload={"reason": reason, "level": level},
            dedupe=f"{protocol.id}:{published_at.isoformat() if published_at else ''}",
        )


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


def _files_context_clause():
    """Jeder Zusammenhang einer Datei erlaubt «öffentlich»: Protokoll, Export, Abgabe-Auftrag
    (``content_access.stored_file_within``) und kein Album über «intern»."""
    return content_access.stored_file_within(content_access.PUBLIC, include_own=False) & ~content_access.in_confidential_album()


def _ensure_files_public_in_every_context(db: Session, files: list[Any]) -> None:
    from app.models import StoredFile

    ids = [stored.id for stored in files]
    public = set(db.scalars(select(StoredFile.id).where(StoredFile.id.in_(ids), _files_context_clause())))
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
    # Bilder folgen ihrem Protokoll (K9-O1): im selben Schritt mitveröffentlichen
    images = _file_targets(db, [f for obj in objects for f in _protocol_images(db, obj)]) if kind == "protocol" else []
    before = {obj.id: int(obj.classification) for obj in objects}
    lowering = any(level > content_access.PUBLIC for level in [*before.values(), *(int(f.classification) for f in images)])
    cleaned = _ensure_step_up(user, kind=kind, lowering=lowering, reason=reason)
    now = datetime.now(UTC)
    if images and any(not _follows_protocol(f) for f in images):
        # Begleitdatei mit eigener Stufe über «intern» (die Bilder selbst prüft _ensure_publishable)
        raise _conflict("publication_blocked_by_content")
    # Mit Bildern: alles in einem Savepoint - scheitert der Zusammenhang eines Bildes, bleibt nichts
    savepoint = db.begin_nested() if images else None
    try:
        changed = _mark_published(db, user, objects, before, now)
        published_images: list[Any] = []
        image_before = {f.id: int(f.classification) for f in images}
        if images:
            # Nach dem Protokoll (ihr Zusammenhang ist jetzt «öffentlich»); jeder weitere Zusammenhang
            # (anderes Protokoll, Auftrag, Export) muss es ebenso sein
            _ensure_files_public_in_every_context(db, images)
            published_images = _mark_published(db, user, images, image_before, now)
    except Exception:
        if savepoint is not None:
            savepoint.rollback()
        raise
    if savepoint is not None:
        savepoint.commit()
    for obj in changed:
        details: dict[str, Any] = {"from": before[obj.id], "to": content_access.PUBLIC}
        if before[obj.id] > content_access.PUBLIC:
            details["reason"] = cleaned
        audit.log(db, action=f"{kind}.published", actor=user, entity_type=KINDS[kind], entity_id=_audit_id(obj),
                  details={**details, **_audit_ref(obj)}, commit=False)
    refs = ",".join(str(obj.public_id) for obj in objects) if images else ""
    for stored in published_images:
        details = {"from": image_before[stored.id], "to": content_access.PUBLIC, "with_protocol": refs}
        if image_before[stored.id] > content_access.PUBLIC:
            details["reason"] = cleaned
        audit.log(db, action="file.published", actor=user, entity_type=KINDS["file"], entity_id=stored.id,
                  details={**details, **_audit_ref(stored)}, commit=False)
    return changed


def _mark_published(db: Session, user: CurrentUser, objects: list[Any], before: dict[Any, int], now: datetime) -> list[Any]:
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


# ── Nächtliche Prüfung (Job publication_consistency, 1.17, K9-O1) ────────────────────────────


def run_consistency_job(db: Session) -> dict[str, int]:
    """Alle Veröffentlichungen je Mandant prüfen und, wo der Inhalt oder ein Zusammenhang nicht
    (mehr) «öffentlich» ist, zurückziehen - mit Audit (``automatic``) und Hinweis an die Person, die
    veröffentlicht hat (je Veröffentlichung einmal: ``dedupe``; ein zurückgezogenes Objekt ist am
    nächsten Abend nicht mehr veröffentlicht). Die Trigger der Migration 1430 ziehen sofort zurück;
    hier landen Bestand, Wege ohne Stufenwechsel (Bussen nach dem Abschluss, neue Zusammenhänge) und
    alles, was ein Trigger nicht sieht. Soll: alle Zähler 0."""
    from sqlalchemy import union

    from app.core.error_log import record_system_error
    from app.core.tenant_scope import tenant_scope
    from app.models import Protocol, StoredFile
    from app.models.entities import PhotoAlbum

    stats = {"tenants": 0, "protocols": 0, "files": 0, "albums": 0, "failed": 0}
    tenant_ids = sorted(set(db.scalars(union(*(
        select(model.tenant_id).where(model.published_at.is_not(None)) for model in (Protocol, StoredFile, PhotoAlbum)
    )))))
    db.commit()
    for tenant_id in tenant_ids:
        try:
            with tenant_scope(db, tenant_id):
                stats["protocols"] += _check_protocols(db, tenant_id)
                files, albums, notices = _check_files_and_albums(db, tenant_id)
                stats["files"] += files
                stats["albums"] += albums
                _notify_withdrawn(db, tenant_id, notices)
                db.commit()
                stats["tenants"] += 1
        except Exception as exc:  # noqa: BLE001 - nächster Mandant; Fehler sichtbar im Fehlerprotokoll
            db.rollback()
            stats["failed"] += 1
            record_system_error(db, exc=exc, tenant_id=tenant_id)
    if stats["protocols"] or stats["files"] or stats["albums"]:
        _logger.warning("Prüfung Veröffentlichungen: %s Protokolle, %s Dateien, %s Alben zurückgezogen",
                        stats["protocols"], stats["files"], stats["albums"])
    return stats


def _check_protocols(db: Session, tenant_id: int) -> int:
    """Abgeschlossene, veröffentlichte Protokolle: Inhalt (Bussen auch nach dem Abschluss,
    Personaldaten, Bilder), festgehaltene Inhaltsstufe und Mindeststufe - wie beim Abschluss."""
    from app.models import Protocol
    from app.services import protocol_classification

    protocols = list(db.scalars(
        select(Protocol).where(
            Protocol.tenant_id == tenant_id, Protocol.published_at.is_not(None),
            Protocol.status == protocol_classification.FINAL_PROTOCOL_STATUS,
        ).order_by(Protocol.id).with_for_update()
    ))
    count = 0
    for protocol in protocols:
        images = protocol_classification.image_level(db, protocol.id)
        level = max(protocol_content_level(db, protocol), int(protocol.classification_content or 0))
        if level <= content_access.PUBLIC:
            continue
        reason = "image_level" if images > content_access.PUBLIC else "content_min_level"
        _withdraw_protocol_automatically(db, protocol, level=level, reason=reason, actor_user_id=None)
        count += 1
    return count


def _check_files_and_albums(db: Session, tenant_id: int) -> tuple[int, int, dict[int, int]]:
    """Veröffentlichte Dateien mit einem Zusammenhang über «öffentlich» (samt Begleitdateien) und
    Abgabe-Alben eines nicht öffentlichen Auftrags. Liefert Zahlen und je veröffentlichende Person
    die Zahl ihrer zurückgezogenen Objekte."""
    from app.models import StoredFile, SubmissionAssignment
    from app.models.entities import PhotoAlbum

    notices: dict[int, int] = {}
    files = list(db.scalars(
        select(StoredFile).where(
            StoredFile.tenant_id == tenant_id, StoredFile.published_at.is_not(None), ~_files_context_clause(),
        ).order_by(StoredFile.id).with_for_update().execution_options(populate_existing=True)
    ))
    withdrawn_files = []
    for stored in _file_targets(db, files):
        if stored.published_at is None:
            continue
        withdrawn_files.append(("file", stored, stored.published_by))
        stored.published_at = None
        stored.published_by = None
        db.add(stored)
    albums = list(db.scalars(
        select(PhotoAlbum).join(SubmissionAssignment, SubmissionAssignment.id == PhotoAlbum.submission_assignment_id).where(
            PhotoAlbum.tenant_id == tenant_id, PhotoAlbum.published_at.is_not(None),
            content_access.effective_level_expr(SubmissionAssignment) > content_access.PUBLIC,
        ).order_by(PhotoAlbum.id).with_for_update(of=PhotoAlbum)
    ))
    withdrawn_albums = []
    for album in albums:
        withdrawn_albums.append(("album", album, album.published_by))
        album.published_at = None
        album.published_by = None
        db.add(album)
    db.flush()
    for kind, obj, publisher in [*withdrawn_files, *withdrawn_albums]:
        audit.log(
            db, action=f"{kind}.unpublished", tenant_id=tenant_id, entity_type=KINDS[kind], entity_id=_audit_id(obj),
            details={"reason": "context_level", "automatic": True, **_audit_ref(obj)}, commit=False,
        )
        if publisher is not None:
            notices[publisher] = notices.get(publisher, 0) + 1
    return len(withdrawn_files), len(withdrawn_albums), notices


def _notify_withdrawn(db: Session, tenant_id: int, notices: dict[int, int]) -> None:
    """Ein Hinweis je Person und Lauf: nur die Zahl, keine Namen von Dateien oder Alben (K7 -
    ihr Zusammenhang kann vertraulich sein)."""
    from app.notifications import publish as notify

    # Je Lauf ein Schlüssel: ein weiterer Lauf zählt einen offenen Eintrag hoch (Bündelung im Postfach)
    run = datetime.now(UTC).isoformat()
    for publisher, count in notices.items():
        notify(
            db, kind="publication.withdrawn", tenant_id=tenant_id, recipient_ids=[publisher],
            payload={"count": count}, dedupe=f"{tenant_id}:{run}",
        )
