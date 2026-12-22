"""Volltextsuche in Dateitexten für die globale Suche (hocX 1.19, Paket B).

Textschicht ist die Extraktion der aktuellen Dokumentversion (``document_extraction.plain_text``,
OCR für gescannte PDFs und Bilder aus Dateien/Abgaben), Index ``search_vector`` (Migration 1960,
Konfiguration ``simple`` über ``hocx_search_fold`` - gleich für alle UI-Sprachen). Gesucht wird mit
Präfixen («rechn» findet «Rechnung»), alle Wörter müssen vorkommen.

Rechte (nur Treffer, die die Person auch öffnen darf), dreistufig:
1. Kandidaten nur aus dem eigenen Mandanten, nur Upload-Dokumente (keine Protokollexporte), nur
   Originale mit sauberem Virenscan, nicht im Papierkorb.
2. Dieselbe Abfrage wie die Dateiliste bzw. die Dateien-Gruppe der globalen Suche
   (``FileService.list_tenant_files`` mit Reichweite «nur zugewiesene» Abgaben und Protokollregel),
   Dokumente nur mit ``files.read``, Bilder nur mit ``photos.read``.
3. Je Treffer die Zugriffsregel des Dokuments (``document_read_service.get_document_for_user``:
   Klassifizierung, Abgabebox mit ``submissions.read`` und Prüfer-Zuweisung, Belege nie).
Der Auszug kommt nur aus Dateien, die alle drei Stufen bestehen.
"""

from __future__ import annotations

import re
import uuid
from dataclasses import dataclass

from fastapi import HTTPException
from sqlalchemy import func, select, text
from sqlalchemy.exc import DataError
from sqlalchemy.orm import Session

from app.core.permissions import P
from app.core.security import CurrentUser
from app.models import StoredFile
from app.models.document_entities import DOCUMENT_SOURCE_UPLOAD, FILE_ROLE_ORIGINAL, Document, DocumentExtraction, DocumentFile

# Gleich wie Migration 1960 (_MAX_CHARS): so viele Zeichen je Text gehen in den Index
MAX_INDEXED_CHARS = 300_000
MAX_TERMS = 6
# Kandidaten je Suche (danach Rechteprüfung) und Textlänge für den Auszug
CANDIDATES = 40
# Neueste Treffer, unter denen bewertet wird; Präfixe kürzer als MIN_PREFIX werden nicht gesucht
RANK_POOL = 500
MIN_PREFIX = 3
EXCERPT_SOURCE_CHARS = 100_000
EXCERPT_WIDTH = 160
# Nur Buchstaben und Ziffern (Unicode) - kein Operator der tsquery-Syntax kann durchrutschen
_WORD = re.compile(r"[^\W_]{2,}", re.UNICODE)


@dataclass(frozen=True)
class TextHit:
    id: uuid.UUID
    name: str
    is_image: bool
    is_video: bool
    context: str
    excerpt: str


def query_terms(query: str) -> list[str]:
    seen: list[str] = []
    for word in _WORD.findall(query or ""):
        if word.casefold() not in (item.casefold() for item in seen):
            seen.append(word)
    return seen[:MAX_TERMS]


def folded_terms(db: Session, words: list[str]) -> list[str]:
    """Wörter wie der Index gefaltet (hocx_search_fold) und danach auf Buchstaben/Ziffern reduziert:
    unaccent macht aus manchen Zeichen erst Satzzeichen (⑴ -> «(1)», ː -> «:»), die sonst als
    tsquery-Syntax gälten (Security-Review B). Präfixe unter MIN_PREFIX Zeichen fallen weg."""
    if not words:
        return []
    rows = db.execute(
        text("SELECT regexp_replace(public.hocx_search_fold(t.w), '[^[:alnum:]]+', '', 'g') "
             "FROM unnest(CAST(:words AS text[])) WITH ORDINALITY AS t(w, pos) ORDER BY t.pos"),
        {"words": words},
    ).scalars().all()
    cleaned: list[str] = []
    for word in rows:
        if word and len(word) >= MIN_PREFIX and word not in cleaned:
            cleaned.append(word)
    return cleaned


def tsquery_text(words: list[str]) -> str | None:
    """Präfixsuche, alle Wörter (``wort1:* & wort2:*``) - nur bereits bereinigte Wörter
    (folded_terms: nur Buchstaben und Ziffern)."""
    if not words:
        return None
    return " & ".join(f"{word}:*" for word in words)


def _candidates(db: Session, tenant_id: int, query_text: str, *, limit: int) -> list[tuple[int, uuid.UUID]]:
    tsquery = func.to_tsquery("simple", query_text)
    # Kurze Präfixe treffen viele Texte: erst die neuesten Treffer begrenzen, dann bewerten
    # (ts_rank liest jeden Vektor) - Security-Review B, Last
    matches = (
        select(StoredFile.id.label("stored_file_id"), StoredFile.public_id, StoredFile.created_at,
               DocumentExtraction.search_vector)
        .select_from(DocumentExtraction)
        .join(DocumentFile, (DocumentFile.document_version_id == DocumentExtraction.document_version_id)
              & (DocumentFile.role == FILE_ROLE_ORIGINAL))
        .join(Document, Document.current_version_id == DocumentFile.document_version_id)
        .join(StoredFile, StoredFile.id == DocumentFile.stored_file_id)
        .where(
            Document.tenant_id == tenant_id,
            StoredFile.tenant_id == tenant_id,
            Document.source_kind == DOCUMENT_SOURCE_UPLOAD,
            StoredFile.scan_status == "clean",
            StoredFile.deleted_at.is_(None),
            DocumentExtraction.search_vector.op("@@")(tsquery),
        )
        .order_by(StoredFile.created_at.desc(), StoredFile.id.desc())
        .limit(RANK_POOL)
        .subquery()
    )
    rows = db.execute(
        select(matches.c.stored_file_id, matches.c.public_id)
        .order_by(func.ts_rank(matches.c.search_vector, tsquery).desc(), matches.c.created_at.desc(), matches.c.stored_file_id.desc())
        .limit(limit)
    ).all()
    return [(row.stored_file_id, row.public_id) for row in rows]


def _texts(db: Session, tenant_id: int, stored_file_ids: list[int]) -> dict[int, str]:
    rows = db.execute(
        select(DocumentFile.stored_file_id, func.left(DocumentExtraction.plain_text, EXCERPT_SOURCE_CHARS))
        .select_from(DocumentExtraction)
        .join(DocumentFile, (DocumentFile.document_version_id == DocumentExtraction.document_version_id)
              & (DocumentFile.role == FILE_ROLE_ORIGINAL))
        .join(Document, Document.current_version_id == DocumentFile.document_version_id)
        .where(DocumentFile.stored_file_id.in_(stored_file_ids), Document.tenant_id == tenant_id)
    ).all()
    return {stored_file_id: text or "" for stored_file_id, text in rows}


def _document_ids(db: Session, tenant_id: int, stored_file_ids: list[int]) -> dict[int, uuid.UUID]:
    return dict(db.execute(
        select(DocumentFile.stored_file_id, Document.public_id)
        .join(Document, Document.current_version_id == DocumentFile.document_version_id)
        .where(DocumentFile.stored_file_id.in_(stored_file_ids), DocumentFile.role == FILE_ROLE_ORIGINAL,
               Document.tenant_id == tenant_id, Document.source_kind == DOCUMENT_SOURCE_UPLOAD)
    ).all())


def search(db: Session, user: CurrentUser, query: str, *, limit: int = 5) -> list[TextHit]:
    from app.claude_access.search_text import excerpt
    from app.services import context_visibility_service, document_read_service
    from app.services.access_service import AccessService
    from app.services.file_service import FileService

    tenant_id = user.current_tenant_id
    documents, images = user.can(P.FILES_READ), user.can(P.PHOTOS_READ)
    if tenant_id is None or not (documents or images):
        return []
    words = query_terms(query)
    query_text = tsquery_text(folded_terms(db, words))
    if query_text is None:
        return []
    try:
        with db.begin_nested():
            candidates = _candidates(db, tenant_id, query_text, limit=CANDIDATES)
    except DataError:
        # Sicherheitsnetz: eine unerwartet ungültige tsquery ergibt «keine Treffer», nie einen 500
        return []
    if not candidates:
        return []
    internal = {public_id: internal_id for internal_id, public_id in candidates}
    items = FileService().list_tenant_files(
        db, tenant_id, limit=len(candidates), file_ids=list(internal),
        exclude_images=not images, only_images=not documents,
        readable_assignment_ids=context_visibility_service.readable_assignment_ids(db, user),
        protocol_scope=AccessService().protocol_read_scope(db, user),
    )
    by_id = {item.id: item for item in items}
    document_ids = _document_ids(db, tenant_id, [internal[item.id] for item in items])
    allowed = []
    for _internal_id, public_id in candidates:  # Reihenfolge der Bewertung
        item = by_id.get(public_id)
        if item is None:
            continue
        document_id = document_ids.get(internal[public_id])
        if document_id is None:
            continue
        try:
            document_read_service.get_document_for_user(db, user, document_id)
        except HTTPException:
            continue
        allowed.append(item)
        if len(allowed) >= limit:
            break
    texts = _texts(db, tenant_id, [internal[item.id] for item in allowed])
    return [
        TextHit(
            id=item.id, name=item.original_name, is_image=item.is_image, is_video=item.is_video,
            context=item.origin_tag or item.ref_label or "",
            excerpt=excerpt(texts.get(internal[item.id], ""), words, width=EXCERPT_WIDTH),
        )
        for item in allowed
    ]
