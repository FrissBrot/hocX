"""Werkzeuge «Fotos»: Suche, Alben, Bild (1024 px) und - nur wenn erlaubt - Original."""
from __future__ import annotations

import uuid
from datetime import date

from pydantic import BaseModel, ConfigDict, Field

from app.claude_access.policy import Output, Principal, ToolDenied
from app.claude_access.sources import photos as source
from app.claude_access.tools.common import Cursor, Limit, SearchText, TagText, next_cursor, offset_of
from app.claude_access.tools.registry import tool
from app.core.permissions import P


class PhotosSearchInput(BaseModel):
    model_config = ConfigDict(extra="forbid")

    query: SearchText | None = None
    album_id: uuid.UUID | None = None
    tags: list[TagText] = Field(default_factory=list, max_length=10)
    date_from: date | None = None
    date_to: date | None = None
    cursor: Cursor | None = None
    limit: Limit = 30


def _photo_item(item, album_ids: set | None = None) -> dict:
    # Bewusst ohne Ort, Kamera, Seriennummer, Gesichter, Dateigrösse und Speicherpfade. Alben: bei
    # einem Albumfilter der Verbindung nur diese (Security-Review 1.8, H1: sonst Namen weiterer Alben)
    albums = [album for album in (item.albums or []) if album_ids is None or getattr(album, "id", None) in album_ids]
    return {
        "id": str(item.id), "dateiname": item.original_name, "datum": item.group_date.isoformat() if item.group_date else None,
        "quelle": item.source, "tags": list(item.tags or []), "alben": [album.name for album in albums],
        "breite": item.width, "hoehe": item.height,
    }


@tool(
    name="photos_search", title="hocX: Fotos suchen", area="photos", permission=P.PHOTOS_READ, input_model=PhotosSearchInput,
    description=(
        "Sucht Fotos, die diese Verbindung freigibt (neueste zuerst): ID, Dateiname, Datum, Quelle, Tags, Alben. "
        "Filter: query (Text), album_id, tags (alle müssen passen), date_from/date_to. Ohne Ort und Kameradaten. "
        "Das Bild selbst liefert photo_get_image."
    ),
)
def photos_search(db, principal: Principal, args: PhotosSearchInput) -> Output:
    offset = offset_of(args.cursor)
    items = source.search(
        db, principal, source.SearchArgs(query=args.query, album_id=args.album_id, tags=tuple(args.tags), date_from=args.date_from,
                                         date_to=args.date_to),
        offset=offset, limit=args.limit,
    )
    source.attach_albums(db, principal, items)
    photos = principal.config.photos
    album_ids = set(photos.album_ids) if photos is not None and photos.album_ids else None
    return Output(
        data={"fotos": [_photo_item(item, album_ids) for item in items], "next_cursor": next_cursor(offset, args.limit, len(items))},
        area="photos", items=[("photos", item.id) for item in items],
    )


class PhotosAlbumsInput(BaseModel):
    model_config = ConfigDict(extra="forbid")


@tool(
    name="photos_list_albums", title="hocX: Fotoalben", area="photos", permission=P.PHOTOS_READ, input_model=PhotosAlbumsInput,
    description="Listet die Fotoalben des Vereins, die diese Verbindung freigibt, mit der Zahl der abrufbaren Fotos.",
)
def photos_list_albums(db, principal: Principal, args: PhotosAlbumsInput) -> Output:
    albums = source.albums(db, principal)
    return Output(data={"alben": [{"id": str(album.id), "name": album.name, "fotos": count} for album, count in albums]}, area="photos")


class PhotoGetInput(BaseModel):
    model_config = ConfigDict(extra="forbid")

    photo_id: uuid.UUID


@tool(
    name="photo_get_image", title="hocX: Foto ansehen", area="photos", permission=P.PHOTOS_READ, input_model=PhotoGetInput,
    description=(
        "Liefert ein Foto als JPEG, längste Kante höchstens 1024 px, ohne Metadaten (kein Ort, keine Kamera). "
        "Für Bildbeschreibung und Auswahl. Volle Qualität nur über photo_get_original, falls freigegeben."
    ),
)
def photo_get_image(db, principal: Principal, args: PhotoGetInput) -> Output:
    stored_file = source.get_photo(db, principal, args.photo_id)
    ref, data, _mime, _reduced = source.load_image(db, principal, stored_file, original=False)
    return Output(data={"id": str(args.photo_id), "dateiname": ref.original_name, "format": "image/jpeg", "max_kante_px": 1024},
                  area="photos", items=[("photos", args.photo_id)], images=[(data, "image/jpeg")])


@tool(
    name="photo_get_original", title="hocX: Foto in voller Qualität", area="photos", permission=P.PHOTOS_READ, input_model=PhotoGetInput,
    description=(
        "Liefert ein Foto in voller Auflösung, ohne Standort, Seriennummer, Kamera und Besitzer - nur wenn die Verbindung "
        "Originale erlaubt. Eigenes, kleineres Tageslimit; nur verwenden, wenn die volle Qualität wirklich nötig ist "
        "(z. B. Gestaltung), sonst photo_get_image. Mehrere Originale nacheinander abrufen, nicht parallel - "
        "sonst meldet hocX «ausgelastet»."
    ),
)
def photo_get_original(db, principal: Principal, args: PhotoGetInput) -> Output:
    if not principal.originals_allowed:
        raise ToolDenied("originals_not_allowed", "Originale sind für diese Verbindung nicht freigegeben. Bitte photo_get_image verwenden.")
    stored_file = source.get_photo(db, principal, args.photo_id)
    ref, data, mime, reduced = source.load_image(db, principal, stored_file, original=True)
    return Output(data={"id": str(args.photo_id), "dateiname": ref.original_name, "format": mime, "verkleinert": reduced},
                  area="photos", items=[("photos", args.photo_id)], images=[(data, mime)])
