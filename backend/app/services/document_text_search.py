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
   (``StoredFileRepository.visible_file_ids`` = Filter von ``list_tenant_files`` mit Reichweite «nur
   zugewiesene» Abgaben und Protokollregel samt Stufe), Dokumente nur mit ``files.read``, Bilder nur mit
   ``photos.read``; dazu die Abgabebox-/Beleg-Regeln von Stufe 3, soweit sie sich in SQL fassen lassen.
3. Je Treffer die Zugriffsregel des Dokuments (``document_read_service.get_document_for_user``:
   Klassifizierung, Abgabebox mit ``submissions.read`` und Prüfer-Zuweisung, Belege nie).
Der Auszug kommt nur aus Dateien, die alle drei Stufen bestehen.

Stufen 1 und 2 stehen in derselben SQL-Abfrage wie die Textsuche, erst danach wird gekürzt (EN-03,
1.19): viele nicht sichtbare Treffer verdrängen keine sichtbaren mehr. Stufe 3 bleibt eine Prüfung je
Treffer; hocX lädt in Portionen nach (``CANDIDATES``), bis die Seite voll ist oder ``MAX_CHECKS``
Treffer geprüft sind (die Stufe der Datei steht schon im SQL). Die Treffer-IDs gehen dafür als Array in die Rechte-Abfrage (zwei Schritte,
robuster Plan auch bei Fehlschätzung der Treffermenge).

Teilwörter laufen über den Trigramm-Index auf dem gefalteten Text (Migration 2070,
``hocx_search_fold_imm(plain_text)``), nicht mehr über alle Index-Wörter. Die Text-Treffer (nur IDs)
liefert ``hocx_document_text_hits`` (SECURITY DEFINER, nur gebundener Mandant), sonst nutzte Postgres
unter RLS keinen der Indizes.
"""

from __future__ import annotations

import re
import uuid
from dataclasses import dataclass
from datetime import datetime

from fastapi import HTTPException
from sqlalchemy import BigInteger, any_, func, literal, or_, select, text
from sqlalchemy.dialects.postgresql import ARRAY
from sqlalchemy.orm import Session

from app.core.permissions import P
from app.core.security import CurrentUser
from app.models import StoredFile
from app.models.document_entities import DOCUMENT_SOURCE_UPLOAD, FILE_ROLE_ORIGINAL, Document, DocumentExtraction, DocumentFile

# Gleich wie Migration 1960 (_MAX_CHARS): so viele Zeichen je Text gehen in den Index
MAX_INDEXED_CHARS = 300_000
MAX_TERMS = 6
# Kandidaten je Portion (danach Einzelprüfung, Stufe 3) und Textlänge für den Auszug
CANDIDATES = 40
# Neueste sichtbare Treffer, unter denen bewertet wird (zugleich Obergrenze der Einzelprüfungen je
# Suche); Präfixe kürzer als MIN_PREFIX werden nicht gesucht
RANK_POOL = 500
# Höchstens so viele Text-Treffer (neueste) gehen in die Rechteprüfung im SQL - über dem Bestand eines
# Vereins; erst darüber könnten ältere sichtbare Treffer fehlen (Last, Security-Review 1.19)
MATCH_CAP = 10_000
# Höchstens so viele Einzelprüfungen (Stufe 3) je Suche: die Stufe steht schon im SQL, Stufe 3 lehnt
# danach nur noch Sonderfälle ab (Security-Review 1.19, Last)
MAX_CHECKS = 4 * CANDIDATES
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
    # Design Nr. 84 (1.19): Angaben unter dem Auszug - Datum, Stufe, Text aus der Texterkennung
    created_at: datetime | None = None
    classification: int = 1
    ocr: bool = False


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


def _hits(tenant_id: int, *conditions):
    """Text-Treffer (Stufe 1): eigener Mandant, Upload-Dokument, aktuelles Original, sauberer Virenscan,
    nicht im Papierkorb."""
    return (
        select(StoredFile.id.label("stored_file_id"), StoredFile.public_id, StoredFile.created_at,
               DocumentExtraction.document_version_id)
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
            *conditions,
        )
    )


@dataclass(frozen=True)
class _Scope:
    """Stufe 2 als SQL (``visible`` liefert zu einer Treffer-Unterabfrage die sichtbaren stored_file.id)."""
    tenant_id: int
    max_level: int | None
    documents: bool
    images: bool
    readable_assignment_ids: set[int] | None
    protocol_scope: object
    submissions: bool
    reviewer_assignment_ids: set[int] | None

    def visible(self, within: list[int]):
        from app.models import FinanceReceipt, SubmissionUpload, SubmissionUploadFile
        from app.repositories.file_repository import StoredFileRepository

        ids = StoredFileRepository().visible_file_ids(
            self.tenant_id, within=within, exclude_images=not self.images, only_images=not self.documents,
            readable_assignment_ids=self.readable_assignment_ids, protocol_scope=self.protocol_scope,
        ).subquery("visible_files")
        from app.services.content_access import stored_file_app_clause

        # Stufe der Datei und ihres Abgabe-Auftrags wie file_classification.file_allows (Stufe 3)
        statement = select(ids.c.id).where(stored_file_app_clause(ids.c.id, self.max_level))
        # Aus Stufe 3 (get_document_for_user / ensure_can_read_stored_file), damit sie nicht erst nach dem
        # Kürzen ausfallen: Belege nie, Abgabebox-Dateien nur mit submissions.read und Prüfer-Zuweisung
        statement = statement.where(
            ~select(FinanceReceipt.id).where(FinanceReceipt.stored_file_id == ids.c.id).exists(),
            ~select(StoredFile.id).where(StoredFile.id == ids.c.id, StoredFile.context_type == "finanzen").exists(),
        )
        submission_file = select(SubmissionUploadFile.id).where(SubmissionUploadFile.stored_file_id == ids.c.id)
        if not self.submissions:
            statement = statement.where(~submission_file.exists())
        elif self.reviewer_assignment_ids is not None:
            statement = statement.where(or_(
                ~submission_file.exists(),
                select(SubmissionUploadFile.id)
                .join(SubmissionUpload, SubmissionUpload.id == SubmissionUploadFile.upload_id)
                .where(SubmissionUploadFile.stored_file_id == ids.c.id,
                       SubmissionUpload.assignment_id.in_(list(self.reviewer_assignment_ids) or [-1]))
                .exists(),
            ))
        return statement


def _scope(db: Session, user: CurrentUser, tenant_id: int, *, documents: bool, images: bool) -> _Scope:
    from app.services import context_visibility_service, file_classification, submission_reviewer_service
    from app.services.access_service import AccessService

    submissions = user.can(P.SUBMISSIONS_READ)
    return _Scope(
        tenant_id=tenant_id, max_level=file_classification.app_cap(user), documents=documents, images=images,
        readable_assignment_ids=context_visibility_service.readable_assignment_ids(db, user),
        protocol_scope=AccessService().protocol_read_scope(db, user),
        submissions=submissions,
        reviewer_assignment_ids=submission_reviewer_service.visible_assignment_ids(db, user) if submissions else None,
    )


def _id_array(ids: list[int]):
    """Liste interner IDs als ein gebundenes Array (``= ANY(...)``): Postgres kennt die Anzahl genau und
    plant Hash-/Index-Zugriffe - die Treffer-Schätzung von Trigramm-Abfragen liegt oft weit daneben."""
    return literal(list(ids), ARRAY(BigInteger))


def _text_hits_sql(tsquery: bool, fold: bool) -> str:
    """Aufruf von ``hocx_document_text_hits`` (Migration 2070): ``fold`` faltet die Muster wie den Text
    (Connector: freie Wörter, schon mit ``escape_like`` maskiert)."""
    patterns = ("ARRAY(SELECT concat('%', public.hocx_search_fold(t.w), '%') "
                "FROM unnest(CAST(:patterns AS text[])) WITH ORDINALITY AS t(w, pos) ORDER BY t.pos)"
                if fold else "CAST(:patterns AS text[])")
    query = "to_tsquery('simple', :tsquery)" if tsquery else "CAST(NULL AS tsquery)"
    return (f"SELECT public.hocx_document_text_hits(:tenant_id, {query}, {patterns}, "  # sql-ok: nur feste Bausteine
            "CAST(:groups AS integer[]), :limit)")


def text_hit_ids(db: Session, tenant_id: int, *, tsquery_text: str | None = None, groups: list[list[str]] | None = None,
                 fold: bool = False, limit: int = MATCH_CAP) -> list[int]:
    """Stufe 1 (nur interne IDs, neueste zuerst): Präfix-Suche (``tsquery_text``) und/oder Teilstring-Gruppen
    (je Gruppe eine Schreibweise, alle Gruppen). Läuft als SECURITY DEFINER, weil Postgres unter RLS
    weder den GIN- noch den Trigramm-Index nutzt (nicht-LEAKPROOF-Operatoren, Migration 2070); die
    Funktion liefert nur IDs des gebundenen Mandanten, die Rechte prüft der Aufrufer danach."""
    patterns: list[str] = []
    group_ids: list[int] = []
    for index, group in enumerate(groups or []):
        for word in group:
            patterns.append(word if fold else f"%{word}%")
            group_ids.append(index)
    if tsquery_text is None and not patterns:
        return []
    return list(db.scalars(text(_text_hits_sql(tsquery_text is not None, fold)), {
        "tenant_id": tenant_id, "tsquery": tsquery_text, "patterns": patterns, "groups": group_ids, "limit": limit,
    }))


def _visible_ids(db: Session, scope: _Scope, *, tsquery_text: str | None = None, groups: list[list[str]] | None = None) -> list[int]:
    """Stufe 1 (``text_hit_ids``, höchstens MATCH_CAP) und danach Stufe 2 im SQL - in zwei Schritten, mit
    den IDs als Array: eine Fehlschätzung der Treffermenge ergibt so keinen quadratischen Plan.
    Ergebnis in der Reihenfolge der Treffer (neueste zuerst)."""
    ids = text_hit_ids(db, scope.tenant_id, tsquery_text=tsquery_text, groups=groups)
    if not ids:
        return []
    visible = set(db.scalars(scope.visible(ids)))
    return [stored_file_id for stored_file_id in ids if stored_file_id in visible]


def _candidates(db: Session, scope: _Scope, query_text: str) -> list[tuple[int, uuid.UUID]]:
    """Präfix-Treffer (GIN auf search_vector) -> sichtbar (Stufe 2) -> neueste RANK_POOL -> bewertet
    (ts_rank liest jeden Vektor, darum erst begrenzen; Security-Review B, Last)."""
    tsquery = func.to_tsquery("simple", query_text)
    pool = _visible_ids(db, scope, tsquery_text=query_text)[:RANK_POOL]
    if not pool:
        return []
    rows = db.execute(
        _hits(scope.tenant_id, StoredFile.id == any_(_id_array(pool)))
        .with_only_columns(StoredFile.id, StoredFile.public_id)
        .order_by(func.ts_rank(DocumentExtraction.search_vector, tsquery).desc(), StoredFile.created_at.desc(), StoredFile.id.desc())
    ).all()
    return [(row.id, row.public_id) for row in rows]


def _infix_candidates(db: Session, scope: _Scope, groups: list[list[str]]) -> list[tuple[int, uuid.UUID]]:
    """Teilwörter («weekend» in «Arbeitsweekend»): jede Gruppe muss als Teil des Texts vorkommen
    (Trigramm-Index auf dem gefalteten Text, Migration 2070); nur sichtbare (Stufe 2), neueste zuerst,
    höchstens RANK_POOL. Läuft die Suche länger als INFIX_TIMEOUT_MS, gibt es keine Teilwort-Treffer
    (die Suche bleibt bei «nichts gefunden»)."""
    from sqlalchemy.exc import OperationalError

    if not groups:
        return []
    # Savepoint wie photo_search._expand_terms: ein Timeout bricht nur bis hierher zurück (samt SET LOCAL)
    db.execute(text("SAVEPOINT document_text_infix"))
    try:
        db.execute(text(f"SET LOCAL statement_timeout = {int(INFIX_TIMEOUT_MS)}"))  # sql-ok: feste Zahl aus dem Code
        pool = _visible_ids(db, scope, groups=groups)[:RANK_POOL]
        rows = db.execute(select(StoredFile.id, StoredFile.public_id).where(StoredFile.id == any_(_id_array(pool)))).all() if pool else []
    except OperationalError:
        db.execute(text("ROLLBACK TO SAVEPOINT document_text_infix"))
        db.execute(text("RELEASE SAVEPOINT document_text_infix"))
        return []
    db.execute(text("SET LOCAL statement_timeout = DEFAULT"))
    db.execute(text("RELEASE SAVEPOINT document_text_infix"))
    public_ids = {row.id: row.public_id for row in rows}
    return [(stored_file_id, public_ids[stored_file_id]) for stored_file_id in pool if stored_file_id in public_ids]


def _texts(db: Session, tenant_id: int, stored_file_ids: list[int]) -> dict[int, tuple[str, bool]]:
    rows = db.execute(
        select(DocumentFile.stored_file_id, func.left(DocumentExtraction.plain_text, EXCERPT_SOURCE_CHARS), DocumentExtraction.ocr_applied)
        .select_from(DocumentExtraction)
        .join(DocumentFile, (DocumentFile.document_version_id == DocumentExtraction.document_version_id)
              & (DocumentFile.role == FILE_ROLE_ORIGINAL))
        .join(Document, Document.current_version_id == DocumentFile.document_version_id)
        .where(DocumentFile.stored_file_id.in_(stored_file_ids), Document.tenant_id == tenant_id)
    ).all()
    return {stored_file_id: (text or "", bool(ocr)) for stored_file_id, text, ocr in rows}


def _document_ids(db: Session, tenant_id: int, stored_file_ids: list[int]) -> dict[int, uuid.UUID]:
    return dict(db.execute(
        select(DocumentFile.stored_file_id, Document.public_id)
        .join(Document, Document.current_version_id == DocumentFile.document_version_id)
        .where(DocumentFile.stored_file_id.in_(stored_file_ids), DocumentFile.role == FILE_ROLE_ORIGINAL,
               Document.tenant_id == tenant_id, Document.source_kind == DOCUMENT_SOURCE_UPLOAD)
    ).all())


def _allowed(db: Session, user: CurrentUser, scope: _Scope, candidates: list[tuple[int, uuid.UUID]], *,
             limit: int) -> tuple[list, dict[uuid.UUID, int]]:
    """Stufe 2 noch einmal über die Dateiliste (liefert die Anzeige) und Stufe 3 (Zugriffsregel des
    Dokuments) in der Reihenfolge der Bewertung."""
    from app.services import document_read_service
    from app.services.file_service import FileService

    tenant_id = scope.tenant_id
    internal = {public_id: internal_id for internal_id, public_id in candidates}
    if not candidates:
        return [], internal
    items = FileService().list_tenant_files(
        db, tenant_id, limit=len(candidates), file_ids=list(internal),
        exclude_images=not scope.images, only_images=not scope.documents,
        readable_assignment_ids=scope.readable_assignment_ids, protocol_scope=scope.protocol_scope,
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


def _fill(db: Session, user: CurrentUser, scope: _Scope, candidates: list[tuple[int, uuid.UUID]], *,
          limit: int) -> tuple[list, dict[uuid.UUID, int]]:
    """Sichtbare Kandidaten (Stufe 2 schon im SQL) portionenweise durch Stufe 3, bis ``limit`` Treffer
    stehen oder alle geprüft sind (höchstens MAX_CHECKS; EN-03: Nachladen statt Kürzen)."""
    allowed: list = []
    internal: dict[uuid.UUID, int] = {}
    for start in range(0, min(len(candidates), MAX_CHECKS), CANDIDATES):
        found, mapping = _allowed(db, user, scope, candidates[start:start + CANDIDATES], limit=limit - len(allowed))
        allowed.extend(found)
        internal.update(mapping)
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
    scope = _scope(db, user, tenant_id, documents=documents, images=images)
    # query_text enthält nur Buchstaben/Ziffern je Wort (term_groups) - to_tsquery kann daran nicht
    # scheitern (Security-Review B; Testfälle mit den Zeichen, die unaccent in Satzzeichen wandelt)
    allowed, internal = _fill(db, user, scope, _candidates(db, scope, query_text), limit=limit)
    # Teilwörter erst, wenn die Person unter den Präfix-Treffern nichts sehen darf - nach der Rechteprüfung,
    # sonst verriete ein verborgener Präfix-Treffer (kein Rückfall) ein Wort aus einem nicht lesbaren Text
    # (Security-Review 1.19). Eigenes Limit je Person: der Rückfall durchsucht die Texte des Mandanten.
    if not allowed and any(len(word) >= MIN_INFIX for group in groups for word in group) and within_limit(
            f"document-text-infix:{user.user_id}", limit=INFIX_PER_MINUTE, period_seconds=60):
        allowed, internal = _fill(db, user, scope, _infix_candidates(db, scope, groups), limit=limit)
    if not allowed:
        return []
    texts = _texts(db, tenant_id, [internal[item.id] for item in allowed])
    return [
        TextHit(
            id=item.id, name=item.original_name, is_image=item.is_image, is_video=item.is_video,
            context=item.origin_tag or item.ref_label or "",
            excerpt=excerpt(texts.get(internal[item.id], ("", False))[0], [*words, *(word for group in groups for word in group)], width=EXCERPT_WIDTH),
            created_at=item.created_at, classification=item.classification, ocr=texts.get(internal[item.id], ("", False))[1],
        )
        for item in allowed
    ]
