"""Word-/PDF-Import (Parser-Dienst): nur die Rohstruktur aus python-docx bzw. pdfplumber.

Die Heuristik (Datum, Abschnitte, Tabellenrollen) bleibt in ``services/word_import_service.py`` und
arbeitet auf dieser Rohstruktur - so öffnet nur der Parser-Dienst die Datei, und das Ergebnis ist
reines JSON (Text, Zahlen, Listen).

docx: ``items`` in Lesereihenfolge, je Absatz ``{"t": "p", "text", "style", "md"}``, je Tabelle
``{"t": "table", "rows": [[Zelltext, ...], ...]}``.
pdf: ``items`` je Seite nach Position sortiert, ``{"t": "line", "page", "top", "text", "size"}`` bzw.
``{"t": "table", "page", "top", "rows"}``, dazu ``body_size`` (häufigste Schriftgrösse).
"""

from __future__ import annotations

import re
from collections import Counter
from io import BytesIO
from typing import Any

from app.parser.ops.images import OpError, Result

# Obergrenzen der Rohstruktur (ein Protokoll hat wenige hundert Absätze)
MAX_ITEMS = 20_000
MAX_CELLS = 200_000
MAX_TEXT = 100_000

_MARKDOWN_ESCAPE_PATTERN = re.compile(r"([\\*_`\[\]])")


def _markdown_escape(text: str) -> str:
    return _MARKDOWN_ESCAPE_PATTERN.sub(r"\\\1", text)


def _run_format_segments(paragraph) -> list[tuple[str, bool, bool]]:
    """Fasst aufeinanderfolgende Runs mit gleicher Fett/Kursiv-Auszeichnung zusammen (Word teilt
    gleich formatierten Text oft in mehrere Runs)."""
    segments: list[tuple[str, bool, bool]] = []
    for run in paragraph.runs:
        text = run.text
        if not text:
            continue
        bold, italic = bool(run.bold), bool(run.italic)
        if segments and segments[-1][1] == bold and segments[-1][2] == italic:
            segments[-1] = (segments[-1][0] + text, bold, italic)
        else:
            segments.append((text, bold, italic))
    return segments


def _wrap_markdown_segment(text: str, bold: bool, italic: bool) -> str:
    if not (bold or italic) or not text.strip():
        return text
    leading = text[: len(text) - len(text.lstrip())]
    trailing = text[len(text.rstrip()):]
    core = text.strip()
    marker = "***" if bold and italic else ("**" if bold else "*")
    return f"{leading}{marker}{core}{marker}{trailing}"


def paragraph_to_markdown(paragraph) -> str:
    """Ein Word-Absatz als Markdown (Fett/Kursiv, harte Zeilenumbrüche wie tiptap-markdown)."""
    parts: list[str] = []
    for raw_text, bold, italic in _run_format_segments(paragraph):
        lines = raw_text.replace("\t", " ").split("\n")
        wrapped_lines = [_wrap_markdown_segment(_markdown_escape(line), bold, italic) for line in lines]
        parts.append("\\\n".join(wrapped_lines))
    return "".join(parts)


def _cap(text: str) -> str:
    return text[:MAX_TEXT]


def _docx_items(raw_bytes: bytes) -> list[dict[str, Any]]:
    from docx import Document
    from docx.oxml.ns import qn
    from docx.table import Table as DocxTable
    from docx.text.paragraph import Paragraph as DocxParagraph

    document = Document(BytesIO(raw_bytes))
    items: list[dict[str, Any]] = []
    cells = 0
    for child in document.element.body.iterchildren():
        if len(items) >= MAX_ITEMS:
            raise OpError("too_large", "Dokument zu umfangreich")
        if child.tag == qn("w:p"):
            paragraph = DocxParagraph(child, document)
            text = paragraph.text
            if not text.strip():
                continue
            style_name = (paragraph.style.name if paragraph.style else "") or ""
            items.append({"t": "p", "text": _cap(text), "style": style_name[:200], "md": _cap(paragraph_to_markdown(paragraph))})
        elif child.tag == qn("w:tbl"):
            table = DocxTable(child, document)
            rows = []
            for row in table.rows:
                row_cells = [_cap(cell.text.strip()) for cell in row.cells]
                cells += len(row_cells)
                if cells > MAX_CELLS:
                    raise OpError("too_large", "Dokument zu umfangreich")
                rows.append(row_cells)
            items.append({"t": "table", "rows": rows})
    return items


_PDF_LINE_CLUSTER_TOLERANCE = 3.0


def _cluster_pdf_lines(words: list[dict]) -> list[list[dict]]:
    ordered = sorted(words, key=lambda word: (word["top"], word["x0"]))
    lines: list[list[dict]] = []
    for word in ordered:
        if lines and abs(word["top"] - lines[-1][0]["top"]) <= _PDF_LINE_CLUSTER_TOLERANCE:
            lines[-1].append(word)
        else:
            lines.append([word])
    for line in lines:
        line.sort(key=lambda word: word["x0"])
    return lines


def _pdf_items(raw_bytes: bytes) -> tuple[list[dict[str, Any]], float]:
    import pdfplumber

    items: list[dict[str, Any]] = []
    body_size_votes: Counter = Counter()
    cells = 0
    with pdfplumber.open(BytesIO(raw_bytes)) as pdf:
        for page_number, page in enumerate(pdf.pages):
            tables = page.find_tables()
            table_bboxes = [table.bbox for table in tables]
            words = page.extract_words(extra_attrs=["size"], keep_blank_chars=False)
            for word in words:
                if word.get("size"):
                    body_size_votes[round(word["size"], 1)] += 1

            def _inside_table(word: dict, bboxes=table_bboxes) -> bool:
                return any(
                    bbox[0] - 3 <= word["x0"] and word["x1"] <= bbox[2] + 3
                    and bbox[1] - 3 <= word["top"] and word["bottom"] <= bbox[3] + 3
                    for bbox in bboxes
                )

            page_items: list[dict[str, Any]] = []
            for line in _cluster_pdf_lines([word for word in words if not _inside_table(word)]):
                text = " ".join(word["text"] for word in line).strip()
                if not text:
                    continue
                avg_size = sum(word.get("size", 0) for word in line) / len(line)
                page_items.append({"t": "line", "page": page_number, "top": float(line[0]["top"]), "text": _cap(text), "size": float(avg_size)})
            for table in tables:
                rows = [[_cap((cell or "").strip()) for cell in row] for row in (table.extract() or [])]
                cells += sum(len(row) for row in rows)
                if cells > MAX_CELLS:
                    raise OpError("too_large", "Dokument zu umfangreich")
                if rows:
                    page_items.append({"t": "table", "page": page_number, "top": float(table.bbox[1]), "rows": rows})
            page_items.sort(key=lambda entry: entry["top"])
            items.extend(page_items)
            if len(items) > MAX_ITEMS:
                raise OpError("too_large", "Dokument zu umfangreich")
    body_size = float(body_size_votes.most_common(1)[0][0]) if body_size_votes else 11.0
    return items, body_size


def word_import(data: bytes, params: dict[str, Any]) -> Result:
    """Erkennt das Format an der Signatur (nie am Dateinamen)."""
    if data[:5] == b"%PDF-":
        items, body_size = _pdf_items(data)
        return {"kind": "pdf", "items": items, "body_size": body_size}, []
    return {"kind": "docx", "items": _docx_items(data)}, []


DOCUMENT_OPS = {"word_import": word_import}
