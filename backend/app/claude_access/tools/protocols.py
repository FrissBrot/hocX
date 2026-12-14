"""Werkzeuge «Protokolle»: Liste und einzelnes Protokoll als Markdown (nur abgeschlossene)."""
from __future__ import annotations

import uuid
from datetime import date
from typing import Annotated

from pydantic import BaseModel, ConfigDict, StringConstraints

from app.claude_access.context import ToolContext
from app.claude_access.policy import Output
from app.claude_access.sources import protocols as source
from app.claude_access.tools.common import Cursor, Limit, SearchText, next_cursor, offset_of, source_ref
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
    cursor: Cursor | None = None
    limit: Limit = 20


@tool(
    name="protocols_list", group="protocols", channels=("connector", "assistant"), title="hocX: Protokolle auflisten", area="protocols", permission=P.MEETINGS_READ,
    input_model=ProtocolsListInput,
    description=(
        "Listet abgeschlossene Sitzungsprotokolle des Vereins, die diese Verbindung freigibt (neueste zuerst): "
        "ID, Nummer, Titel, Datum, Vorlage. Filter: template_id, date_from/date_to (JJJJ-MM-TT), query (Nummer/Titel, bei Namensmaskierung nur Nummer). "
        "Mit cursor aus next_cursor weiterblättern. Den Inhalt liefert protocol_get."
    ),
)
def protocols_list(db, principal: ToolContext, args: ProtocolsListInput) -> Output:
    offset = offset_of(args.cursor)
    rows = source.list_protocols(
        db, principal, source.ListArgs(template_id=args.template_id, date_from=args.date_from, date_to=args.date_to, query=args.query),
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
)
def protocol_get(db, principal: ToolContext, args: ProtocolGetInput) -> Output:
    protocol, template = source.get_protocol(db, principal, args.protocol_id)
    rendered = source.render_markdown(db, principal, protocol, template, section=args.section)
    return Output(
        data={"id": str(protocol.public_id), "nummer": protocol.protocol_number, "datum": protocol.protocol_date.isoformat(),
              "vorlage": template, "namen_maskiert": principal.mask_names_for("protocols"),
              "quelle": _source(protocol, principal.masker(db) if principal.mask_names_for("protocols") else None)},
        area="protocols",
        items=[("protocols", protocol.public_id)] + [("photos", photo_id) for photo_id in rendered.photo_ids],
        content_markdown=rendered.markdown,
    )
