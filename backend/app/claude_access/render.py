"""Protokoll als Markdown für Claude, auf dem Zwischenmodell ``element_blocks`` (Plan 2.3/4.1).

Sichtbarkeit (exportsichtbare Traktanden/Blöcke, Sitzungsnotizen, Anliegen, Sitzungs-Pendenzen)
kommt unverändert aus ``documents.providers.protocol.element_blocks`` - mit dem gekürzten
Benutzer der Verbindung (keine Finanzrechte). Zusätzlich fest, unabhängig von Rechten:

- Bussen (``fines``), Kontostand (``finance_balance``), Buchungen (``finance_transactions``) und
  alle Diagramme (``chart``, ``kpi_tiles``, ``stat_table``: können Finanz- oder Personenwerte
  zeigen) werden durch «[nicht über Claude verfügbar]» ersetzt.
- Bilder erscheinen nur als Verweis (Bildtitel und Foto-ID für ``photo_get_image``), und nur, wenn
  der Bereich Fotos freigegeben ist und das Foto im Fotofilter liegt; sonst als Platzhalter.
- Keine PDFs, keine Dateien.
- Block «Personen anzeigen» (1.17) nur als Namensliste: keine Übernamen, Profil-Listen, Gruppen oder
  Kontaktdaten (``BuildContext.people_names_only``). Kontaktdaten machen ein Protokoll ohnehin
  «vertraulich» und damit für Claude unerreichbar.

Die Namensmaskierung läuft danach über den ganzen Text (``masking.Masker``).
"""
from __future__ import annotations

import re
import uuid
from typing import Any

from app.documents import model as m
from app.documents.context import AssetCollector, BuildContext
from app.documents.exports import table_rows
from app.documents.model import ImageRef
from app.documents.strings import strings_for

UNAVAILABLE = "[nicht über Claude verfügbar]"
EXCLUDED_TYPES = frozenset({"fines", "finance_balance", "finance_transactions", "chart", "kpi_tiles", "stat_table"})
# Element-Typ-Codes der Protokollblöcke, die für Claude nie aufgebaut werden (map_block)
SKIPPED_BLOCK_CODES = frozenset({"fine_list", "finance_balance", "finance_transactions", "chart"})


class _NoImageAssets(AssetCollector):
    """Bilder nie laden: der Text verweist nur auf sie."""

    def add_image(self, source: Any, *, key: str | None = None, caption: str | None = None) -> ImageRef:  # noqa: ARG002
        return ImageRef(path="assets/missing.png", caption=caption)


def build_context(db, *, tenant_id: int, user, language: str, protocol) -> BuildContext:
    # Bussen/Finanzen/Diagramme gar nicht erst berechnen; ein Block, der ein Recht verlangt, das der
    # gekürzte Benutzer nie hat (z. B. Finanzdiagramm, Listen), wird Platzhalter statt Abbruch
    return BuildContext(db=db, tenant_id=tenant_id, language=language, user=user, protocol=protocol, assets=_NoImageAssets(),
                        skip_block_codes=SKIPPED_BLOCK_CODES, unavailable_block_text=UNAVAILABLE, people_names_only=True)


def _escape_cell(value: str) -> str:
    return " ".join(str(value).split()).replace("|", "\\|")


def _inline(nodes: list[Any]) -> str:
    out: list[str] = []
    for node in nodes:
        if isinstance(node, m.TextSpan):
            text = node.v
            if node.b:
                text = f"**{text}**"
            if node.i:
                text = f"*{text}*"
            if node.s:
                text = f"~~{text}~~"
            if node.code:
                text = f"`{text}`"
            out.append(text)
        elif isinstance(node, m.LineBreak):
            out.append("  \n")
    return "".join(out)


def _rich(blocks: list[Any], indent: str = "") -> list[str]:
    lines: list[str] = []
    for block in blocks:
        if isinstance(block, m.Paragraph):
            text = _inline(block.c)
            if text.strip():
                lines.append(indent + text)
        elif isinstance(block, m.Heading):
            lines.append(f"{indent}{'#' * min(6, block.level + 3)} {_inline(block.c)}")
        elif isinstance(block, (m.BulletList, m.OrderedList)):
            for number, item in enumerate(block.items, start=getattr(block, "start", 1)):
                marker = f"{number}." if isinstance(block, m.OrderedList) else "-"
                inner = _rich(item, indent + "  ")
                first = inner[0].strip() if inner else ""
                lines.append(f"{indent}{marker} {first}")
                lines.extend(inner[1:])
        elif isinstance(block, m.Quote):
            lines.extend(f"{indent}> {line}" for line in _rich(block.c))
        elif isinstance(block, m.CodeBlock):
            lines.extend([f"{indent}```", *[indent + line for line in block.v.splitlines()], f"{indent}```"])
        elif isinstance(block, m.InlineTable):
            rows = ([block.header] if block.header else []) + block.rows
            lines.extend(_table_lines(rows, has_header=bool(block.header), indent=indent))
    return lines


def _table_lines(rows: list[list[str]], *, has_header: bool = True, indent: str = "") -> list[str]:
    if not rows:
        return []
    width = max(len(row) for row in rows)
    rows = [row + [""] * (width - len(row)) for row in rows]
    header = rows[0] if has_header else [""] * width
    body = rows[1:] if has_header else rows
    lines = [indent + "| " + " | ".join(_escape_cell(cell) for cell in header) + " |", indent + "|" + "---|" * width]
    lines += [indent + "| " + " | ".join(_escape_cell(cell) for cell in row) + " |" for row in body]
    return lines


def _table(table: m.TableData, strings: dict[str, str]) -> list[str]:
    rows = table_rows(table, strings)
    if len(rows) <= 1:
        return []
    return _table_lines(rows)


class Renderer:
    """``image_refs``: Block-Public-ID -> [(Foto-ID, Bildtitel)]; ``photo_ok``: liefert die
    Foto-IDs, die über die Verbindung abrufbar sind."""

    def __init__(self, *, strings: dict[str, str], image_refs: dict[str, list[tuple[uuid.UUID, str]]], visible_photo_ids: set[uuid.UUID]) -> None:
        self.strings = strings
        self.image_refs = image_refs
        self.visible_photo_ids = visible_photo_ids
        self.referenced_photo_ids: list[uuid.UUID] = []

    def _title(self, block: Any) -> str | None:
        if getattr(block, "title", None):
            return block.title
        key = getattr(block, "title_key", None)
        return self.strings.get(key, None) if key else None

    def element(self, element: m.ProtocolElementBlock) -> list[str]:
        title = element.title or (self.strings.get(element.title_key, "") if element.title_key else "")
        lines = [f"## {title}".rstrip()] if title else []
        for child in element.children:
            lines.extend(self.block(child))
        return lines

    def block(self, block: Any) -> list[str]:
        title = self._title(block)
        heading = [f"### {title}"] if title else []
        kind = getattr(block, "type", None)
        if kind in EXCLUDED_TYPES:
            return heading + [UNAVAILABLE, ""]
        body: list[str] = []
        if isinstance(block, (m.RichTextBlock, m.StaticTextBlock, m.SessionNotesBlock)):
            body = _rich(block.content)
        elif isinstance(block, m.FormBlock):
            body = [f"- **{row.label}:** {' '.join(line.strip() for line in _rich(row.value))}".rstrip() for row in block.rows]
        elif isinstance(block, m.BulletListBlock):
            body = [f"- {item}" for item in block.items]
        elif isinstance(block, m.SessionDateBlock):
            body = [f"{block.label or self.strings.get('label.nextSession', 'Nächste Sitzung')}: {block.date or '–'}"]
        elif isinstance(block, m.AttendanceBlock):
            body = [f"- {entry.name}: {self.strings.get(f'attendance.{entry.status}', entry.status or '–')}" for entry in block.entries]
        elif isinstance(block, m.EntryExitBlock):
            body = [f"- Eintritt: {item.name}{f' ({item.date})' if item.date else ''}" for item in block.joins]
            body += [f"- Austritt: {item.name}{f' ({item.date})' if item.date else ''}" for item in block.leaves]
        elif isinstance(block, m.MatrixBlock):
            for table in block.tables:
                body += _table(table, self.strings) + [""]
        elif isinstance(block, (m.TodoTableBlock, m.EventTableBlock, m.ListTableBlock, m.MemberListBlock)):
            body = _table(block.table, self.strings)
        elif isinstance(block, (m.ImageGalleryBlock, m.ImageBlock)):
            body = self._images(block)
        elif isinstance(block, m.ProtocolElementBlock):
            body = self.element(block)
        else:
            body = [UNAVAILABLE]
        if block.restricted:
            body.append(f"_{UNAVAILABLE}_")
        if not body and getattr(block, "hide_if_empty", True):
            return []
        return heading + body + [""]

    def _images(self, block: Any) -> list[str]:
        refs = self.image_refs.get(block.origin or "", [])
        lines = []
        for photo_id, caption in refs:
            if photo_id in self.visible_photo_ids:
                self.referenced_photo_ids.append(photo_id)
                lines.append(f"- Bild «{caption}» (photo_id: {photo_id}, abrufbar mit photo_get_image)")
            else:
                lines.append("- [Bild – nicht über Claude freigegeben]")
        return lines


def render_protocol(elements: list[m.ProtocolElementBlock], *, header: list[str], language: str,
                    image_refs: dict[str, list[tuple[uuid.UUID, str]]], visible_photo_ids: set[uuid.UUID],
                    section: str | None = None, title_view=None) -> tuple[str, list[uuid.UUID]]:
    """Markdown und die referenzierten Foto-IDs. ``section``: nur Traktanden, deren Titel den
    Text enthält (Gross/klein egal). ``title_view``: so sieht der Empfänger den Titel (maskiert); der
    Filter vergleicht mit dieser Ansicht, damit Filter und Ausgabe denselben Titel verwenden."""
    renderer = Renderer(strings=strings_for(language), image_refs=image_refs, visible_photo_ids=visible_photo_ids)
    lines = list(header) + [""]
    if section and title_view is not None:
        # Platzhalter im Filter ohne Nummer wie in title_view («Person 2» -> «Person»)
        section = re.sub(r"\bPerson \d+\b", "Person", section, flags=re.IGNORECASE)
    for element in elements:
        shown = element.title or ""
        if title_view is not None:
            shown = title_view(shown)
        if section and section.lower() not in shown.lower():
            continue
        lines.extend(renderer.element(element))
        lines.append("")
    return "\n".join(lines).strip() + "\n", renderer.referenced_photo_ids
