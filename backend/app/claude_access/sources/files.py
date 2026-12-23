"""Dateien für den Claude-Zugriff (1.10, Plan 2.3/5; Entscheid 10).

Grundlage ist die Dateiliste der App (``FileService.list_tenant_files`` mit ``exclude_images``: nur
Dokumente, keine Fotos/Videos) mit dem gekürzten Benutzer - gleiche Reichweite («nur zugewiesene»
Abgaben), gleiche Protokollregel, verschärft auf abgeschlossene Protokolle. Dazu die Filter der
Verbindung (Quellen, Tags, Zeitraum, Einzelauswahl). Cloud-Importe (Google, Microsoft, Dropbox,
WebDAV) sind standardmässig blockiert; die Verbindung kann sie ausdrücklich freigeben (1.10.2).

Bilder aus Dateien/Abgaben mit lokaler Texterkennung (1.19, Entscheid 22.12.2026) gehören ebenfalls
zum Bereich - nur ihr erkannter Text (``file_text_search``, ``file_get_text``), nie das Bild; Fotos der
Galerie nie. Die Dateiliste (``files_search``) zeigt weiterhin nur Dokumente.

Nie dabei:
- Protokoll-PDF-Exporte (Quelle ``protocol_export``, enthalten je nach Sicht Bussen/Kontostände),
- Dateien, die der Virenscan nicht freigegeben hat,
- Originaldateien als Binärdaten: Claude bekommt nur den extrahierten Text (Plan 5).
"""
from __future__ import annotations

import uuid
from dataclasses import dataclass
from datetime import date

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.claude_access.config_schema import effective_file_sources
from app.claude_access.constants import FILE_SOURCES
from app.claude_access.context import ToolContext
from app.claude_access.policy import NotFound, ToolDenied, register_verifier
from app.models import Document, DocumentExtraction, DocumentFile, StoredFile
from app.repositories.connector_scope import ConnectorPhotoScope


@dataclass(frozen=True)
class SearchArgs:
    query: str | None = None
    tags: tuple[str, ...] = ()
    source: str | None = None
    date_from: date | None = None
    date_to: date | None = None


def _file_service():
    from app.services.file_service import FileService

    return FileService()


def _base_filters(db: Session, user) -> dict:
    from app.claude_access.sources.photos import protocol_scope_for_user
    from app.services import context_visibility_service

    return {
        "exclude_images": True,
        "readable_assignment_ids": context_visibility_service.readable_assignment_ids(db, user),
        "protocol_scope": protocol_scope_for_user(db, user),
    }


def _filters(db: Session, principal: ToolContext, args: SearchArgs) -> dict | None:
    files = principal.filters("files")
    # 1.11: ohne Freigabe (einzelne Dateien oder «alle») zeigt der Bereich nichts
    if files is None or not files.has_release() or principal.area_denial("files") is not None:
        return None
    sources = effective_file_sources(files)
    if args.source is not None:
        if args.source not in sources:
            return None
        sources = (args.source,)
    from app.claude_access.sources.submissions import scope_for_sources

    sources, assignment_ids = scope_for_sources(db, principal, tuple(sources))
    if not sources:
        return None
    froms = [value for value in (files.date_from, args.date_from) if value is not None]
    tos = [value for value in (files.date_to, args.date_to) if value is not None]
    date_from, date_to = (max(froms) if froms else None), (min(tos) if tos else None)
    if date_from and date_to and date_from > date_to:
        return None
    return {
        **_base_filters(db, principal.user),
        "tags": list(args.tags) or None,
        "date_from": date_from,
        "date_to": date_to,
        "connector_scope": ConnectorPhotoScope(sources=sources, tags_any=tuple(files.tags_any),
                                               file_ids=() if files.all_files else tuple(files.file_ids),
                                               submission_assignment_ids=assignment_ids, unrestricted=bool(files.all_files),
                                               exclude_cloud_imports=files.exclude_cloud_imports,
                                               max_level=principal.clearance.max_level, channel=principal.channel),
    }


def search(db: Session, principal: ToolContext, args: SearchArgs, *, offset: int, limit: int) -> list:
    filters = _filters(db, principal, args)
    if filters is None:
        return []
    return _file_service().list_tenant_files(
        db, principal.tenant_id, skip=offset, limit=limit, search=args.query, sort_by="created_at", sort_dir="desc", **filters,
    )


def count(db: Session, principal: ToolContext) -> int:
    from app.repositories.file_repository import StoredFileRepository

    filters = _filters(db, principal, SearchArgs())
    if filters is None:
        return 0
    return StoredFileRepository().count_tenant_files(db, principal.tenant_id, **filters)


def _verify_documents(db: Session, filters: dict, principal: ToolContext, unique: list[uuid.UUID]) -> set[uuid.UUID]:
    items = _file_service().list_tenant_files(db, principal.tenant_id, skip=0, limit=len(unique), file_ids=unique, **filters)
    return {item.id for item in items}


def _verify_ocr_images(db: Session, filters: dict, principal: ToolContext, unique: list[uuid.UUID]) -> set[uuid.UUID]:
    """Bilder aus Dateien/Abgaben mit Texterkennung (Entscheid 22.12.2026, 1.19): nur ihr erkannter Text
    kommt über den Bereich «Dateien», nie das Bild. Dreistufig wie die globale Suche
    (``services/document_text_search.py``):

    1. Herkunft Dateien/Abgaben (``document_sync_service.ocr_image_origin``), nie Foto-Galerie; Bildtyp mit
       Texterkennung; Upload-Dokument mit Original; sauberer Virenscan, nicht im Papierkorb.
    2. Dieselbe Dateiliste wie für Dokumente (Quellen, Tags, Einzelauswahl und Cloud-Importe der
       Verbindung, Stufe höchstens die des Kanals, Reichweite «nur zugewiesene» Abgaben, Protokollregel).
    3. Die Rechte der App für Bilder am gekürzten Benutzer: Bild nur mit ``photos.read`` (wie
       ``AccessService._ensure_role_can_read_stored_file``: files.read für Dokumente, photos.read für
       Bilder), Abgabe-Bild zusätzlich nur mit ``submissions.read`` (wie ``get_document_for_user``).
       Belege der Kasse und Protokollexporte schliesst die Dateiliste aus (wie für Dokumente).

    Bewusst ohne ``get_document_for_user``: der fragt Tabellen ab (Kasse, Kontext-Freigaben), die die
    nur lesenden Rollen des Connectors/Assistenten nicht lesen; Kontext-Freigaben gelten im Connector
    auch für Dokumente nicht."""
    statement = _ocr_image_files(principal, StoredFile.public_id)
    if statement is None:
        return set()
    candidates = list(dict.fromkeys(db.scalars(statement.where(StoredFile.public_id.in_(unique)))))
    if not candidates:
        return set()
    return {item.id for item in _file_service().list_tenant_files(
        db, principal.tenant_id, skip=0, limit=len(candidates), file_ids=candidates, **_image_filters(filters),
    )}


def _image_filters(filters: dict) -> dict:
    return {**filters, "exclude_images": False, "only_images": True}


def _ocr_image_files(principal: ToolContext, column):
    """Stufen 1 und 3 von ``_verify_ocr_images`` als Abfrage (``column`` aus StoredFile), ``None`` ohne
    Bildrecht."""
    from app.core.permissions import P
    from app.models import SubmissionUploadFile
    from app.services.document_sync_service import ocr_image_origin
    from app.services.documents.formats import OCR_IMAGE_MIMES

    user = principal.user
    # Assistent: photos.read nur als Lesenachweis der vollen Rolle (assistant_context.IMAGE_TEXT_PROOFS)
    if not (user.can(P.PHOTOS_READ) or P.PHOTOS_READ.value in principal.read_proofs):
        return None
    statement = (
        select(column)
        .select_from(StoredFile)
        .join(DocumentFile, (DocumentFile.stored_file_id == StoredFile.id) & (DocumentFile.role == "original"))
        .join(Document, Document.current_version_id == DocumentFile.document_version_id)
        .where(
            StoredFile.tenant_id == principal.tenant_id, Document.tenant_id == principal.tenant_id,
            Document.source_kind == "upload", StoredFile.mime_type.in_(sorted(OCR_IMAGE_MIMES)),
            StoredFile.scan_status == "clean", StoredFile.deleted_at.is_(None), ocr_image_origin(),
        )
    )
    if not user.can(P.SUBMISSIONS_READ):
        statement = statement.where(
            ~select(SubmissionUploadFile.id).where(SubmissionUploadFile.stored_file_id == StoredFile.id).exists()
        )
    return statement


def _visible_ids(db: Session, filters: dict, principal: ToolContext, within: list[int]) -> set[int]:
    """Wie ``verify``, aber für interne IDs (``within``, z. B. Text-Treffer) direkt im SQL: so prüft die
    Textsuche die Rechte, bevor sie kürzt (EN-03, 1.19). Dokumente über die Dateiliste mit den Filtern
    der Verbindung, Bilder mit Texterkennung zusätzlich über ``_ocr_image_files``."""
    from sqlalchemy import BigInteger, any_, literal
    from sqlalchemy.dialects.postgresql import ARRAY

    from app.repositories.file_repository import StoredFileRepository

    if not within:
        return set()
    repository = StoredFileRepository()
    found = set(db.scalars(repository.visible_file_ids(principal.tenant_id, within=within, **filters)))
    images = _ocr_image_files(principal, StoredFile.id)
    rest = [stored_file_id for stored_file_id in within if stored_file_id not in found]
    if images is not None and rest:
        ocr_ids = list(db.scalars(images.where(StoredFile.id == any_(literal(rest, ARRAY(BigInteger))))))
        if ocr_ids:
            found |= set(db.scalars(repository.visible_file_ids(principal.tenant_id, within=ocr_ids, **_image_filters(filters))))
    return found


def verify(db: Session, principal: ToolContext, ids: list[uuid.UUID]) -> set[uuid.UUID]:
    """Dokumente plus Bilder aus Dateien/Abgaben mit Texterkennung (nur deren Text, ``_verify_ocr_images``)."""
    filters = _filters(db, principal, SearchArgs())
    if filters is None or not ids:
        return set()
    unique = list(dict.fromkeys(ids))
    found = _verify_documents(db, filters, principal, unique)
    rest = [file_id for file_id in unique if file_id not in found]
    if rest:
        found |= _verify_ocr_images(db, filters, principal, rest)
    return found


register_verifier("files", verify)


def all_selectable(db: Session, user, file_ids: list[uuid.UUID], *, exclude_cloud_imports: bool = True) -> bool:
    """Beim Speichern: jede einzeln gewählte Datei ist ein für den gekürzten Benutzer lesbares
    Dokument einer wählbaren Quelle (kein Existenz-Orakel für fremde IDs, Security-Review 1.8 N4)."""
    unique = list(dict.fromkeys(file_ids))
    items = _file_service().list_tenant_files(
        db, user.current_tenant_id, skip=0, limit=len(unique), file_ids=unique, **_base_filters(db, user),
        # Einschränkung kommt über file_ids oben, nicht über den Bereich
        connector_scope=ConnectorPhotoScope(sources=FILE_SOURCES, unrestricted=True, exclude_cloud_imports=exclude_cloud_imports),
    )
    return {item.id for item in items} == set(unique)


def get_file(db: Session, principal: ToolContext, file_id: uuid.UUID) -> StoredFile:
    if file_id not in verify(db, principal, [file_id]):
        raise NotFound()
    stored_file = db.scalar(select(StoredFile).where(StoredFile.public_id == file_id, StoredFile.tenant_id == principal.tenant_id))
    if stored_file is None:
        raise NotFound()
    if stored_file.scan_status != "clean":
        raise NotFound()
    return stored_file


@dataclass(frozen=True)
class FileText:
    status: str  # "ok" | "no_text" | "processing" | "ocr_required" | "unsupported" | "failed"
    text: str | None = None
    total_chars: int = 0
    ocr_applied: bool = False


def text_of(db: Session, principal: ToolContext, stored_file: StoredFile) -> FileText:
    """Extrahierter Text der aktuellen Dokumentversion, deren Original diese Datei ist."""
    row = db.execute(
        select(DocumentFile.document_version_id)
        .select_from(DocumentFile)
        .join(Document, Document.current_version_id == DocumentFile.document_version_id)
        .where(DocumentFile.stored_file_id == stored_file.id)
        .where(DocumentFile.role == "original", Document.tenant_id == principal.tenant_id, Document.source_kind == "upload")
        .limit(1)
    ).first()
    if row is None:
        return FileText(status="no_text")
    extraction = db.scalar(select(DocumentExtraction).where(DocumentExtraction.document_version_id == row.document_version_id))
    if extraction is None:
        return FileText(status="processing")
    if extraction.plain_text is None:
        status = extraction.status if extraction.status in ("ocr_required", "unsupported", "failed") else "no_text"
        return FileText(status=status)
    text = extraction.plain_text
    return FileText(status="ok", text=text, total_chars=len(text), ocr_applied=bool(extraction.ocr_applied))


def ensure_text_allowed(stored_file: StoredFile) -> None:
    """Dokumente und - nur ihr erkannter Text - Bilder mit Texterkennung aus Dateien/Abgaben (die Herkunft
    prüft ``verify`` über ``get_file``); Videos und andere Bilder nie, Fotos laufen über den Bereich Fotos."""
    from app.services.documents.formats import is_ocr_image_mime

    mime = stored_file.mime_type or ""
    if mime.startswith("video/") or (mime.startswith("image/") and not is_ocr_image_mime(mime)):
        raise ToolDenied("not_found", NotFound.MESSAGE)




# Volltext in Dateitexten: höchstens so viele Text-Treffer (neueste) gehen in die Rechteprüfung im SQL
# (EN-03, 1.19) - weit über dem Bestand eines Vereins
_TEXT_MATCH_CAP = 50_000


@dataclass(frozen=True)
class TextHit:
    file_id: uuid.UUID
    name: str
    created_at: object
    text: str
    # Text aus Texterkennung (gescanntes PDF, 1.19) - kann Lesefehler enthalten
    ocr_applied: bool = False


def text_search(db: Session, principal: ToolContext, words: list[str], *, offset: int, limit: int) -> list[TextHit]:
    """Dateien mit extrahiertem Text, in dem alle ``words`` vorkommen (Gross/klein, Akzente egal).

    Kandidaten kommen aus dem Text der aktuellen Dokumentversion (wie ``text_of``) und gehen im SQL
    (zweiter Schritt, IDs als Array) durch die Regel von ``verify`` (``_visible_ids``: Quellen, Cloud-Importe, Abgaben,
    Protokollregel, Stufe je Datei höchstens die des Kanals) - erst danach ``offset``/``limit``, damit
    nicht sichtbare Treffer keine sichtbaren verdrängen und die Seiten lückenlos sind (EN-03, 1.19).
    Die Seite geht zur Sicherheit noch einmal durch ``verify``. Teilstrings über den Trigramm-Index auf
    dem gefalteten Text (``hocx_search_fold_imm``, Migration 2060). Nur Dateien mit sauberem Virenscan."""
    from sqlalchemy import func

    from app.core.sql_like import LIKE_ESCAPE, escape_like

    filters = _filters(db, principal, SearchArgs())
    if not words or filters is None:
        return []
    folded = func.hocx_search_fold_imm(DocumentExtraction.plain_text)
    # Schritt 1: Text-Treffer (Trigramm-Index), neueste zuerst, nur interne IDs
    matching = list(db.scalars(
        select(StoredFile.id)
        .select_from(StoredFile)
        .join(DocumentFile, (DocumentFile.stored_file_id == StoredFile.id) & (DocumentFile.role == "original"))
        .join(Document, Document.current_version_id == DocumentFile.document_version_id)
        .join(DocumentExtraction, DocumentExtraction.document_version_id == DocumentFile.document_version_id)
        .where(StoredFile.tenant_id == principal.tenant_id, Document.tenant_id == principal.tenant_id,
               Document.source_kind == "upload", StoredFile.scan_status == "clean", DocumentExtraction.plain_text.is_not(None),
               *(folded.like(func.concat("%", func.hocx_search_fold(escape_like(word)), "%"), escape=LIKE_ESCAPE) for word in words))
        .order_by(StoredFile.created_at.desc(), StoredFile.id.desc())
        .limit(_TEXT_MATCH_CAP)
    ))
    # Schritt 2: Rechte im SQL (wie verify), danach erst die Seite
    visible = _visible_ids(db, filters, principal, matching)
    page = [stored_file_id for stored_file_id in matching if stored_file_id in visible][offset: offset + limit]
    if not page:
        return []
    rows = {row.id: row for row in db.execute(
        select(StoredFile.id, StoredFile.public_id, StoredFile.original_name, StoredFile.created_at, DocumentExtraction.plain_text,
               DocumentExtraction.ocr_applied)
        .select_from(StoredFile)
        .join(DocumentFile, (DocumentFile.stored_file_id == StoredFile.id) & (DocumentFile.role == "original"))
        .join(Document, Document.current_version_id == DocumentFile.document_version_id)
        .join(DocumentExtraction, DocumentExtraction.document_version_id == DocumentFile.document_version_id)
        .where(StoredFile.tenant_id == principal.tenant_id, Document.tenant_id == principal.tenant_id, StoredFile.id.in_(page))
    ).all()}
    ordered = [rows[stored_file_id] for stored_file_id in page if stored_file_id in rows]
    allowed = verify(db, principal, [row.public_id for row in ordered])
    return [TextHit(file_id=row.public_id, name=row.original_name, created_at=row.created_at, text=row.plain_text,
                    ocr_applied=bool(row.ocr_applied))
            for row in ordered if row.public_id in allowed]
