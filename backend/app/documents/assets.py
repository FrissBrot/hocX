"""Assets des Document Studio: Bilder (Logo, Briefkopf, Hintergrund, Wasserzeichen, Grafiken)
und Schriften, mandantengebunden.

Hochgeladen werden nur Rasterbilder (PNG, JPEG, WebP), Briefpapier als PDF (wird im
Render-Worker zu einem PNG gerastert, das PDF selbst wird nicht gespeichert) und Schriften (TTF,
OTF, WOFF, WOFF2; WOFF/WOFF2 werden zu TTF/OTF entpackt, weil Typst nur diese liest), kein Code
und kein SVG. Die Art erkennt der Inhalt (Magic Bytes), nicht die Endung. Jede Datei wird auf
Viren geprüft (ClamAV), dekodiert und erst dann gespeichert. Schriften nur mit bestätigter Lizenz.
Referenzen aus Brand-Profilen und Vorlagen (``public_id``) werden immer mit dem Mandanten des
Exports aufgelöst: eine fremde ID ergibt «nicht gefunden», nie fremde Daten.
"""
from __future__ import annotations

import hashlib
import io
import logging
import uuid
from pathlib import Path
from typing import Any, Iterable

from sqlalchemy import or_, select
from sqlalchemy.orm import Session

from app import scanner
from app.core.config import settings
from app.core.storage import MAIN, InvalidObjectKey, ObjectNotFound, get_object_store, validate_key
from app.models import DocumentAsset
from app.services import upload_pipeline
from app.services.file_service import MAX_UPLOAD_BYTES

_logger = logging.getLogger(__name__)

ASSET_DIR = "document_assets"
IMAGE_TYPES = {"PNG": ("image/png", ".png"), "JPEG": ("image/jpeg", ".jpg"), "WEBP": ("image/webp", ".webp")}
FONT_SUFFIXES = {".ttf": "font/ttf", ".otf": "font/otf"}
# Endungen beim Hochladen; gespeichert wird immer TTF bzw. OTF
UPLOAD_FONT_SUFFIXES = {".ttf", ".otf", ".woff", ".woff2"}
# Schriftdateien: hochgeladen höchstens 8 MB, entpackt (WOFF/WOFF2) höchstens 24 MB
MAX_FONT_BYTES = 8 * 1024 * 1024
MAX_FONT_SFNT_BYTES = 24 * 1024 * 1024
MAX_IMAGE_PIXELS = 6000
MAX_NAME_LENGTH = 120
MAX_ORIGINAL_NAME_LENGTH = 255
# Typen, die die Asset-Route ausliefert; alles andere (z. B. ein importierter fremder MIME-Wert)
# geht als application/octet-stream und Download raus (Security-Audit 2026-11-28, C-04).
SERVABLE_MIME_TYPES = frozenset({mime for mime, _suffix in IMAGE_TYPES.values()} | set(FONT_SUFFIXES.values()))


def served_media_type(mime_type: str | None) -> tuple[str, bool]:
    """(Media-Type, als Download) für die Auslieferung eines Assets."""
    if mime_type in SERVABLE_MIME_TYPES:
        return mime_type, False
    return "application/octet-stream", True


IMAGE_CATEGORIES = ("logo", "letterhead", "background", "watermark", "graphic", "image")


class AssetValidationError(ValueError):
    """Kuratierter Fehler (Detail ist ein Text-Schlüssel aus documentPdf ``apiError.*``)."""


def list_assets(db: Session, tenant_id: int, *, kind: str | None = None) -> list[DocumentAsset]:
    statement = select(DocumentAsset).where(DocumentAsset.tenant_id == tenant_id)
    if kind:
        statement = statement.where(DocumentAsset.kind == kind)
    return list(db.scalars(statement.order_by(DocumentAsset.created_at.desc(), DocumentAsset.id.desc())))


def get_asset(db: Session, tenant_id: int, public_id: uuid.UUID | str | None) -> DocumentAsset | None:
    if public_id is None:
        return None
    try:
        value = public_id if isinstance(public_id, uuid.UUID) else uuid.UUID(str(public_id))
    except ValueError:
        return None
    return db.scalar(select(DocumentAsset).where(DocumentAsset.tenant_id == tenant_id, DocumentAsset.public_id == value))


def assets_by_ids(db: Session, tenant_id: int, ids: Iterable[uuid.UUID], *, lock: bool = False) -> dict[uuid.UUID, DocumentAsset]:
    """``lock=True``: Schlüsselsperre (FOR KEY SHARE) bis zum Commit, für Schreibpfade, die einen
    Verweis auf die Assets speichern. ``delete_asset`` wartet darauf und sieht den Verweis danach."""
    wanted = {value for value in ids if value is not None}
    if not wanted:
        return {}
    statement = select(DocumentAsset).where(DocumentAsset.tenant_id == tenant_id, DocumentAsset.public_id.in_(wanted))
    if lock:
        statement = statement.order_by(DocumentAsset.id).with_for_update(read=True, key_share=True)
    rows = db.scalars(statement)
    return {row.public_id: row for row in rows}


def read_asset(asset: DocumentAsset) -> bytes | None:
    """Inhalt aus dem Objektspeicher (Namespace «main», Key = storage_path); fehlt das Objekt
    oder ist der Key ungültig, gilt das Asset als fehlend."""
    try:
        return get_object_store().get_bytes(MAIN, asset.storage_path)
    except (ObjectNotFound, InvalidObjectKey):
        return None


# Erste vier Bytes einer rohen TrueType-/OpenType-Datei. Nur diese liest fontTools ohne Entpacken;
# WOFF/WOFF2 (zlib/Brotli je Tabelle, ohne Grössengrenze) und Sammlungen (TTC) erkennt es sonst
# selbst am Inhalt, egal welche Endung die Datei trägt.
_SFNT_SIGNATURES = (b"\x00\x01\x00\x00", b"OTTO", b"true")
_WOFF_SIGNATURES = {b"wOFF": ".woff", b"wOF2": ".woff2"}


def font_payload(filename: str, content: bytes) -> tuple[bytes | None, str]:
    """Hochgeladene Schrift prüfen: Endung und Inhalt (Magic Bytes) müssen passen, Grösse und bei
    WOFF/WOFF2 die angegebene entpackte Grösse in den Grenzen. Rohe TTF/OTF → (Bytes, Endung),
    WOFF/WOFF2 → (None, ".woff"): entpacken muss danach ``unpacked_font``.
    Fehler: AssetValidationError("apiError.invalidFont"/"fontTooLarge")."""
    import struct

    suffix = Path(filename or "").suffix.lower()
    if suffix not in UPLOAD_FONT_SUFFIXES or len(content) < 44:
        raise AssetValidationError("apiError.invalidFont")
    if len(content) > MAX_FONT_BYTES:
        raise AssetValidationError("apiError.fontTooLarge")
    signature = content[:4]
    if signature in _SFNT_SIGNATURES:
        if suffix not in FONT_SUFFIXES:
            raise AssetValidationError("apiError.invalidFont")
        return content, ".otf" if signature == b"OTTO" else ".ttf"
    if _WOFF_SIGNATURES.get(signature) != suffix:
        raise AssetValidationError("apiError.invalidFont")
    flavor = content[4:8]
    # WOFF-/WOFF2-Kopf: totalSfntSize (uint32, Byte 16) = Grösse der entpackten Schrift. Das ist nur
    # eine Vorprüfung - die Angaben stammen aus der Datei. Entpackt wird ausschliesslich im
    # Render-Worker (Speicherlimit, Timeout), nie im API-Prozess (Nachtlauf 2026-12-01).
    total_sfnt = struct.unpack(">I", content[16:20])[0]
    if flavor not in _SFNT_SIGNATURES or total_sfnt <= 0 or total_sfnt > MAX_FONT_SFNT_BYTES:
        raise AssetValidationError("apiError.invalidFont")
    if signature == b"wOFF":
        # Tabellenverzeichnis: Summe der entpackten Längen muss zur Kopfangabe passen
        num_tables = struct.unpack(">H", content[12:14])[0]
        if num_tables == 0 or len(content) < 44 + 20 * num_tables:
            raise AssetValidationError("apiError.invalidFont")
        original = sum(struct.unpack(">I", content[44 + 20 * index + 12:44 + 20 * index + 16])[0] for index in range(num_tables))
        if original > MAX_FONT_SFNT_BYTES:
            raise AssetValidationError("apiError.invalidFont")
    return None, ".woff"


def _upload_render_error(exc, key: str) -> Exception:
    """Render-Worker-Fehler bei einem Upload: überlastete Worker sind ein Betriebsproblem (kein
    ValueError, landet über den globalen Handler im Fehlerprotokoll); Abbruch durch Timeout,
    Speicherlimit oder unlesbare Datei bleibt die kuratierte Meldung, mit Diagnose im Log
    (Security-Review Integration 1.13, N2)."""
    if getattr(exc, "key", None) == "error.busy":
        return RuntimeError(f"Render-Worker überlastet beim Upload: {exc}")
    _logger.warning("Upload im Render-Worker abgelehnt (%s): %s", getattr(exc, "key", "?"), getattr(exc, "detail", None))
    return AssetValidationError(key)


async def unpacked_font(content: bytes, tenant_id: int | None) -> tuple[bytes, str]:  # loop-ok: nur im Worker-Thread (wie create_asset)
    """WOFF/WOFF2 → TTF/OTF im Render-Worker (DocumentRenderer.unpack_font)."""
    from app.documents.renderer import DocumentRenderError, get_renderer

    try:
        data = await get_renderer().unpack_font(content, max_bytes=MAX_FONT_SFNT_BYTES, tenant_id=tenant_id)
    except DocumentRenderError as exc:
        raise _upload_render_error(exc, "apiError.invalidFont") from exc
    if data[:4] not in _SFNT_SIGNATURES:
        raise AssetValidationError("apiError.invalidFont")
    return data, ".otf" if data[:4] == b"OTTO" else ".ttf"


def font_family_of(content: bytes) -> str:
    from fontTools.ttLib import TTFont

    if content[:4] not in _SFNT_SIGNATURES:
        raise AssetValidationError("apiError.invalidFont")
    font = TTFont(io.BytesIO(content), lazy=True, fontNumber=0)
    try:
        name_table = font["name"]
        family = name_table.getDebugName(16) or name_table.getDebugName(1)
        if not family or not font.getBestCmap():
            raise AssetValidationError("apiError.invalidFont")
        family = str(family).strip()
        # Der Name stammt aus der Datei: Steuerzeichen (v. a. NUL, das PostgreSQL nicht speichert)
        # machen die Schrift ungültig, statt beim Speichern mit DataError (500) zu scheitern.
        if not family or upload_pipeline._CONTROL_CHARS.search(family):
            raise AssetValidationError("apiError.invalidFont")
        return family
    finally:
        font.close()


def _validated_image(content: bytes) -> tuple[str, str, int, int]:
    """Bild-Asset im Parser-Dienst prüfen (C-06: Image.verify() und Kopf); hier nur Format und
    Grösse gegen die Liste. Ist der Dienst nicht erreichbar, wirft das ParserUnavailable (503-artig
    im Fehlerprotokoll) statt ein ungeprüftes Bild anzunehmen."""
    from app.parser import client as parser_client

    try:
        result = parser_client.call("asset_image", content).result
    except (parser_client.ParserRejected, parser_client.ParserFailed) as exc:
        raise AssetValidationError("apiError.invalidImage") from exc
    if result["format"] not in IMAGE_TYPES or max(result["width"], result["height"]) > MAX_IMAGE_PIXELS:
        raise AssetValidationError("apiError.invalidImage")
    mime, suffix = IMAGE_TYPES[result["format"]]
    return mime, suffix, result["width"], result["height"]


async def create_asset(  # loop-ok: nur im Worker-Thread (core/offload.run_coroutine_in_thread bzw. Galerie-Ingest)
    db: Session,
    tenant_id: int,
    *,
    kind: str,
    filename: str,
    content: bytes,
    user_id: int | None,
    category: str | None = None,
    name: str | None = None,
    license_confirmed: bool = False,
    pdf_page: int = 1,
) -> DocumentAsset:
    """``license_confirmed``: Pflicht für Schriften (die Organisation darf sie verwenden).
    ``pdf_page``: Seite eines Briefpapier-PDFs (nur Kategorie «letterhead»), 1 = erste Seite."""
    if kind not in ("image", "font"):
        raise AssetValidationError("apiError.invalidKind")
    # Name und Dateiname kommen aus dem Multipart-Formular, das NulGuardMiddleware nicht prüft:
    # Steuerzeichen (v. a. NUL, das PostgreSQL nicht speichert) entfernen statt mit DataError zu
    # scheitern, und die Länge begrenzen wie beim Umbenennen (Nachtlauf 2026-12-01).
    filename = upload_pipeline._CONTROL_CHARS.sub("", filename or "").strip()[:MAX_ORIGINAL_NAME_LENGTH]
    name = upload_pipeline._CONTROL_CHARS.sub("", name or "").strip()[:MAX_NAME_LENGTH]
    if len(content) > MAX_UPLOAD_BYTES:
        raise AssetValidationError("apiError.tooLarge")
    font_family = None
    width = height = None
    is_pdf = kind == "image" and content[:5] == b"%PDF-"
    if kind == "font" and not license_confirmed:
        raise AssetValidationError("apiError.fontLicense")
    if is_pdf and category != "letterhead":
        # PDF nur als Briefpapier; sonst wie jedes andere Nicht-Bild abweisen
        raise AssetValidationError("apiError.invalidImage")
    if kind == "image" and not is_pdf:
        mime_type, suffix, width, height = _validated_image(content)
        category = category if category in IMAGE_CATEGORIES else "image"
    elif kind == "font":
        raw, suffix = font_payload(filename, content)
        if raw is None:
            # WOFF/WOFF2: die hochgeladene Datei vor dem Entpacken prüfen, die entpackte danach
            await _require_clean(content)
            content, suffix = await unpacked_font(content, tenant_id)
        mime_type = FONT_SUFFIXES[suffix]
        try:
            font_family = font_family_of(content)
        except AssetValidationError:
            raise
        except Exception as exc:  # noqa: BLE001 - jede fontTools-Ausnahme heisst «keine gültige Schrift»
            raise AssetValidationError("apiError.invalidFont") from exc
        category = "font"
    # Virenscan auf der hochgeladenen Datei (beim PDF vor dem Rastern, bei WOFF zusätzlich die
    # entpackte Schrift, die gespeichert wird)
    await _require_clean(content)
    if is_pdf:
        content = await _rasterized_pdf(content, pdf_page, tenant_id)
        mime_type, suffix, width, height = _validated_image(content)
    # Assets zählen zum Speicherkontingent des Mandanten wie jede andere Datei (Nachtlauf
    # 2026-11-19: vorher weder geprüft noch gezählt).
    try:
        upload_pipeline.enforce_tenant_storage_quota(db, tenant_id=tenant_id, incoming_bytes=len(content))
    except upload_pipeline.UploadRejected as exc:
        raise AssetValidationError("apiError.quotaExceeded") from exc
    key = validate_key(f"{ASSET_DIR}/tenant-{tenant_id}/{uuid.uuid4().hex}{suffix}")
    store = get_object_store()
    store.put_bytes(db, MAIN, key, content, content_type=mime_type)
    asset = DocumentAsset(
        tenant_id=tenant_id,
        kind=kind,
        category=category,
        name=name or Path(filename).stem[:MAX_NAME_LENGTH] or kind,
        original_name=filename,
        mime_type=mime_type,
        storage_path=key,
        file_size_bytes=len(content),
        checksum_sha256=hashlib.sha256(content).hexdigest(),
        width_px=width,
        height_px=height,
        font_family=font_family,
        created_by=user_id,
    )
    if kind == "font":
        from datetime import UTC, datetime

        asset.license_confirmed_at = datetime.now(UTC)
        asset.license_confirmed_by = user_id
    db.add(asset)
    try:
        db.flush()
    except Exception:
        # Registrierung rollt mit der Transaktion zurück; das Objekt selbst entfernen.
        store.discard_unregistered(MAIN, key)
        raise
    return asset


async def _require_clean(content: bytes) -> None:  # loop-ok: nur im Worker-Thread (wie create_asset)
    status = (await scanner.scan_many([content], host=settings.clamav_host, port=settings.clamav_port))[0]
    if status == "infected":
        raise AssetValidationError("apiError.infected")
    if status != "clean":
        # «error» und «pending» (ClamAV nicht erreichbar/kein Slot): Assets haben keinen Scan-Status
        # und keinen Rescan - fail-closed ablehnen, die Person versucht es später erneut
        # (Security-Audit 2026-11-28, C-03).
        raise AssetValidationError("apiError.scanFailed")


async def _rasterized_pdf(content: bytes, page_number: int, tenant_id: int) -> bytes:  # loop-ok: nur im Worker-Thread (wie create_asset)
    """Briefpapier-PDF → PNG einer Seite, im Render-Worker (Speicherlimit, Timeout). Das PDF
    erreicht weder Typst noch den Speicher."""
    from app.documents.renderer import DocumentRenderError, get_renderer

    if page_number not in (1, 2):
        raise AssetValidationError("apiError.invalidImage")
    try:
        png, _pages = await get_renderer().rasterize_upload(content, page_number=page_number, tenant_id=tenant_id)
    except DocumentRenderError as exc:
        raise _upload_render_error(exc, "apiError.invalidPdf") from exc
    return png


def asset_references(db: Session, asset: DocumentAsset) -> list[dict[str, Any]]:
    """Wo ein Asset verwendet wird (Brand-Profile, Vorlagen-Entwürfe und -Veröffentlichungen,
    Komponenten). Ein verwendetes Asset kann nicht gelöscht werden: veröffentlichte Revisionen
    und historische Exporte müssen reproduzierbar bleiben."""
    from app.models import DocumentBrand, DocumentBrandRevision, DocumentComponent, DocumentTemplate, DocumentTemplateRevision, Tenant

    needle = str(asset.public_id)
    references: list[dict[str, Any]] = []
    brand_rows = db.execute(
        select(DocumentBrand.public_id, _brand_display_name().label("name"))
        .join(DocumentBrandRevision, DocumentBrandRevision.brand_id == DocumentBrand.id)
        .join(Tenant, Tenant.id == DocumentBrand.tenant_id)
        .where(DocumentBrand.tenant_id == asset.tenant_id, DocumentBrandRevision.tokens_json.cast(_text_type()).contains(needle))
        .distinct()
    ).all()
    references += [{"kind": "brand", "id": str(row.public_id), "name": row.name} for row in brand_rows]
    template_rows = db.execute(
        select(DocumentTemplate.public_id, DocumentTemplate.name)
        .join(DocumentTemplateRevision, DocumentTemplateRevision.template_id == DocumentTemplate.id)
        .where(DocumentTemplate.tenant_id == asset.tenant_id, DocumentTemplateRevision.content_json.cast(_text_type()).contains(needle))
        .distinct()
    ).all()
    references += [{"kind": "template", "id": str(row.public_id), "name": row.name} for row in template_rows]
    component_rows = db.execute(
        select(DocumentComponent.public_id, DocumentComponent.name).where(
            DocumentComponent.tenant_id == asset.tenant_id, DocumentComponent.node_json.cast(_text_type()).contains(needle)
        )
    ).all()
    references += [{"kind": "component", "id": str(row.public_id), "name": row.name} for row in component_rows]
    return references


def _text_type():
    from sqlalchemy import Text

    return Text()


def delete_asset(db: Session, asset: DocumentAsset) -> None:
    # Erst sperren, dann Verwendungen suchen: Verweise stehen nur im JSON (kein Fremdschlüssel).
    # Ein gleichzeitiges Speichern eines Brand-Profils hält eine Schlüsselsperre auf dem Asset
    # (assets_by_ids(lock=True)); FOR UPDATE wartet darauf, die Suche danach sieht die neue
    # Revision (READ COMMITTED). Ohne Sperre zeigte das Profil danach auf ein gelöschtes Asset.
    db.flush()
    locked = db.scalar(select(DocumentAsset).where(DocumentAsset.id == asset.id).with_for_update().execution_options(populate_existing=True))
    if locked is None:
        return  # gleichzeitig schon gelöscht
    if asset_references(db, asset):
        raise AssetValidationError("apiError.assetInUse")
    storage_path = asset.storage_path
    db.delete(asset)
    db.flush()
    # Tombstone in derselben Transaktion; physisch löscht der Job storage_purge nach dem Commit.
    try:
        get_object_store().delete(db, MAIN, storage_path)
    except InvalidObjectKey:
        pass


def rename_asset(asset: DocumentAsset, *, name: str | None = None, category: str | None = None) -> DocumentAsset:
    if name is not None and name.strip():
        asset.name = name.strip()[:MAX_NAME_LENGTH]
    if category is not None and asset.kind == "image" and category in IMAGE_CATEGORIES:
        asset.category = category
    return asset


def asset_usage(db: Session, tenant_id: int, assets: list[DocumentAsset], *, include_drafts: bool = True) -> dict[int, list[str]]:
    """Asset → Namen der aktiven Brand-Profile und Vorlagen, die es im aktuellen Stand nutzen
    (gültige Brand-Revision, veröffentlichte Revision bzw. Entwurf, Komponenten). Für die
    Anzeige «In …»; ob ein Asset gelöscht werden darf, prüft ``asset_references`` über alle
    Revisionen. ``include_drafts=False``: nur veröffentlichte Stände (wer keine Entwürfe sieht)."""
    from app.models import DocumentBrand, DocumentBrandRevision, DocumentComponent, DocumentTemplate, DocumentTemplateRevision, Tenant

    if not assets:
        return {}
    text_type = _text_type()
    sources: list[tuple[str, str]] = []
    sources += db.execute(
        select(_brand_display_name(), DocumentBrandRevision.tokens_json.cast(text_type))
        .join(DocumentBrandRevision, (DocumentBrandRevision.brand_id == DocumentBrand.id) & (DocumentBrandRevision.revision == DocumentBrand.current_revision))
        .join(Tenant, Tenant.id == DocumentBrand.tenant_id)
        .where(DocumentBrand.tenant_id == tenant_id, DocumentBrand.archived_at.is_(None))
    ).all()
    sources += db.execute(
        select(DocumentTemplate.name, DocumentTemplateRevision.content_json.cast(text_type))
        .join(DocumentTemplateRevision, DocumentTemplateRevision.template_id == DocumentTemplate.id)
        .where(
            DocumentTemplate.tenant_id == tenant_id,
            DocumentTemplate.status == "active",
            or_(DocumentTemplateRevision.id == DocumentTemplate.published_revision_id, *([DocumentTemplateRevision.status == "draft"] if include_drafts else [])),
        )
    ).all()
    sources += db.execute(
        select(DocumentComponent.name, DocumentComponent.node_json.cast(text_type)).where(DocumentComponent.tenant_id == tenant_id)
    ).all()
    usage: dict[int, list[str]] = {}
    for asset in assets:
        needle = str(asset.public_id)
        names = [name for name, payload in sources if payload and needle in payload]
        usage[asset.id] = list(dict.fromkeys(names))
    return usage


def duplicate_groups(assets: list[DocumentAsset]) -> dict[int, tuple[int, str]]:
    """Asset → (Anzahl gleicher Dateien, Gruppenschlüssel) für Dateien mit gleicher Prüfsumme und
    Art im Verein, nur wenn es mehr als eine gibt."""
    groups: dict[tuple[str, str], list[DocumentAsset]] = {}
    for asset in assets:
        if asset.checksum_sha256:
            groups.setdefault((asset.kind, asset.checksum_sha256), []).append(asset)
    return {
        asset.id: (len(items), f"{kind}:{checksum[:16]}")
        for (kind, checksum), items in groups.items()
        if len(items) > 1
        for asset in items
    }


def merge_duplicates(db: Session, tenant_id: int) -> int:
    """Gleiche Dateien zusammenführen: je Gruppe bleibt die verwendete bzw. älteste Datei, nicht
    verwendete Kopien werden gelöscht. Verwendete Kopien bleiben (Revisionen und Exporte müssen
    reproduzierbar bleiben). Gibt die Anzahl entfernter Dateien zurück. Kein Commit."""
    assets = list_assets(db, tenant_id)
    groups: dict[tuple[str, str], list[DocumentAsset]] = {}
    for asset in assets:
        if asset.checksum_sha256:
            groups.setdefault((asset.kind, asset.checksum_sha256), []).append(asset)
    removed = 0
    for items in groups.values():
        if len(items) < 2:
            continue
        referenced = {asset.id for asset in items if asset_references(db, asset)}
        ordered = sorted(items, key=lambda asset: (asset.id not in referenced, asset.created_at, asset.id))
        for asset in ordered[1:]:
            if asset.id in referenced:
                continue
            try:
                delete_asset(db, asset)
            except AssetValidationError:
                continue  # inzwischen verwendet (gleichzeitig gespeichert): Kopie bleibt
            removed += 1
    return removed


def _brand_display_name():
    """Angezeigter Profilname in SQL (wie brand_service.display_name; Join auf Tenant nötig)."""
    from app.documents.brand_service import display_name_column

    return display_name_column()
