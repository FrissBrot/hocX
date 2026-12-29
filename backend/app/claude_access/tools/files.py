"""Werkzeuge «Dateien»: Suche, Volltext in Dateitexten (1.17, Paket W) und extrahierter Text (nie die
Originaldatei). Seit 1.19 (Entscheid 22.12.2026) auch der erkannte Text von Bildern aus Dateien/Abgaben
(nie das Bild, nie Fotos der Galerie; Regeln in ``sources/files.py``). Stufe je Datei, höchstens die des Kanals («intern»)."""
from __future__ import annotations

import uuid
from datetime import date
from typing import Annotated, Literal

from pydantic import BaseModel, ConfigDict, Field

from app.claude_access.constants import FILE_TEXT_CHUNK
from app.claude_access.context import ToolContext
from app.claude_access.policy import Output
from app.claude_access.search_text import RELAXED_HINT, excerpt, relaxed, resolve_query, terms, variant_groups
from app.claude_access import source_anchor
from app.claude_access.sources import files as source
from app.claude_access.tools.common import (
    SEARCH_LIMIT_DEFAULT, SEARCH_LIMIT_MAX, Cursor, Limit, SearchText, TagText, next_cursor, offset_of, source_ref,
)

# Dateiseite der App; seit 1.19 mit Kennung (``?open=`` öffnet die Datei wie aus der globalen Suche,
# Bilder mit Texterkennung in der Fotoansicht)
FILES_PATH = "/files"


def file_path(file_id, mime_type: str | None) -> str:
    from app.services.media_kind import is_photo_mime

    base = "/photos" if is_photo_mime(mime_type) else FILES_PATH
    return f"{base}?open={file_id}"
from app.claude_access.tools.registry import tool
from app.core.permissions import P


class FilesSearchInput(BaseModel):
    model_config = ConfigDict(extra="forbid")

    query: SearchText | None = None
    tags: list[TagText] = Field(default_factory=list, max_length=10)
    source: Literal["gallery_upload", "protocol_image", "submission_upload"] | None = None
    date_from: date | None = None
    date_to: date | None = None
    cursor: Cursor | None = None
    limit: Limit = 30


@tool(
    name="files_search", group="files", channels=("connector", "assistant"), title="hocX: Dateien suchen", area="files", permission=P.FILES_READ, input_model=FilesSearchInput,
    description=(
        "Sucht Dokumente (keine Fotos) des Vereins, die diese Verbindung freigibt (neueste zuerst): ID, Name, Typ, Datum, "
        "Quelle, Tags. Filter: query (Dateiname; bei Namensmaskierung nicht verfügbar), tags (alle müssen passen), source, "
        "date_from/date_to. Den Text liefert file_get_text."
    ),
    assistant_description=(
        "Listet Dokumente (neueste zuerst) mit ID, Name, Datum; query sucht im Dateinamen («Wo ist die Datei Lagerreglement?» -> "
        "query=«Lagerreglement»). Für den "
        "Inhalt eines Dokuments (Reglement, Packliste, Elternbrief, Jahresbericht) zuerst file_text_search mit einem "
        "Stichwort, sonst files_search und dann file_get_text."
    ),
)
def files_search(db, principal: ToolContext, args: FilesSearchInput) -> Output:
    offset = offset_of(args.cursor)
    masked = principal.mask_names_for("files")
    # Mit Namensmaskierung keine Suche im (unmaskierten) Dateinamen: die Treffer verrieten sonst,
    # in welchen Namen ein bestimmter Personenname steht (wie Protokolle, Security-Review 1.8 N2)
    query = None if masked else args.query
    if masked and args.query and principal.channel == "assistant":
        # 1.20 (F3): Dateinamen-Suche auch im Assistenten - wie todos_list über ``resolve_query`` (Platzhalter werden
        # aufgelöst, Klarnamen treffen nie, kein Orakel); Themenwörter («Lagerreglement») bleiben erlaubt
        query = resolve_query(db, principal, "files", args.query)
    # Ebenso keine frei gewählten Tags (Tags/Herkunft können Namen enthalten, N1); die Tags der
    # Verbindung gelten weiter
    tags = () if masked else tuple(args.tags)
    items = source.search(
        db, principal, source.SearchArgs(query=query, tags=tags, source=args.source, date_from=args.date_from,
                                         date_to=args.date_to),
        offset=offset, limit=args.limit,
    )
    masker = principal.masker(db) if masked else None
    result = [
        {"id": str(item.id), "name": masker.mask(item.original_name) if masker else item.original_name, "typ": item.mime_type,
         "datum": item.created_at.date().isoformat() if item.created_at else None, "quelle": item.source,
         "tags": [masker.mask(tag) if masker else tag for tag in (item.tags or [])]}
        for item in items
    ]
    data = {"dateien": result, "namen_maskiert": masked, "next_cursor": next_cursor(offset, args.limit, len(result))}
    if masked and (args.tags or (args.query and principal.channel != "assistant")):
        data["hinweis"] = "Textsuche und Tag-Filter sind bei Namensmaskierung nicht verfügbar; es wurden alle passenden Dateien geliefert."
    return Output(data=data, area="files", items=[("files", item.id) for item in items])


class FileTextInput(BaseModel):
    model_config = ConfigDict(extra="forbid")

    file_id: uuid.UUID
    offset: Annotated[int, Field(ge=0, le=50_000_000)] = 0


@tool(
    name="file_get_text", group="files", channels=("connector", "assistant"), title="hocX: Text einer Datei", area="files", permission=P.FILES_READ, input_model=FileTextInput,
    description=(
        "Liefert den extrahierten Text eines Dokuments (PDF, Word, Excel …) oder den erkannten Text eines Bildes aus "
        "Dateien/Abgaben (Texterkennung), höchstens 50 000 Zeichen je Aufruf; mit offset "
        "weiterlesen (next_offset). Namen je nach Verbindung maskiert. Ohne Text (z. B. gescanntes PDF ohne Texterkennung) "
        "kommt nur der Status. Die Originaldatei bzw. das Bild selbst ist nie abrufbar."
    ),
    assistant_description=(
        "Text eines Dokuments lesen (file_id aus files_search oder file_text_search). Für Regeln, Zeiten, Listen und "
        "Zahlen, die in Reglementen, Packlisten, Briefen oder Berichten stehen."
    ),
)
def file_get_text(db, principal: ToolContext, args: FileTextInput) -> Output:
    stored_file = source.get_file(db, principal, args.file_id)
    source.ensure_text_allowed(stored_file)
    extracted = source.text_of(db, principal, stored_file)
    masker = principal.masker(db) if principal.mask_names_for("files") else None
    name = masker.mask(stored_file.original_name) if masker else stored_file.original_name
    data = {"id": str(args.file_id), "name": name, "status": extracted.status, "zeichen_gesamt": extracted.total_chars,
            "namen_maskiert": masker is not None,
            "quelle": source_ref(name, stored_file.created_at.date() if getattr(stored_file, "created_at", None) else None,
                                 file_path(args.file_id, stored_file.mime_type))}
    content = None
    if extracted.text is not None:
        # Erst maskieren, dann schneiden: sonst setzte ein frei gewählter offset einen Namen aus zwei
        # unmaskierten Teilstücken zusammen (Security-Review 1.10, M1). Offsets gelten im maskierten Text.
        full = masker.mask(extracted.text) if masker else extracted.text
        # Je Kanal: der Assistent bekommt Stücke, die in sein Antwortbudget passen (Paket W), der Connector 50 000
        chunk = min(FILE_TEXT_CHUNK, max(1_000, principal.budget.response_chars - 1_500))
        content = full[args.offset: args.offset + chunk]
        following = args.offset + len(content)
        data["zeichen_gesamt"] = len(full)
        data["offset"] = args.offset
        data["next_offset"] = following if following < len(full) else None
        data["texterkennung"] = extracted.ocr_applied
        if getattr(principal, "channel", None) == "assistant":
            # Fundstelle (1.19): Absätze des Rohtexts ungefähr dort, wo das gelesene Stück liegt (der offset
            # gilt im maskierten Text); welcher passt, wählt hocX nach der Antwort
            masked_total = max(1, len(full))
            start = int(len(extracted.text) * min(1.0, args.offset / masked_total))
            region = extracted.text[max(0, start - 500): start + chunk + 500]
            data["quelle"] = source_anchor.attach(data["quelle"], principal, source_anchor.paragraphs(region, file=args.file_id),
                                                  kind="file")
    return Output(data=data, area="files", items=[("files", args.file_id)], content_markdown=content)


class FileTextSearchInput(BaseModel):
    model_config = ConfigDict(extra="forbid")

    query: SearchText
    cursor: Cursor | None = None
    limit: Annotated[int, Field(ge=1, le=SEARCH_LIMIT_MAX)] = SEARCH_LIMIT_DEFAULT


@tool(
    name="file_text_search", group="files", channels=("connector", "assistant"), title="hocX: In Dateitexten suchen",
    area="files", permission=P.FILES_READ, input_model=FileTextSearchInput,
    description=(
        "Volltextsuche im extrahierten Text der Dokumente (PDF, Word, Excel …, gescannte PDFs und Bilder aus Dateien/Abgaben "
        "per lokaler Texterkennung, keine Fotos der Galerie), die "
        "diese Verbindung freigibt, neueste zuerst. Alle Wörter von query müssen vorkommen. Jeder Treffer: Datei (ID, Name, "
        "Datum), ein kurzer Auszug und texterkennung (true = erkannter Text, Lesefehler möglich). Bei "
        "Namensmaskierung Personen nur als Platzhalter («Person 3») suchen. Weiterlesen mit file_get_text."
    ),
    assistant_description=(
        "Stichwortsuche im Text aller Dokumente (Reglemente, Packliste, Elternbriefe, Jahresberichte, als Datei "
        "abgelegte Einteilungen, Gruppen- und Leiterlisten, Protokolle als Word/PDF) und im erkannten "
        "Text hochgeladener Bilder (fotografierte Aushänge, Scans). Erstes "
        "Werkzeug für Fragen wie «Was gilt im Lager …», «Was muss ins Gepäck», «Was steht im Elternbrief», «Wer ist in "
        "welcher Gruppe eingeteilt» (wenn lists_search nichts findet). 1 bis 2 "
        "Stichwörter, die wörtlich im Dokument stehen dürften; findet hocX mit allen Wörtern nichts, sucht es einzeln "
        "weiter. Beispiele: «Wann ist im Lager Nachtruhe?» -> query=«Nachtruhe»; «Brauchen die Kinder einen "
        "Schlafsack?» -> query=«Schlafsack»."
    ),
)
def file_text_search(db, principal: ToolContext, args: FileTextSearchInput) -> Output:
    offset = offset_of(args.cursor)
    resolved = resolve_query(db, principal, "files", args.query)
    words = terms(resolved)
    # 1.19 (QW8): je Wort auch Wortstamm und Synonyme (nur Wörter, die das Modell geschrieben hat)
    variants = variant_groups(db, principal, words, args.query, "files")
    hits, relaxed_used = relaxed(lambda chosen: source.text_search(db, principal, [variants.get(word, [word]) for word in chosen],
                                                                   offset=offset, limit=args.limit),
                                 words, args.query, offset=offset)
    masker = principal.masker(db) if principal.mask_names_for("files") else None
    locate = terms(args.query) + words + [option for word in words for option in variants.get(word, [])[1:]]
    items = [
        {"datei": {"id": str(hit.file_id), "name": masker.mask(hit.name) if masker else hit.name,
                   "datum": hit.created_at.date().isoformat() if hit.created_at else None},
         "auszug": excerpt(hit.text, locate, masker=masker),
         # Text aus Texterkennung (gescanntes PDF, Bild aus Dateien/Abgaben): Lesefehler möglich, Zahlen im Zweifel nachfragen
         "texterkennung": hit.ocr_applied,
         # Quelle (W9; Quellen-Chip des Assistenten): Dateiname, Datum, Dateiseite der App
         "quelle": source_anchor.attach(
             source_ref(masker.mask(hit.name) if masker else hit.name, hit.created_at.date() if hit.created_at else None,
                        file_path(hit.file_id, hit.mime_type)), principal,
             # Fundstelle (1.19): Rohtext um den Treffer, in Absätzen
             source_anchor.paragraphs(source_anchor.window(hit.text, locate), file=hit.file_id),
             focus=locate, kind="file")}
        for hit in hits
    ]
    data = {"treffer": items, "namen_maskiert": masker is not None, "next_cursor": next_cursor(offset, args.limit, len(items))}
    if relaxed_used:
        data["hinweis"] = RELAXED_HINT
    return Output(data=data, area="files", items=[("files", hit.file_id) for hit in hits])
