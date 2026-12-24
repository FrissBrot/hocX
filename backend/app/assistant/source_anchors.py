"""Fundstellen der Quellen-Chips (hocX 1.19, «Quellen markieren»).

Die Werkzeuge merken sich je Quelle Rohtext-Kandidaten (``claude_access/source_anchor.py``). Nach der
Antwort wählt hocX hier **lokal** die Stelle, auf die sich die angezeigte Antwort stützt:

1. je Kandidat die Sätze (nie über eine Zeile hinaus),
2. Punkte je Satz = Wörter (ab 4 Zeichen, Zahlen ab 2) der angezeigten Antwort, die im Satz stehen,
   plus Suchwörter des Werkzeugs (``focus``),
3. der beste Satz wird zum wörtlichen Ausschnitt (``quote``, höchstens ``QUOTE_MAX`` Zeichen, ein
   Stück des Rohtexts - nie vom Modell, nie pseudonymisiert); ohne jede Überdeckung kein Ausschnitt.

Dazu bei Dateien die Seite (aus den Blöcken der Extraktion, falls die Quelle Seiten kennt) und der
relative Pfad der PDF-Fassung (bzw. des PDF-Originals), nur wenn die Person sie öffnen darf (dieselbe
Regel wie der Dateien-Tab: ``mark_restricted_exports``). Ausschnitte nie loggen.
"""
from __future__ import annotations

import re
import unicodedata
import uuid
from typing import Any

from sqlalchemy import select
from sqlalchemy.orm import Session

QUOTE_MAX = 160
_TOKEN = re.compile(r"\w+", re.UNICODE)
# Linear (Security-Review 1.19: kein Rückverfolgen); Zeilen ohne Satzzeichen (Überschrift, Listenpunkt) zählen als Satz
_SENTENCE = re.compile(r"[^.!?;\n]+[.!?;]*")
# Platzhalter der Pseudonymisierung (sichtbar oder intern) haben in einem Anker nichts zu suchen - die
# Muster kommen aus ANON (neue Platzhalter-Arten gelten damit automatisch); dazu jede eckige Klammer mit Nummer
_GENERIC_PLACEHOLDER = re.compile(r"\[\s*[^\[\]\d]{2,30}\s+\d{1,6}\s*\]|[\ue000-\uf8ff]")


def _has_placeholder(text: str) -> bool:
    from app.claude_access.anon import _SENTINELS, _VISIBLE

    return bool(_VISIBLE.search(text) or _SENTINELS.search(text) or _GENERIC_PLACEHOLDER.search(text))
_STOP = frozenset({"aber", "alle", "auch", "beim", "dann", "dass", "denn", "dies", "diese", "einem", "einen", "einer", "eine",
                   "haben", "nach", "noch", "oder", "sein", "sich", "sind", "über", "uber", "und", "vom", "von", "wird", "wurde",
                   "wurden", "with", "that", "this", "from", "have", "pour", "dans", "avec", "sont", "nella", "della", "sono"})


def _fold(value: str) -> str:
    return "".join(char for char in unicodedata.normalize("NFKD", value.casefold()) if not unicodedata.combining(char))


def _tokens(text: str) -> set[str]:
    return {token for token in _TOKEN.findall(_fold(text))
            if token not in _STOP and (len(token) >= 4 or (token.isdigit() and len(token) >= 2))}


def _sentences(text: str):
    for match in _SENTENCE.finditer(text):
        piece = match.group(0)
        lead = len(piece) - len(piece.lstrip())
        stripped = piece.strip()
        if len(stripped) >= 3:
            yield match.start() + lead, stripped


def _trim(sentence: str, needles: list[str]) -> str:
    """Höchstens ``QUOTE_MAX`` Zeichen, wörtlich, um das erste passende Wort, an Wortgrenzen."""
    if len(sentence) <= QUOTE_MAX:
        return sentence
    folded = _fold(sentence)
    positions = [folded.find(needle) for needle in needles if needle]
    hits = [position for position in positions if position >= 0 and len(folded) == len(sentence)]
    start = max(0, min(hits) - 40) if hits else 0
    end = min(len(sentence), start + QUOTE_MAX)
    if start > 0:
        space = sentence.find(" ", start)
        start = space + 1 if 0 <= space < end else start
    if end < len(sentence):
        space = sentence.rfind(" ", start, end)
        end = space if space > start else end
    return sentence[start:end].strip(" ,:;-–")


def choose(anchor: Any, answer: str) -> dict[str, Any] | None:
    """Stelle zu einer Quelle (rein, ohne Datenbank). ``anchor`` wie von ``source_anchor.attach``."""
    if not isinstance(anchor, dict) or not isinstance(anchor.get("candidates"), list):
        return None
    wanted = _tokens(answer or "")
    focus = [_fold(word) for word in anchor.get("focus") or [] if isinstance(word, str) and len(word) >= 3]
    best: tuple[float, dict, str] | None = None
    for item in anchor["candidates"]:
        if not isinstance(item, dict) or not isinstance(item.get("text"), str):
            continue
        for _start, sentence in _sentences(item["text"]):
            own = _tokens(sentence)
            folded = _fold(sentence)
            score = len(own & wanted) + sum(2 for word in focus if word in folded)
            if score > 0 and (best is None or score > best[0]):
                best = (score, item, sentence)
    locators = ("block", "element", "field", "entry")
    if best is None:
        # Ohne Überdeckung: nur eine eindeutige Stelle (z. B. der Block eines Suchtreffers) ohne Ausschnitt
        only = [item for item in anchor["candidates"] if isinstance(item, dict)]
        if len(only) == 1 and anchor.get("kind") == "protocol":
            return {key: only[0][key] for key in locators if isinstance(only[0].get(key), str)} or None
        return None
    _score, item, sentence = best
    needles = [token for token in _TOKEN.findall(_fold(sentence)) if token in wanted] + focus
    quote = _trim(sentence, needles)
    mark: dict[str, Any] = {key: item[key] for key in locators if isinstance(item.get(key), str)}
    if quote and not _has_placeholder(quote) and quote in item["text"]:
        mark["quote"] = quote
    if isinstance(item.get("file"), str):
        mark["file"] = item["file"]
    return mark or None


def _block_text(block: dict[str, Any]) -> str:
    kind = block.get("type")
    if kind in ("heading", "paragraph"):
        return str(block.get("text") or "")
    if kind == "list":
        return "\n".join(str(item.get("text") or "") for item in block.get("items") or [] if isinstance(item, dict))
    if kind == "table":
        return "\n".join(" ".join(str(cell) for cell in row) for row in block.get("rows") or [] if isinstance(row, list))
    return ""


def page_of(content: Any, quote: str) -> int | None:
    """Seite (1-basiert) des Blocks, in dem der Ausschnitt steht - nur, wenn die Quelle Seiten kennt (PDF)."""
    if not isinstance(content, dict) or not quote:
        return None
    needle = " ".join(_fold(quote).split())
    for block in content.get("blocks") or []:
        if not isinstance(block, dict) or not isinstance(block.get("page"), int):
            continue
        if needle in " ".join(_fold(_block_text(block)).split()):
            return block["page"]
    return None


def _file_target(db: Session, user, file_id: str, quote: str | None) -> dict[str, Any]:
    """PDF-Pfad und Seite einer Datei-Quelle - Mandant der Person, Regel des Dateien-Tabs."""
    from app.models import Document, DocumentExtraction, DocumentFile, StoredFile
    from app.services import document_read_service
    from app.services.document_read_service import FILE_ROLE_ORIGINAL, file_url

    try:
        public_id = uuid.UUID(file_id)
    except ValueError:
        return {}
    stored = db.scalar(select(StoredFile).where(StoredFile.public_id == public_id, StoredFile.tenant_id == user.current_tenant_id))
    from app.services.media_kind import is_gallery_media_mime

    # Bilder/Videos haben keine PDF-Fassung (Bild mit Texterkennung öffnet die Fotoansicht)
    if stored is None or is_gallery_media_mime(stored.mime_type):
        return {}
    summary = document_read_service.summaries_for_files(db, user.current_tenant_id, [stored.id]).get(stored.id)
    if summary is None:
        return {}

    class _Item:  # Form, die mark_restricted_exports erwartet (wie FileOverviewItem)
        def __init__(self) -> None:
            self.id = public_id
            self.document = summary

    document_read_service.mark_restricted_exports(db, user, [_Item()])
    if summary.view_restricted:
        return {}
    row = db.execute(
        select(Document, DocumentFile.document_version_id)
        .join(DocumentFile, DocumentFile.document_version_id == Document.current_version_id)
        .where(DocumentFile.stored_file_id == stored.id, DocumentFile.role == FILE_ROLE_ORIGINAL,
               Document.tenant_id == user.current_tenant_id, Document.source_kind == "upload")
        .order_by(Document.id)
        .limit(1)
    ).first()
    pdf = summary.pdf_url
    if pdf is None and stored.mime_type == "application/pdf" and row is not None:
        from app.models import DocumentVersion

        version = db.get(DocumentVersion, row[1])
        pdf = file_url(row[0], version, FILE_ROLE_ORIGINAL) if version is not None else None
    result: dict[str, Any] = {"pdf": pdf} if pdf else {}
    if pdf and quote and row is not None:
        content = db.scalar(select(DocumentExtraction.content).where(DocumentExtraction.document_version_id == row[1]))
        page = page_of(content, quote)
        if page is not None:
            result["page"] = page
    return result


def enrich(db: Session, user, sources: list[dict], known: dict[str, dict[str, Any]], answer: str) -> list[dict]:
    """Quellen-Chips mit Fundstelle (``anchor``) und bei Dateien PDF-Pfad (``pdf``). ``known``: die
    gemerkten Quellen der Frage (``AssistantPrincipal.sources``); ``answer``: angezeigter Klartext."""
    result = []
    for source in sources:
        entry = dict(source)
        raw = (known.get(str(source.get("id"))) or {}).get("anchor")
        mark = (choose(raw, answer) if raw else None) or {}
        file_id = mark.pop("file", None)
        if isinstance(raw, dict) and raw.get("kind") == "file":
            # Datei ohne passenden Satz: trotzdem die PDF-Fassung öffnen (ohne Stelle)
            if not isinstance(file_id, str):
                file_id = next((item.get("file") for item in raw.get("candidates") or []
                                if isinstance(item, dict) and isinstance(item.get("file"), str)), None)
            target = _file_target(db, user, file_id, mark.get("quote")) if isinstance(file_id, str) else {}
            if target.get("pdf"):
                entry["pdf"] = target["pdf"]
            if target.get("page"):
                mark["page"] = target["page"]
        if mark:
            entry["anchor"] = mark
        result.append(entry)
    return result
