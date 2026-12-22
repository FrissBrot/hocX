"""Volltextsuche in Dateitexten für die globale Suche (hocX 1.19, Paket B).

Textschicht ist die Extraktion der aktuellen Dokumentversion (``document_extraction.plain_text``,
OCR für gescannte PDFs und Bilder aus Dateien/Abgaben), Index ``search_vector`` (Migration 1960,
Konfiguration ``simple`` über ``hocx_search_fold`` - gleich für alle UI-Sprachen). Gesucht wird mit
Präfixen («rechn» findet «Rechnung»), alle Wörter müssen vorkommen. Umlaute wie in der Namenssuche
(``hocx_search_terms``): «Müller», «Mueller» und «Muller» finden einander (Schreibweisen je Wort mit
ODER, ``term_groups``). Findet die Präfixsuche nichts, sucht hocX einmal Teilwörter («weekend» in
«Arbeitsweekend», ``_infix_candidates``) - nur in den Wörtern des Index, mit Zeitgrenze und Limit.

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
# Schreibweisen je Wort (ä=ae=a wie hocx_search_terms): höchstens so viele
MAX_VARIANTS = 3
_UMLAUT_SPELLING = str.maketrans({"ä": "ae", "ö": "oe", "ü": "ue", "Ä": "Ae", "Ö": "Oe", "Ü": "Ue"})
_AE_SPELLING = re.compile(r"([aou])e")
# Teilwort-Suche (nur ohne Präfix-Treffer): Zeitgrenze, damit ein grosser Bestand die Suche nicht aufhält
INFIX_TIMEOUT_MS = 800
# Teilwörter erst ab dieser Länge (kürzere treffen fast jeden Text) und höchstens so oft je Person und Minute
MIN_INFIX = 4
INFIX_PER_MINUTE = 20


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


def _fold_each(db: Session, values: list[str]) -> list[str]:
    """Wie ``folded_terms``, aber je Eingabe genau ein Ergebnis (Reihenfolge, leere bleiben)."""
    if not values:
        return []
    return [value or "" for value in db.execute(
        text("SELECT regexp_replace(public.hocx_search_fold(t.w), '[^[:alnum:]]+', '', 'g') "
             "FROM unnest(CAST(:words AS text[])) WITH ORDINALITY AS t(w, pos) ORDER BY t.pos"),
        {"words": values},
    ).scalars().all()]


def term_groups(db: Session, words: list[str]) -> list[list[str]]:
    """Je Suchwort die Schreibweisen (gefaltet, nur Buchstaben/Ziffern wie ``folded_terms``): das Wort
    selbst, mit «ae/oe/ue» statt Umlaut und mit «a/o/u» statt «ae/oe/ue». Der Index faltet «ü» zu «u»
    (unaccent), darum findet «Mueller» so «Müller» und «Müller» auch «Mueller». Wörter unter
    MIN_PREFIX Zeichen fallen weg, doppelte Gruppen auch."""
    if not words:
        return []
    folded = _fold_each(db, [variant for word in words for variant in (word, word.translate(_UMLAUT_SPELLING))])
    groups: list[list[str]] = []
    for index in range(len(words)):
        plain_form, spelled = folded[2 * index], folded[2 * index + 1]
        variants: list[str] = []
        for variant in (plain_form, spelled, _AE_SPELLING.sub(r"\1", plain_form)):
            if variant and len(variant) >= MIN_PREFIX and variant not in variants:
                variants.append(variant)
        if variants and variants[:MAX_VARIANTS] not in groups:
            groups.append(variants[:MAX_VARIANTS])
    return groups


def tsquery_groups(groups: list[list[str]]) -> str | None:
    """Präfixsuche, alle Gruppen, je Gruppe eine der Schreibweisen (``(a:* | b:*) & c:*``) - nur
    bereits bereinigte Wörter (``term_groups``: nur Buchstaben und Ziffern)."""
    parts = [" | ".join(f"{word}:*" for word in group) for group in groups if group]
    if not parts:
        return None
    return " & ".join(part if " " not in part else f"({part})" for part in parts)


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


def _infix_candidates(db: Session, tenant_id: int, groups: list[list[str]], *, limit: int) -> list[tuple[int, uuid.UUID]]:
    """Teilwörter («weekend» in «Arbeitsweekend»): jede Gruppe muss als Teil eines Index-Worts
    vorkommen. Liest nur die Wörter des Index (``unnest(search_vector)``), nicht die Texte; neueste
    zuerst, höchstens ``limit``. Läuft die Abfrage länger als INFIX_TIMEOUT_MS, gibt es keine
    Teilwort-Treffer (die Suche bleibt bei «nichts gefunden»)."""
    from sqlalchemy.exc import OperationalError

    params: dict = {"tenant_id": tenant_id, "limit": limit, "source": DOCUMENT_SOURCE_UPLOAD, "role": FILE_ROLE_ORIGINAL}
    conditions = []
    for index, group in enumerate(groups):
        # Muster nur aus Buchstaben/Ziffern (term_groups) - kein LIKE-Platzhalter aus der Eingabe
        params[f"g{index}"] = [f"%{word}%" for word in group]
        conditions.append(
            f"EXISTS (SELECT 1 FROM unnest(de.search_vector) AS u WHERE u.lexeme LIKE ANY(CAST(:g{index} AS text[])))"  # sql-ok: nur Zähler aus dem Code
        )
    if not conditions:
        return []
    sql = text(
        "SELECT sf.id AS stored_file_id, sf.public_id FROM document_extraction de "
        "JOIN document_file df ON df.document_version_id = de.document_version_id AND df.role = :role "
        "JOIN document d ON d.current_version_id = df.document_version_id "
        "JOIN stored_file sf ON sf.id = df.stored_file_id "
        "WHERE d.tenant_id = :tenant_id AND sf.tenant_id = :tenant_id AND d.source_kind = :source "
        "AND sf.scan_status = 'clean' AND sf.deleted_at IS NULL AND de.search_vector IS NOT NULL AND "
        + " AND ".join(conditions)
        + " ORDER BY sf.created_at DESC, sf.id DESC LIMIT :limit"
    )  # sql-ok: nur feste Bausteine, alle Werte gebunden
    # Savepoint wie photo_search._expand_terms: ein Timeout bricht nur bis hierher zurück (samt SET LOCAL)
    db.execute(text("SAVEPOINT document_text_infix"))
    try:
        db.execute(text(f"SET LOCAL statement_timeout = {int(INFIX_TIMEOUT_MS)}"))  # sql-ok: feste Zahl aus dem Code
        rows = db.execute(sql, params).all()
    except OperationalError:
        db.execute(text("ROLLBACK TO SAVEPOINT document_text_infix"))
        db.execute(text("RELEASE SAVEPOINT document_text_infix"))
        return []
    db.execute(text("SET LOCAL statement_timeout = DEFAULT"))
    db.execute(text("RELEASE SAVEPOINT document_text_infix"))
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


def _allowed(db: Session, user: CurrentUser, tenant_id: int, candidates: list[tuple[int, uuid.UUID]], *, documents: bool,
             images: bool, limit: int) -> tuple[list, dict[uuid.UUID, int]]:
    """Stufen 2 und 3 der Rechte (Dateiliste, Zugriffsregel des Dokuments) in der Reihenfolge der Bewertung."""
    from app.services import context_visibility_service, document_read_service
    from app.services.access_service import AccessService
    from app.services.file_service import FileService

    internal = {public_id: internal_id for internal_id, public_id in candidates}
    if not candidates:
        return [], internal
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
    return allowed, internal


def search(db: Session, user: CurrentUser, query: str, *, limit: int = 5) -> list[TextHit]:
    from app.claude_access.search_text import excerpt
    from app.core.rate_limit import within_limit

    tenant_id = user.current_tenant_id
    documents, images = user.can(P.FILES_READ), user.can(P.PHOTOS_READ)
    if tenant_id is None or not (documents or images):
        return []
    words = query_terms(query)
    groups = term_groups(db, words)
    query_text = tsquery_groups(groups)
    if query_text is None:
        return []
    # query_text enthält nur Buchstaben/Ziffern je Wort (term_groups) - to_tsquery kann daran nicht
    # scheitern (Security-Review B; Testfälle mit den Zeichen, die unaccent in Satzzeichen wandelt)
    candidates = _candidates(db, tenant_id, query_text, limit=CANDIDATES)
    allowed, internal = _allowed(db, user, tenant_id, candidates, documents=documents, images=images, limit=limit)
    # Teilwörter erst, wenn die Person unter den Präfix-Treffern nichts sehen darf - nach der Rechteprüfung,
    # sonst verriete ein verborgener Präfix-Treffer (kein Rückfall) ein Wort aus einem nicht lesbaren Text
    # (Security-Review 1.19). Eigenes Limit je Person: der Rückfall liest alle Index-Wörter des Mandanten.
    if not allowed and any(len(word) >= MIN_INFIX for group in groups for word in group) and within_limit(
            f"document-text-infix:{user.user_id}", limit=INFIX_PER_MINUTE, period_seconds=60):
        candidates = _infix_candidates(db, tenant_id, groups, limit=CANDIDATES)
        allowed, internal = _allowed(db, user, tenant_id, candidates, documents=documents, images=images, limit=limit)
    if not allowed:
        return []
    texts = _texts(db, tenant_id, [internal[item.id] for item in allowed])
    return [
        TextHit(
            id=item.id, name=item.original_name, is_image=item.is_image, is_video=item.is_video,
            context=item.origin_tag or item.ref_label or "",
            excerpt=excerpt(texts.get(internal[item.id], ""), [*words, *(word for group in groups for word in group)], width=EXCERPT_WIDTH),
        )
        for item in allowed
    ]
