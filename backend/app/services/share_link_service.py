"""Oeffentliche Download-Links fuer Dateien/Fotos: der Token IST die Authentifizierung (Teil
der URL, siehe frontend's /share/[token] Seite), analog zu submission_link_service.py. Ein
Link zeigt entweder auf eine feste Dateiauswahl (share_link_file) oder "live" auf ein ganzes
Album (album_id gesetzt - zeigt immer den aktuellen Album-Inhalt, auch neu hinzugefuegte
Fotos)."""

from __future__ import annotations

import secrets
import uuid
from dataclasses import dataclass
from datetime import UTC, datetime

from sqlalchemy import and_, func, or_, select
from sqlalchemy.orm import Session

from app.core.trash_scope import not_trashed_public_id
from app.models.entities import AppUser, PhotoAlbum, PhotoAlbumItem, ShareLink, ShareLinkFile, StoredFile
from app.services import photo_album_share_service
from app.services.photo_metadata_privacy import MetadataPolicy

# 24 Bytes = 192 Bit Entropie, als URL-safe Base64 (32 Zeichen) - nicht erratbar. Gleiches Mass
# wie submission_link_service.generate_token().
_TOKEN_BYTES = 24


def generate_token() -> str:
    return secrets.token_urlsafe(_TOKEN_BYTES)


class ShareLinkError(Exception):
    """Raised for create() preconditions - the route turns this into a 422."""


DEFAULT_METADATA_POLICY = MetadataPolicy(location=False, capture_date=True, camera=False)


def _metadata_columns(policy: MetadataPolicy) -> dict[str, bool]:
    return {"share_location": policy.location, "share_capture_date": policy.capture_date, "share_camera": policy.camera}


def metadata_policy_for(link: ShareLink) -> MetadataPolicy:
    return MetadataPolicy(location=link.share_location, capture_date=link.share_capture_date, camera=link.share_camera)


def create_for_files(
    db: Session,
    *,
    tenant_id: int,
    name: str,
    file_ids: list[uuid.UUID],
    expires_at: datetime | None,
    created_by: int | None,
    metadata: MetadataPolicy = DEFAULT_METADATA_POLICY,
) -> ShareLink:
    if not file_ids or len(file_ids) > 200:
        raise ShareLinkError("Bitte 1 bis 200 Dateien auswählen.")
    link = ShareLink(
        tenant_id=tenant_id, name=name, token=generate_token(), expires_at=expires_at, created_by=created_by, **_metadata_columns(metadata)
    )
    db.add(link)
    db.flush()
    db.add_all([ShareLinkFile(share_link_id=link.id, file_id=file_id) for file_id in dict.fromkeys(file_ids)])
    db.commit()
    db.refresh(link)
    return link


def create_for_album(
    db: Session,
    *,
    tenant_id: int,
    name: str,
    album: PhotoAlbum,
    expires_at: datetime | None,
    created_by: int | None,
    metadata: MetadataPolicy = DEFAULT_METADATA_POLICY,
) -> ShareLink:
    photo_album_share_service.release_stale_pending(db, album.id)
    link = ShareLink(
        tenant_id=tenant_id,
        name=name,
        token=generate_token(),
        album_id=album.id,
        expires_at=expires_at,
        created_by=created_by,
        **_metadata_columns(metadata),
    )
    db.add(link)
    db.commit()
    db.refresh(link)
    return link


def set_expiry(db: Session, link: ShareLink, expires_at: datetime | None) -> None:
    link.expires_at = expires_at
    db.commit()
    db.refresh(link)


def revoke(db: Session, link: ShareLink) -> None:
    link.revoked_at = datetime.now(UTC)
    db.commit()


def resolve_active(db: Session, token: str) -> ShareLink | None:
    """None for an unknown, revoked, or expired token - callers don't distinguish which, so a
    guesser can't learn whether a token ever existed."""
    link = db.scalar(select(ShareLink).where(ShareLink.token == token))
    if link is None or link.revoked_at is not None:
        return None
    if link.expires_at is not None and link.expires_at <= datetime.now(UTC):
        return None
    from app.services.tenant_deletion_service import tenant_locked

    if tenant_locked(db, link.tenant_id):  # zur Löschung vorgemerkt (1.13): wie unbekannt
        return None
    # Audit MAIN-SEC-003: Ein Album-Link gilt nur, solange der anlegende Mandant das Album
    # noch sehen darf (Besitzer oder angenommene Freigabe). Sonst überlebte der Link eines
    # Partners den Widerruf der Album-Freigabe.
    if link.album_id is not None and link.tenant_id not in photo_album_share_service.accessible_tenant_ids_for_album(db, link.album_id):
        return None
    # SEC-002: Partner-Links gelten nur, solange der Besitzer öffentliche Links erlaubt.
    if link.album_id is not None:
        album = db.get(PhotoAlbum, link.album_id)
        if album is None or not photo_album_share_service.may_create_public_link(db, album, link.tenant_id):
            return None
    return link


def can_manage(db: Session, link: ShareLink, tenant_id: int) -> bool:
    """Anlegender Mandant oder Besitzer des verlinkten Albums (MAIN-SEC-003: der Besitzer
    muss Links von Partnern auf sein Album sehen und widerrufen können)."""
    if link.tenant_id == tenant_id:
        return True
    if link.album_id is None:
        return False
    return db.scalar(select(PhotoAlbum.tenant_id).where(PhotoAlbum.id == link.album_id)) == tenant_id


def _album_link_items(db: Session, album_id: uuid.UUID, link_tenant_id: int):
    """Album-Einträge, die ein öffentlicher Link des Mandanten link_tenant_id zeigt - einzige
    Stelle für diese Regeln (öffentliche Seite und Anzahl in der Linkübersicht)."""
    # Noch nicht freigegebene Fotos (share_pending) gehoeren nicht in den oeffentlichen Link,
    # ebenso Fotos von Partnern, die das fuer ihre Fotos abgeschaltet haben (SEC-002).
    statement = select(PhotoAlbumItem.file_id).where(PhotoAlbumItem.album_id == album_id, PhotoAlbumItem.share_pending.is_(False))
    # Nur Fotos von Besitzer und angenommenen Partnern: Einträge eines Mandanten, dessen
    # Freigabe endete (Altbestand vor photo_album_share_service.revoke), bleiben draussen.
    statement = statement.where(
        select(StoredFile.id)
        .where(
            StoredFile.public_id == PhotoAlbumItem.file_id,
            StoredFile.tenant_id.in_(photo_album_share_service.accessible_tenant_ids_for_album(db, album_id)),
        )
        .exists()
    )
    hidden_tenant_ids = photo_album_share_service.tenants_hidden_from_public_links(db, album_id, link_tenant_id)
    if hidden_tenant_ids:
        statement = statement.where(
            ~select(StoredFile.id)
            .where(StoredFile.public_id == PhotoAlbumItem.file_id, StoredFile.tenant_id.in_(hidden_tenant_ids))
            .exists()
        )
    return statement


def file_ids_for_link(db: Session, link: ShareLink) -> list[uuid.UUID]:
    if link.album_id is not None:
        return list(db.scalars(_album_link_items(db, link.album_id, link.tenant_id)))
    # Papierkorb: der Eintrag bleibt (Wiederherstellen bringt die Freigabe zurück), die Datei
    # erscheint aber nicht mehr im Link.
    return list(
        db.scalars(
            select(ShareLinkFile.file_id).where(ShareLinkFile.share_link_id == link.id, not_trashed_public_id(ShareLinkFile.file_id))
        )
    )


def link_contains_file(db: Session, link: ShareLink, file_id: uuid.UUID) -> bool:
    """Gezielte Einzelprüfung zu file_ids_for_link (Audit Dateien/Fotos): jede Vorschau- und
    Ansichtsanfrage eines öffentlichen Album-Links lud vorher das ganze Album (O(n²) bei n
    Thumbnails). Gleiche Regeln: nur freigegebene Album-Einträge, ohne Partner, die ihre Fotos
    aus öffentlichen Links ausgeblendet haben."""
    if link.album_id is not None:
        in_album = db.scalar(
            select(PhotoAlbumItem.file_id).where(
                PhotoAlbumItem.album_id == link.album_id,
                PhotoAlbumItem.file_id == file_id,
                PhotoAlbumItem.share_pending.is_(False),
            )
        )
        if in_album is None:
            return False
        file_tenant_id = db.scalar(select(StoredFile.tenant_id).where(StoredFile.public_id == file_id))
        if file_tenant_id not in photo_album_share_service.accessible_tenant_ids_for_album(db, link.album_id):
            return False  # Freigabe des Mandanten beendet, siehe file_ids_for_link
        hidden_tenant_ids = photo_album_share_service.tenants_hidden_from_public_links(db, link.album_id, link.tenant_id)
        if hidden_tenant_ids:
            hidden = db.scalar(
                select(StoredFile.id).where(StoredFile.public_id == file_id, StoredFile.tenant_id.in_(hidden_tenant_ids))
            )
            if hidden is not None:
                return False
        return True
    return (
        db.scalar(
            select(ShareLinkFile.file_id).where(
                ShareLinkFile.share_link_id == link.id, ShareLinkFile.file_id == file_id, not_trashed_public_id(ShareLinkFile.file_id)
            )
        )
        is not None
    )


@dataclass
class ShareLinkOverviewRow:
    link: ShareLink
    album_name: str | None
    file_count: int
    created_by_name: str | None


def list_for_tenant(db: Session, tenant_id: int) -> list[ShareLinkOverviewRow]:
    # Eigene Links plus Links von Partnern auf eigene Alben (MAIN-SEC-003).
    owned_album_ids = select(PhotoAlbum.id).where(PhotoAlbum.tenant_id == tenant_id)
    links = list(
        db.scalars(
            select(ShareLink)
            .where(or_(ShareLink.tenant_id == tenant_id, ShareLink.album_id.in_(owned_album_ids)))
            .order_by(ShareLink.created_at.desc())
        )
    )
    if not links:
        return []

    album_ids = [link.album_id for link in links if link.album_id is not None]
    album_names = {}
    if album_ids:
        album_names = dict(db.execute(select(PhotoAlbum.id, PhotoAlbum.name).where(PhotoAlbum.id.in_(album_ids))).all())

    user_ids = [link.created_by for link in links if link.created_by is not None]
    user_names = {}
    if user_ids:
        user_names = dict(db.execute(select(AppUser.id, AppUser.display_name).where(AppUser.id.in_(user_ids))).all())

    file_link_ids = [link.id for link in links if link.album_id is None]
    file_counts_by_link: dict[uuid.UUID, int] = {}
    if file_link_ids:
        # Nur geprüfte Dateien zählen - die öffentliche Seite zeigt nur diese (Audit Dateien/Fotos).
        rows = db.execute(
            select(ShareLinkFile.share_link_id, func.count())
            .join(ShareLink, ShareLink.id == ShareLinkFile.share_link_id)
            .join(StoredFile, and_(StoredFile.public_id == ShareLinkFile.file_id, StoredFile.tenant_id == ShareLink.tenant_id))
            .where(ShareLinkFile.share_link_id.in_(file_link_ids), StoredFile.scan_status == "clean")
            .group_by(ShareLinkFile.share_link_id)
        ).all()
        file_counts_by_link = dict(rows)

    # Je (Album, Link-Mandant) dieselben Regeln wie die öffentliche Seite (file_ids_for_link):
    # ohne Partner, die ihre Fotos aus öffentlichen Links genommen haben, und ohne Altbestand
    # beendeter Freigaben - sonst zeigt die Übersicht mehr Dateien, als der Link enthält.
    album_item_counts: dict[tuple[uuid.UUID, int], int] = {}
    for key in {(link.album_id, link.tenant_id) for link in links if link.album_id is not None}:
        visible = _album_link_items(db, key[0], key[1]).subquery()
        album_item_counts[key] = int(
            db.scalar(
                select(func.count())
                .select_from(visible)
                .join(StoredFile, StoredFile.public_id == visible.c.file_id)
                .where(StoredFile.scan_status == "clean")
            )
            or 0
        )

    results = []
    for link in links:
        if link.album_id is not None:
            file_count = album_item_counts.get((link.album_id, link.tenant_id), 0)
            album_name = album_names.get(link.album_id)
        else:
            file_count = file_counts_by_link.get(link.id, 0)
            album_name = None
        results.append(
            ShareLinkOverviewRow(
                link=link,
                album_name=album_name,
                file_count=file_count,
                created_by_name=user_names.get(link.created_by) if link.created_by is not None else None,
            )
        )
    return results


def status_for(link: ShareLink) -> str:
    if link.revoked_at is not None:
        return "revoked"
    if link.expires_at is not None and link.expires_at <= datetime.now(UTC):
        return "expired"
    return "active"


from app.models.entities import GalleryImage  # noqa: E402
from app.services.media_kind import is_gallery_media_mime  # noqa: E402


def content_kinds(db: Session, links: list[ShareLink]) -> dict[uuid.UUID, set[str]]:
    """Was ein Link öffentlich macht: «photos» (Album oder Bilder) und/oder «files» (Dokumente).
    Für die Rechteprüfung beim Auflisten/Widerrufen (photos.read bzw. files.read, Phase 3)."""
    kinds: dict[uuid.UUID, set[str]] = {link.id: ({"photos"} if link.album_id is not None else set()) for link in links}
    file_link_ids = [link.id for link in links if link.album_id is None]
    if file_link_ids:
        gallery_ids = select(GalleryImage.stored_file_id)
        rows = db.execute(
            select(ShareLinkFile.share_link_id, StoredFile.mime_type, StoredFile.id.in_(gallery_ids))
            .join(ShareLink, ShareLink.id == ShareLinkFile.share_link_id)
            .join(StoredFile, and_(StoredFile.public_id == ShareLinkFile.file_id, StoredFile.tenant_id == ShareLink.tenant_id))
            .where(ShareLinkFile.share_link_id.in_(file_link_ids))
        ).all()
        for link_id, mime, in_gallery in rows:
            # Galerie-Videos (1.10) sind Galerie-Medien wie Fotos (photos.read); andere Videos Dateien
            photo = bool(mime and mime.startswith("image/")) or (is_gallery_media_mime(mime) and bool(in_gallery))
            kinds[link_id].add("photos" if photo else "files")
    return kinds


def may_see(user_can, kinds: set[str]) -> bool:
    """user_can: CurrentUser.can. Ein Link ist nur sichtbar/widerrufbar, wenn man alles darin selbst
    sehen darf - sonst öffnete die Token-URL Inhalte, die man im Verein nicht lesen darf."""
    from app.core.permissions import P

    return ("photos" not in kinds or user_can(P.PHOTOS_READ)) and ("files" not in kinds or user_can(P.FILES_READ))
