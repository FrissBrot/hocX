"""Werkzeuge «Fotos»: Suche, Alben, Bild (1024 px) und - nur wenn erlaubt - Original (zum Ansehen) bzw.
Originaldatei per Download-Link (1.11, unverändert für Layout/Druck)."""
from __future__ import annotations

import uuid
from datetime import date

from pydantic import BaseModel, ConfigDict, Field

from app.claude_access import original_links
from app.claude_access.policy import Output, Principal, ToolDenied
from app.claude_access.sources import photo_events
from app.claude_access.sources import photos as source
from app.claude_access.sources import protocols as protocol_source
from app.claude_access.tools.common import Cursor, Limit, SearchText, TagText, masked, next_cursor, offset_of
from app.claude_access.tools.registry import tool
from app.core.permissions import P


class PhotosSearchInput(BaseModel):
    model_config = ConfigDict(extra="forbid")

    query: SearchText | None = None
    album_id: uuid.UUID | None = None
    tags: list[TagText] = Field(default_factory=list, max_length=10)
    date_from: date | None = None
    date_to: date | None = None
    # 1.11: nach Termin (Titel enthält, Termin-ID, Datum innerhalb des Termins)
    event: SearchText | None = None
    event_id: uuid.UUID | None = None
    event_date: date | None = None
    cursor: Cursor | None = None
    limit: Limit = 30


def _event_value(event, masker) -> dict | None:
    """Termin eines Fotos (Titel durch die Namensmaskierung), None ohne Verknüpfung."""
    if event is None:
        return None
    return {"id": str(event.public_id), "titel": masked(masker, event.title), "datum": event.event_date.isoformat(),
            "bis": event.event_end_date.isoformat() if event.event_end_date else None}


def _with_event(db, principal: Principal, photo_id, data: dict) -> dict:
    """Ergänzt ``termin`` für ein einzelnes Foto (nur wenn die Person Termine lesen darf)."""
    events = photo_events.events_for(db, principal, [photo_id])
    if photo_events.events_readable(principal):
        masker = protocol_source.masker(db, principal.tenant_id) if principal.mask_names_for("photos") else None
        data["termin"] = _event_value(events.get(photo_id), masker)
    return data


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
        "Sucht Fotos, die diese Verbindung freigibt (neueste zuerst): ID, Dateiname, Datum, Quelle, Tags, Alben und - falls "
        "verknüpft - der Termin (ID, Titel, Datum). Filter: query (Text in Dateiname, Bezug, Tags und Termin-Titel), album_id, "
        "tags (alle müssen passen), date_from/date_to, nach Termin: event (Teil des Termin-Titels, z. B. «Schneetag»), "
        "event_id (Termin-ID) oder event_date (Datum innerhalb des Termins). Termine nur, soweit Person und Verein sie freigeben. "
        "Ohne Ort und Kameradaten. Das Bild selbst liefert photo_get_image."
    ),
)
def photos_search(db, principal: Principal, args: PhotosSearchInput) -> Output:
    offset = offset_of(args.cursor)
    items = photo_events.search(
        db, principal, source.SearchArgs(query=args.query, album_id=args.album_id, tags=tuple(args.tags), date_from=args.date_from,
                                         date_to=args.date_to),
        photo_events.EventArgs(text=args.event, event_id=args.event_id, on_date=args.event_date),
        offset=offset, limit=args.limit,
    )
    source.attach_albums(db, principal, items)
    photos = principal.config.photos
    album_ids = set(photos.album_ids) if photos is not None and photos.album_ids else None
    fotos = [_photo_item(item, album_ids) for item in items]
    if photo_events.events_readable(principal) and items:
        events = photo_events.events_for(db, principal, [item.id for item in items])
        masker = protocol_source.masker(db, principal.tenant_id) if principal.mask_names_for("photos") else None
        for item, entry in zip(items, fotos):
            entry["termin"] = _event_value(events.get(item.id), masker)
    return Output(
        data={"fotos": fotos, "next_cursor": next_cursor(offset, args.limit, len(items))},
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
        "Liefert ein Foto als JPEG, längste Kante höchstens 1024 px, ohne Metadaten (kein Ort, keine Kamera), mit Termin, falls verknüpft. "
        "Für Bildbeschreibung und Auswahl. Volle Qualität nur über photo_get_original, falls freigegeben."
    ),
)
def photo_get_image(db, principal: Principal, args: PhotoGetInput) -> Output:
    stored_file = source.get_photo(db, principal, args.photo_id)
    # Termin vor dem Laden: load_image gibt die DB-Verbindung per Commit zurück in den Pool (1.10.2)
    data = _with_event(db, principal, args.photo_id, {"id": str(args.photo_id), "dateiname": stored_file.original_name,
                                                      "format": "image/jpeg", "max_kante_px": 1024})
    _ref, image, _mime, _reduced = source.load_image(db, principal, stored_file, original=False)
    return Output(data=data,
                  area="photos", items=[("photos", args.photo_id)], images=[(image, "image/jpeg")])


@tool(
    name="photo_get_original", title="hocX: Foto in voller Qualität", area="photos", permission=P.PHOTOS_READ, input_model=PhotoGetInput,
    description=(
        "Liefert ein Foto zum Ansehen in möglichst hoher Qualität, ohne Standort, Seriennummer, Kamera und Besitzer - nur wenn die "
        "Verbindung Originale erlaubt. Höchstens ca. 5 MB und 8000 px (grössere Bilder werden verkleinert bzw. als JPEG neu kodiert, "
        "damit Claude sie ansehen kann). Eigenes, kleineres Tageslimit. Braucht es die Datei unverändert (Layout, Druck), "
        "photo_get_original_file verwenden; zum Beschreiben und Auswählen reicht photo_get_image. Mehrere Originale nacheinander "
        "abrufen, nicht parallel - sonst meldet hocX «ausgelastet»."
    ),
)
def photo_get_original(db, principal: Principal, args: PhotoGetInput) -> Output:
    if not principal.originals_allowed:
        raise ToolDenied("originals_not_allowed", "Originale sind für diese Verbindung nicht freigegeben. Bitte photo_get_image verwenden.")
    stored_file = source.get_photo(db, principal, args.photo_id)
    data = _with_event(db, principal, args.photo_id, {"id": str(args.photo_id), "dateiname": stored_file.original_name})
    _ref, image, mime, reduced = source.load_image(db, principal, stored_file, original=True)
    data.update({"format": mime, "verkleinert": reduced})
    return Output(data=data,
                  area="photos", items=[("photos", args.photo_id)], images=[(image, mime)])


@tool(
    name="photo_get_original_file", title="hocX: Originaldatei herunterladen", area="photos", permission=P.PHOTOS_READ,
    input_model=PhotoGetInput,
    description=(
        "Für Layout und Druck: liefert keinen Bildinhalt, sondern einen Download-Link zur Originaldatei - unverändert, in voller "
        "Grösse, Pixel identisch, nicht neu kodiert; entfernt sind nur Standort, Seriennummer, Kamera und Besitzer. Dazu Dateiname, "
        "Format, Grösse und Pixelmasse. Der Link gilt 10 Minuten und nur für einen Abruf (HTTP GET ohne Anmeldung, z. B. aus der "
        "Code-Umgebung). Nur JPEG, PNG und WebP, nur wenn die Verbindung Originale erlaubt; zählt zum Tageslimit für Originale "
        "(ein ungenutzt abgelaufener Link wird zurückgebucht). Zum Ansehen photo_get_original oder photo_get_image verwenden."
    ),
)
def photo_get_original_file(db, principal: Principal, args: PhotoGetInput) -> Output:
    if not principal.originals_allowed:
        raise ToolDenied("originals_not_allowed", "Originale sind für diese Verbindung nicht freigegeben. Bitte photo_get_image verwenden.")
    stored_file = source.get_photo(db, principal, args.photo_id)
    original_links.check_file(stored_file)
    # Verfallene Links dieser Verbindung zuerst zurückbuchen, dann das neue Original zählen
    original_links.expire_due(db, connection_id=principal.connection.id)
    pending = len(principal.reservations)
    source.reserve_images(principal, original=True)
    link = original_links.issue(db, principal, stored_file)
    data = _with_event(db, principal, args.photo_id, {
        "id": str(args.photo_id), "dateiname": stored_file.original_name, "format": stored_file.mime_type,
        "groesse_bytes": stored_file.file_size_bytes, "breite": stored_file.width, "hoehe": stored_file.height,
        "download_url": link.url, "gueltig_bis": link.expires_at.isoformat(), "gueltig_minuten": original_links.LINK_MINUTES,
        "einmalig": True, "unveraendert": True,
        "hinweis": ("Datei per HTTP GET laden (ohne Anmeldung, einmalig). Pixel und Kodierung wie im Original; entfernt sind nur "
                    "Standort, Seriennummer, Kamera und Besitzer, daher kann die Datei wenige KB kleiner sein als groesse_bytes."),
    })
    # Link festschreiben, dann übernimmt er die Rückbuchung (Verfall, original_links.expire_due) statt des
    # Executors: so bucht ein späterer Fehler weder doppelt zurück noch gar nicht (Rollback ohne Link)
    db.commit()
    del principal.reservations[pending:]
    return Output(
        data=data,
        area="photos", items=[("photos", args.photo_id)],
    )
