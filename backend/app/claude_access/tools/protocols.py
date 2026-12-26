"""Werkzeuge «Protokolle»: Liste, einzelnes Protokoll als Markdown und Volltextsuche mit Fundstelle
(1.17, Paket W) - nur abgeschlossene."""
from __future__ import annotations

import uuid
from datetime import date
from typing import Annotated, Literal

from pydantic import BaseModel, ConfigDict, Field, StringConstraints

from app.claude_access.context import ToolContext
from app.claude_access.policy import Output
from app.claude_access.search_text import RELAXED_HINT, excerpt, relaxed, resolve_query, terms, variant_groups
from app.claude_access.sources import protocol_search as search_source
from app.claude_access.sources import protocols as source
from app.claude_access import source_anchor
from app.claude_access.tools.common import (
    SEARCH_LIMIT_DEFAULT, SEARCH_LIMIT_MAX, Cursor, Limit, SearchText, masked, next_cursor, offset_of, source_ref,
)
from app.claude_access.tools.registry import tool
from app.core.permissions import P


def _source(protocol, masker) -> dict:
    """Quelle (W9): Titel (maskiert, sonst die Nummer), Sitzungsdatum, Pfad der Protokollseite."""
    title = (masker.mask(protocol.title) if masker else protocol.title) if protocol.title else protocol.protocol_number
    return source_ref(title, protocol.protocol_date, f"/protocols/{protocol.public_id}")


class ProtocolsListInput(BaseModel):
    model_config = ConfigDict(extra="forbid")

    template_id: uuid.UUID | None = None
    date_from: date | None = None
    date_to: date | None = None
    query: SearchText | None = None
    # Sortierrichtung nach Sitzungsdatum (1.18): neueste oder älteste zuerst
    order: Literal["newest", "oldest"] = "newest"
    cursor: Cursor | None = None
    limit: Limit = 20


@tool(
    name="protocols_list", group="protocols", channels=("connector", "assistant"), title="hocX: Protokolle auflisten", area="protocols", permission=P.MEETINGS_READ,
    input_model=ProtocolsListInput,
    description=(
        "Listet abgeschlossene Sitzungsprotokolle des Vereins, die diese Verbindung freigibt (Standard: neueste zuerst): "
        "ID, Nummer, Titel, Datum, Vorlage. Filter: template_id, date_from/date_to (JJJJ-MM-TT), query (Nummer/Titel, bei Namensmaskierung nur Nummer). "
        "order: \"newest\" (neueste zuerst, Standard) oder \"oldest\" (älteste zuerst). "
        "Mit cursor aus next_cursor weiterblättern. Den Inhalt liefert protocol_get."
    ),
    assistant_description=(
        "Abgeschlossene Protokolle (Nummer, Titel, Datum); Filter date_from/date_to (JJJJ-MM-TT). order=\"newest\" "
        "(Standard, neueste zuerst) für «letztes/neuestes Protokoll», order=\"oldest\" (älteste zuerst) für «ältestes/"
        "erstes Protokoll» - das erste Ergebnis ist dann das gesuchte. Auch für ein Protokoll eines bestimmten Datums/"
        "Monats; danach protocol_get. Für Beschlüsse und Inhalte zu einem Thema protocol_search, für Anzahlen stats_overview."
    ),
)
def protocols_list(db, principal: ToolContext, args: ProtocolsListInput) -> Output:
    offset = offset_of(args.cursor)
    rows = source.list_protocols(
        db, principal, source.ListArgs(template_id=args.template_id, date_from=args.date_from, date_to=args.date_to,
                                       query=args.query, order=args.order),
        offset=offset, limit=args.limit,
    )
    masker = principal.masker(db) if principal.mask_names_for("protocols") else None
    items = [
        {"id": str(protocol.public_id), "nummer": protocol.protocol_number,
         "titel": masker.mask(protocol.title) if masker and protocol.title else protocol.title,
         "datum": protocol.protocol_date.isoformat(), "vorlage": template, "status": "abgeschlossen",
         "quelle": _source(protocol, masker)}
        for protocol, template in rows
    ]
    return Output(
        data={"protokolle": items, "next_cursor": next_cursor(offset, args.limit, len(items))},
        area="protocols", items=[("protocols", protocol.public_id) for protocol, _ in rows],
    )


class ProtocolGetInput(BaseModel):
    model_config = ConfigDict(extra="forbid")

    protocol_id: uuid.UUID
    section: Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=120)] | None = None


@tool(
    name="protocol_get", group="protocols", channels=("connector", "assistant"), title="hocX: Protokoll lesen", area="protocols", permission=P.MEETINGS_READ,
    input_model=ProtocolGetInput,
    description=(
        "Liefert ein abgeschlossenes Protokoll als Markdown (Traktanden, Texte, Beschlüsse, Pendenzen). "
        "Finanzen und Bussen sind nie enthalten; Namen sind je nach Verbindung maskiert («Person 1»). "
        "Bilder erscheinen als Verweis mit photo_id (abrufbar mit photo_get_image, falls Fotos freigegeben). "
        "Optional section: nur Traktanden, deren Titel diesen Text enthält (bei Namensmaskierung im maskierten Titel)."
    ),
    assistant_description=(
        "Ganzer Text eines Protokolls (protocol_id aus protocols_list oder protocol_search). Für «Fasse die Sitzung … "
        "zusammen» oder «Was wurde am … besprochen/beschlossen»."
    ),
)
def protocol_get(db, principal: ToolContext, args: ProtocolGetInput) -> Output:
    protocol, template = source.get_protocol(db, principal, args.protocol_id)
    rendered = source.render_markdown(db, principal, protocol, template, section=args.section)
    # Versand aus hocX (1.19 D3): «Wurde das Protokoll verschickt?» - Datum und Anzahl, keine Namen
    sent = source.dispatch_info(db, principal, protocol_id=protocol.id, kind="protocol")
    return Output(
        data={"id": str(protocol.public_id), "nummer": protocol.protocol_number, "datum": protocol.protocol_date.isoformat(),
              "vorlage": template, "namen_maskiert": principal.mask_names_for("protocols"),
              "versand": sent or "nicht aus hocX versendet",
              "quelle": source_anchor.attach(
                  _source(protocol, principal.masker(db) if principal.mask_names_for("protocols") else None), principal,
                  # Fundstelle (1.19): die Blöcke des Protokolls; welche passt, wählt hocX nach der Antwort
                  [source_anchor.candidate(body, element=element_id, block=block_id)
                   for element_id, block_id, body in (search_source.blocks_of(db, principal, protocol)
                                                      if getattr(principal, "channel", None) == "assistant" else [])],
                  kind="protocol")},
        area="protocols",
        items=[("protocols", protocol.public_id)] + [("photos", photo_id) for photo_id in rendered.photo_ids],
        content_markdown=rendered.markdown,
    )


class ProtocolSearchInput(BaseModel):
    model_config = ConfigDict(extra="forbid")

    query: SearchText
    template_id: uuid.UUID | None = None
    date_from: date | None = None
    date_to: date | None = None
    cursor: Cursor | None = None
    limit: Annotated[int, Field(ge=1, le=SEARCH_LIMIT_MAX)] = SEARCH_LIMIT_DEFAULT


@tool(
    name="protocol_search", group="protocols", channels=("connector", "assistant"), title="hocX: In Protokollen suchen",
    area="protocols", permission=P.MEETINGS_READ, input_model=ProtocolSearchInput,
    description=(
        "Volltextsuche in den Texten abgeschlossener Protokolle (Traktanden, Texte, Beschlüsse, Aufzählungen), neueste zuerst. "
        "Alle Wörter von query müssen vorkommen (Gross/klein und Akzente egal). Jeder Treffer nennt die Fundstelle: Protokoll "
        "(ID, Nummer, Datum), Traktandum, Block und einen kurzen Auszug. Bei Namensmaskierung Personen nur als Platzhalter "
        "(«Person 3») suchen. Filter: template_id, date_from/date_to. Den ganzen Text liefert protocol_get."
    ),
    assistant_description=(
        "Hauptwerkzeug für Beschlüsse und alles, was an Sitzungen besprochen wurde (Orte, Daten, Wahlen, Regeln, "
        "Zuständigkeiten, Planungen). query: 1 bis 3 Stichwörter zum Thema, die im Protokoll stehen dürften - ohne "
        "Wörter wie «Beschluss» oder «beschlossen». Jeder Treffer nennt Protokoll und Datum (Fundstelle): nenne "
        "beides in der Antwort. Findet hocX mit allen Wörtern nichts, sucht es einzeln weiter. Beispiele: «Was wurde "
        "zum Jahresbeitrag beschlossen?» -> query=«Jahresbeitrag»; «Wer wurde 2026 als Kassierin gewählt?» -> "
        "query=«Kassierin»; «Wo findet das Sommerlager 2027 statt?» -> query=«Sommerlager 2027»."
    ),
)
def protocol_search(db, principal: ToolContext, args: ProtocolSearchInput) -> Output:
    offset = offset_of(args.cursor)
    resolved = resolve_query(db, principal, "protocols", args.query)
    words = terms(resolved)
    # 1.19 (QW8): je Wort auch Wortstamm und Synonyme (nur Wörter, die das Modell geschrieben hat)
    variants = variant_groups(db, principal, words, args.query, "protocols")
    hits, relaxed_used = relaxed(lambda chosen: search_source.search(db, principal, [variants.get(word, [word]) for word in chosen],
                                                                     date_from=args.date_from,
                                                                     date_to=args.date_to, template_id=args.template_id,
                                                                     offset=offset, limit=args.limit),
                                 words, args.query, offset=offset)
    masker = principal.masker(db) if principal.mask_names_for("protocols") else None
    # Auszug: im maskierten Text zuerst nach den Wörtern der Anfrage suchen (Platzhalter stehen dort als «Person 3»)
    locate = terms(args.query) + words + [option for word in words for option in variants.get(word, [])[1:]]
    items = [
        {"protokoll": {"id": str(hit.protocol.public_id), "nummer": hit.protocol.protocol_number,
                       "titel": masked(masker, hit.protocol.title), "datum": hit.protocol.protocol_date.isoformat()},
         "traktandum": {"id": str(hit.element_public_id), "titel": masked(masker, hit.element_title)},
         "block": {"id": str(hit.block_public_id), "titel": masked(masker, hit.block_title)},
         "auszug": excerpt(hit.body, locate, masker=masker),
         "quelle": source_anchor.attach(
             _source(hit.protocol, masker), principal,
             [source_anchor.candidate(hit.body, element=hit.element_public_id, block=hit.block_public_id)],
             focus=words, kind="protocol")}
        for hit in hits
    ]
    data = {"treffer": items, "namen_maskiert": masker is not None, "next_cursor": next_cursor(offset, args.limit, len(items))}
    if relaxed_used:
        data["hinweis"] = RELAXED_HINT
    return Output(data=data, area="protocols", items=[("protocols", hit.protocol.public_id) for hit in hits])
