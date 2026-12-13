"""Klassifizierung von Dateien, Bildern, Alben und Abgabe-Aufträgen (hocX 1.16, Paket K5).

Regel (Plan «Klassifizierung + Lesekreise», 2.4; Entscheide 10.12.2026 «alle Bilder klassifiziert»):

- **Eigene Stufe je Datei** (``stored_file.classification``): gilt für Ablage, Galerie, Alben und
  Abgaben, in Liste, Vorschau, Download und Übersicht. Wirksam in der App ist die Stufe der Datei
  und - für Abgabe-Dateien - die des Auftrags (``content_access.stored_file_app_clause``,
  Einzelprüfung ``file_allows``). Lesbar nur bis zur eigenen Clearance (Kanal app; ab «vertraulich»
  nur mit MFA-Nachweis der Sitzung). Partner-Organisationen (geteilte Alben) sehen höchstens
  «intern» (Kanal share).
- **Folgt dem Zusammenhang**: Dateien mit Protokollbezug (Protokollbilder, Exporte, importierte
  Word-Dokumente) und Dokument-Exporte tragen keine eigene, änderbare Stufe - für sie gilt das
  Protokoll bzw. die Mindeststufe des Exports (K3). Ein Bild, das schon höher eingestuft ist als
  ein Protokoll, in das es gelangt, wird nicht herabgestuft (die Datei bleibt verborgen; beim
  Abschluss hebt ``protocol_classification`` die Mindeststufe des Protokolls auf die Stufe seiner
  Bilder).
- **Dokumente der Ablage**: alle Dateien desselben Dokuments (Original, PDF-Fassung, Vorschaubild)
  tragen dieselbe Stufe; neu erzeugte Fassungen übernehmen sie
  (``document_processing_service``).
- **Live Photos**: der Clip trägt die Stufe des Fotos.
- **Album** (``photo_album.classification``): Stufe des Albums selbst (wer es sieht, ob ein Link
  oder ein Partner es zeigt) und **Album-Standard**: Bilder, die ins Album kommen, werden
  mindestens auf diese Stufe gehoben (``photo_album_service.add_items``).
- **Abgabe-Auftrag** (``submission_assignment.classification``): Abgabe-Dateien erben die Stufe;
  vertrauliche Aufträge erreicht man nicht über die Abgabebox und nicht über persönliche Links
  (Kanal share, höchstens «intern»; Datenbank-Policy für die Rolle hocx_abgabebox).

Ändern: Hochstufen dürfen Bearbeitende (files.manage für Dokumente, photos.manage für Fotos/Videos,
submissions.manage für Aufträge), höchstens bis zur eigenen Clearance. Herabstufen nur in einer
Sitzung mit MFA-Nachweis, mit frischer Bestätigung (Step-up) und Begründung; alles auditiert (wie
K3 am Protokoll). Wählbar sind «intern» und «vertraulich»; «öffentlich» folgt mit dem bewussten
Schritt «veröffentlichen» (K9).
"""
from __future__ import annotations

import uuid
from collections.abc import Iterable
from dataclasses import dataclass, field

from fastapi import HTTPException, status
from sqlalchemy import exists, func, select, update
from sqlalchemy.orm import Session

from app.core.permissions import P
from app.core.security import CurrentUser
from app.models.entities import DocumentExport, GalleryImage, PhotoAlbum, StoredFile, SubmissionAssignment
from app.models.document_entities import DOCUMENT_SOURCE_UPLOAD, Document, DocumentFile, DocumentVersion
from app.repositories.access_repository import stored_file_protocol_links
from app.services import content_access

# Wählbar an Dateien, Alben und Aufträgen (öffentlich erst mit «veröffentlichen», K9)
SELECTABLE_LEVELS: tuple[int, ...] = (content_access.INTERNAL, content_access.CONFIDENTIAL)
MIN_REASON_LENGTH = 3
# Mehrfachauswahl: wie die übrigen Mehrfachaktionen der Dateien (bulk-tags, bulk-delete)
MAX_BULK_FILES = 500

# Warum eine Datei keine eigene Stufe hat: protocol (Protokollbild, importiertes Word-Dokument),
# export (Dokument-Export, Stufe aus Protokoll und Datenmarken)
CONTEXT_PROTOCOL = "protocol"
CONTEXT_EXPORT = "export"


class ClassificationChangeError(ValueError):
    """Fachlicher Fehler beim Ändern der Stufe (Code für API und Oberfläche)."""

    def __init__(self, code: str, status_code: int = 409) -> None:
        super().__init__(code)
        self.code = code
        self.status_code = status_code

    def http(self) -> HTTPException:
        return HTTPException(status_code=self.status_code, detail={"code": self.code, "message": self.code})


# ── Lesen ────────────────────────────────────────────────────────────────────────────────


def app_cap(user: CurrentUser) -> int:
    """Höchste Stufe, die ``user`` in der App sieht (Kanal app, mit MFA-Regel)."""
    return content_access.clearance_for(user, "app").max_level


def assignment_ids_above(db: Session, tenant_id: int | None, max_level: int) -> set[int]:
    """Aufträge des Mandanten, deren wirksame Stufe über ``max_level`` liegt (meist leer)."""
    if tenant_id is None or max_level >= content_access.MAX_STORED_LEVEL:
        return set()
    return set(db.scalars(
        select(SubmissionAssignment.id).where(
            SubmissionAssignment.tenant_id == tenant_id,
            content_access.effective_level_expr(SubmissionAssignment) > max_level,
        )
    ))


def assignment_allows(user: CurrentUser, assignment: SubmissionAssignment) -> bool:
    """Darf ``user`` diesen Auftrag (Titel, Abgaben, Dateien) in der App sehen?"""
    return content_access.clearance_for(user, "app").can_see_object(assignment)


def album_allows(user: CurrentUser, album: PhotoAlbum) -> bool:
    """Album in der App: eigenes bis zur Clearance, das eines Partners höchstens «intern»."""
    if album is None or user.current_tenant_id is None:
        return False
    level = content_access.effective_level(album.classification, album.classification_min)
    cap = app_cap(user)
    if album.tenant_id != user.current_tenant_id:
        cap = min(cap, content_access.INTERNAL)
    return 0 <= level <= cap


def album_level_clause(user: CurrentUser):
    """SQL-Bedingung auf ``PhotoAlbum`` mit derselben Regel wie ``album_allows``."""
    from sqlalchemy import and_, or_

    cap = app_cap(user)
    level = content_access.effective_level_expr(PhotoAlbum)
    return or_(
        and_(PhotoAlbum.tenant_id == user.current_tenant_id, level <= cap),
        and_(PhotoAlbum.tenant_id != user.current_tenant_id, level <= min(cap, content_access.INTERNAL)),
    )


def file_allows(db: Session, user: CurrentUser, stored_file_id: int) -> bool:
    """Einzelprüfung zu ``content_access.stored_file_app_clause``: eigene Stufe der Datei und die
    ihres Abgabe-Auftrags höchstens auf der Clearance; Dateien einer Partner-Organisation höchstens
    «intern». Exporte prüft ``AccessService.export_file_allows``."""
    tenant_id = db.scalar(select(StoredFile.tenant_id).where(StoredFile.id == stored_file_id))
    if tenant_id is None:
        return False
    cap = app_cap(user)
    if tenant_id != user.current_tenant_id:
        cap = min(cap, content_access.INTERNAL)
    if cap >= content_access.MAX_STORED_LEVEL:
        return True
    return bool(db.scalar(select(content_access.stored_file_app_clause(StoredFile.id, cap)).where(StoredFile.id == stored_file_id)))


def foreign_file_clause(file_id_column):
    """Dateien einer anderen Organisation (geteiltes Album): höchstens «intern» (Kanal share)."""
    return content_access.stored_file_app_clause(file_id_column, content_access.INTERNAL)


def context_of(db: Session, stored_file_ids: Iterable[int]) -> dict[int, str]:
    """Dateien ohne eigene, änderbare Stufe: Protokollbezug bzw. Dokument-Export."""
    ids = list(set(stored_file_ids))
    if not ids:
        return {}
    links = stored_file_protocol_links()
    result: dict[int, str] = {}
    for file_id in db.scalars(select(DocumentExport.stored_file_id).where(DocumentExport.stored_file_id.in_(ids))):
        result[file_id] = CONTEXT_EXPORT
    for file_id in db.scalars(select(links.c.stored_file_id).where(links.c.stored_file_id.in_(ids)).distinct()):
        result.setdefault(file_id, CONTEXT_PROTOCOL)
    return result


@dataclass(frozen=True)
class FileLevel:
    level: int
    # None: Stufe änderbar; protocol/export: folgt dem Zusammenhang
    context: str | None = None


def levels_for(db: Session, stored_file_ids: Iterable[int]) -> dict[int, FileLevel]:
    """Wirksame Stufe je Datei für die Anzeige: eigene Stufe und die des Abgabe-Auftrags."""
    from app.services.context_visibility_service import abgabe_links

    ids = list(set(stored_file_ids))
    if not ids:
        return {}
    own = {
        row.id: content_access.effective_level(row.classification, row.classification_min)
        for row in db.execute(select(StoredFile.id, StoredFile.classification, StoredFile.classification_min).where(StoredFile.id.in_(ids)))
    }
    links = abgabe_links()
    for file_id, level in db.execute(
        select(links.c.stored_file_id, func.max(content_access.effective_level_expr(SubmissionAssignment)))
        .join(SubmissionAssignment, SubmissionAssignment.id == links.c.assignment_id)
        .where(links.c.stored_file_id.in_(ids))
        .group_by(links.c.stored_file_id)
    ):
        if file_id in own and level is not None:
            own[file_id] = max(own[file_id], int(level))
    contexts = context_of(db, ids)
    return {file_id: FileLevel(level=level, context=contexts.get(file_id)) for file_id, level in own.items()}


# ── Ändern ───────────────────────────────────────────────────────────────────────────────


def ensure_may_change(user: CurrentUser, level: int, *, lowering: bool, reason: str | None) -> None:
    """Gemeinsame Vorbedingungen (ohne Step-up - den verlangt die Route vor dem Schreiben)."""
    if level not in SELECTABLE_LEVELS:
        raise ClassificationChangeError("classification_level_invalid", 422)
    # Nur wählen, was man selbst danach noch sieht (keine Stufe über der eigenen Clearance)
    if level > app_cap(user):
        raise ClassificationChangeError("classification_above_clearance", 403)
    if lowering and len((reason or "").strip()) < MIN_REASON_LENGTH:
        raise ClassificationChangeError("classification_reason_required", 422)


def require_lowering_confirmed(user: CurrentUser, action: str) -> None:
    """Herabstufen: Sitzung mit MFA-Nachweis und frische Bestätigung mit dem zweiten Faktor."""
    from app.auth_security.step_up import MFA, require_recent_auth

    if not user.mfa_verified:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail={"code": "classification_mfa_required", "message": "Herabstufen nur mit zweitem Faktor"},
        )
    require_recent_auth(user, kind=MFA, action=action)


def _document_groups(db: Session, stored_file_ids: list[int]) -> dict[int, set[int]]:
    """Alle Dateien desselben Ablage-Dokuments (Original, PDF-Fassung, Vorschaubild) je Datei."""
    if not stored_file_ids:
        return {}
    rows = db.execute(
        select(DocumentFile.stored_file_id, Document.id)
        .join(DocumentVersion, DocumentVersion.id == DocumentFile.document_version_id)
        .join(Document, Document.id == DocumentVersion.document_id)
        .where(DocumentFile.stored_file_id.in_(stored_file_ids), Document.source_kind == DOCUMENT_SOURCE_UPLOAD)
    ).all()
    document_ids = {document_id for _, document_id in rows}
    if not document_ids:
        return {}
    members: dict[int, set[int]] = {}
    for file_id, document_id in db.execute(
        select(DocumentFile.stored_file_id, DocumentVersion.document_id)
        .join(DocumentVersion, DocumentVersion.id == DocumentFile.document_version_id)
        .where(DocumentVersion.document_id.in_(document_ids))
    ):
        members.setdefault(document_id, set()).add(file_id)
    return {file_id: members.get(document_id, {file_id}) for file_id, document_id in rows}


def _companions(db: Session, stored_file_ids: list[int]) -> set[int]:
    """Begleitdateien, die dieselbe Stufe tragen: Clip eines Live Photos, Dateien desselben
    Ablage-Dokuments."""
    if not stored_file_ids:
        return set()
    result: set[int] = set()
    result.update(
        file_id for file_id in db.scalars(
            select(GalleryImage.live_video_stored_file_id).where(
                GalleryImage.stored_file_id.in_(stored_file_ids), GalleryImage.live_video_stored_file_id.is_not(None),
            )
        ) if file_id is not None
    )
    for group in _document_groups(db, stored_file_ids).values():
        result.update(group)
    return result - set(stored_file_ids)


@dataclass
class FileChangeResult:
    updated: list[StoredFile] = field(default_factory=list)
    # Datei folgt dem Zusammenhang (Protokoll/Export), Stufe nicht änderbar
    skipped_context: list[uuid.UUID] = field(default_factory=list)
    # Stufe war schon so (oder höher durch die Mindeststufe)
    unchanged: list[uuid.UUID] = field(default_factory=list)
    lowered: bool = False


def change_files(db: Session, user: CurrentUser, files: list[StoredFile], level: int, *, reason: str | None) -> FileChangeResult:
    """Gewählte Stufe der Dateien setzen (ohne Commit). Leserecht und Recht zum Bearbeiten prüft der
    Aufrufer je Datei; hier: wählbare Stufe, Clearance, Begründung, Zusammenhang, Begleitdateien.
    ``lowered``: mindestens eine Datei wurde herabgestuft (Step-up hat der Aufrufer verlangt)."""
    result = FileChangeResult()
    contexts = context_of(db, [file.id for file in files])
    targets: list[StoredFile] = []
    for stored in files:
        if stored.id in contexts:
            result.skipped_context.append(stored.public_id)
        elif int(stored.classification) == level:
            result.unchanged.append(stored.public_id)
        else:
            targets.append(stored)
    lowering = any(level < int(stored.classification) for stored in targets)
    ensure_may_change(user, level, lowering=lowering, reason=reason)
    for stored in targets:
        stored.classification = level
        db.add(stored)
    companions = _companions(db, [stored.id for stored in targets])
    # Begleitdateien mit eigenem Zusammenhang (Protokoll/Export) behalten dessen Stufe
    companions -= set(context_of(db, companions))
    if companions:
        db.execute(
            update(StoredFile)
            .where(StoredFile.id.in_(companions), StoredFile.tenant_id == user.current_tenant_id)
            .values(classification=level)
            .execution_options(synchronize_session=False)
        )
    result.updated = targets
    result.lowered = lowering
    return result


def lowering_any(files: list[StoredFile], level: int) -> bool:
    return any(level < int(stored.classification) for stored in files)


def raise_files_to(db: Session, *, tenant_id: int, file_public_ids: list[uuid.UUID], level: int) -> int:
    """Album-Standard: Bilder des Mandanten, die in ein Album kommen, mindestens auf dessen Stufe
    heben (nie senken). Dateien mit Protokollbezug bzw. Exporte bleiben unberührt (sie folgen dem
    Zusammenhang). Liefert die Zahl gehobener Dateien."""
    if level <= content_access.INTERNAL or not file_public_ids:
        return 0
    links = stored_file_protocol_links()
    ids = list(db.scalars(
        select(StoredFile.id).where(
            StoredFile.tenant_id == tenant_id,
            StoredFile.public_id.in_(file_public_ids),
            StoredFile.classification < level,
            ~exists(select(links.c.stored_file_id).where(links.c.stored_file_id == StoredFile.id)),
            ~exists(select(DocumentExport.id).where(DocumentExport.stored_file_id == StoredFile.id)),
        )
    ))
    if not ids:
        return 0
    all_ids = set(ids) | _companions(db, ids)
    db.execute(
        update(StoredFile)
        .where(StoredFile.id.in_(all_ids), StoredFile.tenant_id == tenant_id, StoredFile.classification < level)
        .values(classification=level)
        .execution_options(synchronize_session=False)
    )
    return len(ids)


def change_album(db: Session, user: CurrentUser, album: PhotoAlbum, level: int, *, reason: str | None, apply_to_items: bool) -> tuple[int, int, int]:
    """Stufe eines eigenen Albums setzen (ohne Commit). ``apply_to_items``: Bilder im Album
    mindestens auf die neue Stufe heben (nur beim Hochstufen; gesenkt wird nie automatisch).
    Liefert (vorher, nachher, gehobene Bilder)."""
    from app.models.entities import PhotoAlbumItem

    before = int(album.classification)
    ensure_may_change(user, level, lowering=level < before, reason=reason)
    album.classification = level
    db.add(album)
    raised = 0
    if apply_to_items and level > content_access.INTERNAL:
        file_ids = list(db.scalars(select(PhotoAlbumItem.file_id).where(PhotoAlbumItem.album_id == album.id)))
        raised = raise_files_to(db, tenant_id=album.tenant_id, file_public_ids=file_ids, level=level)
    return before, level, raised


def change_assignment(db: Session, user: CurrentUser, assignment: SubmissionAssignment, level: int, *, reason: str | None) -> tuple[int, int]:
    """Stufe eines Abgabe-Auftrags setzen (ohne Commit); seine automatischen Alben übernehmen sie."""
    before = int(assignment.classification)
    ensure_may_change(user, level, lowering=level < before, reason=reason)
    assignment.classification = level
    db.add(assignment)
    db.execute(
        update(PhotoAlbum)
        .where(PhotoAlbum.submission_assignment_id == assignment.id, PhotoAlbum.tenant_id == assignment.tenant_id)
        .values(classification=level)
        .execution_options(synchronize_session=False)
    )
    from app.services import notification_classification

    if not notification_classification.shows_details(content_access.effective_level(level, assignment.classification_min)):
        # Gespeicherte Postfach-Kopien (Titel) zum Auftrag und seinen Abgabe-Pendenzen neutral (K7)
        notification_classification.neutralize_assignment(db, assignment)
    return before, level


def may_manage_file(user: CurrentUser, stored: StoredFile) -> bool:
    """Bearbeiten-Recht passend zur Art: Fotos/Videos photos.manage, Dokumente files.manage."""
    from app.services.media_kind import is_gallery_media_mime

    return user.can(P.PHOTOS_MANAGE if is_gallery_media_mime(stored.mime_type) else P.FILES_MANAGE)
