"""Mandantenuebergreifende Fotoalben: eine Einladung (photo_album_tenant_share) laedt einen
ANDEREN Mandanten in ein eigenes Album ein - egal ob manuell erstellt oder automatisch
gefuehrt (kind='cycle'/'submission'/'submission_element', siehe PhotoAlbum.kind). Der Besitzer
bleibt photo_album.tenant_id; diese Datei verwaltet nur die Einladungen und den daraus
resultierenden Zugriffs-Radius (accessible_tenant_ids_for_album), den files.py und
access_service.py fuer alle Lese-/Schreibpruefungen an einem Album/dessen Fotos konsultieren.

Die Freigabe wirkt auf das Album als Ganzes, nicht auf eine Foto-Momentaufnahme: Fotos, die der
Besitzer-Mandant spaeter ueber seine normale Upload-/Sync-Pipeline in ein bereits geteiltes
Album einordnet (auch automatisch, z.B. photo_album_service.assign_uploaded_files/
sync_submission_uploads), werden dem akzeptierten Partner-Mandanten automatisch mit sichtbar -
kein erneutes Teilen noetig. Dass ein Zyklus/eine Abgabe selbst nur im Besitzer-Mandanten
existiert, spielt dabei keine Rolle: der Partner sieht nur die Fotos, nicht die zugrunde
liegende Zyklus-/Abgabe-Struktur.

Ausnahme: Fotos, die AUTOMATISCH in ein bereits geteiltes Album fallen, werden dort nur
vorgemerkt (photo_album_item.share_pending) - der Besitzer sieht sie sofort, Partner und
Album-Links erst nach manueller Freigabe (release_pending). Manuell hinzugefuegte Fotos und
Galerie-Uploads mit bestaetigter Freigabe sind sofort geteilt."""

from __future__ import annotations

import uuid
from dataclasses import dataclass
from datetime import UTC, datetime

from sqlalchemy import delete, func, or_, select, update
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from app.core.trash_scope import not_trashed_public_id
from app.models.entities import PhotoAlbum, PhotoAlbumItem, PhotoAlbumTenantShare, ShareLink, StoredFile, Tenant
from app.services import content_access, tenant_trust_service
from app.services.tenant_service import build_tenant_profile_image_url


def partner_level_ok(album: PhotoAlbum) -> bool:
    """Klassifizierung (K5): Partner-Organisationen sehen ein Album höchstens bis «intern» (Kanal
    share, wie geteilte Links) - ein vertrauliches Album bleibt im eigenen Mandanten."""
    return content_access.effective_level(album.classification, album.classification_min) <= content_access.INTERNAL


def partner_level_clause():
    """SQL-Form von ``partner_level_ok`` auf PhotoAlbum."""
    return content_access.effective_level_expr(PhotoAlbum) <= content_access.INTERNAL


class AlbumShareError(Exception):
    """Raised for invite/respond/revoke preconditions - routes turn this into a 4xx response."""


def accessible_tenant_ids_for_album(db: Session, album_id: uuid.UUID) -> set[int]:
    """Owner tenant plus every tenant with an ACCEPTED share - the full set allowed to see
    this album and add/remove their own photos in it."""
    album = db.get(PhotoAlbum, album_id)
    if album is None:
        return set()
    accepted = db.scalars(
        select(PhotoAlbumTenantShare.tenant_id).where(
            PhotoAlbumTenantShare.album_id == album_id,
            PhotoAlbumTenantShare.status == "accepted",
        )
    )
    return {album.tenant_id, *accepted}


def get_accessible_album(db: Session, album_id: uuid.UUID, tenant_id: int) -> PhotoAlbum | None:
    """The album if `tenant_id` may see it (owner or accepted share partner), else None - the
    single access check every album/album-item/share-link route should go through."""
    album = db.get(PhotoAlbum, album_id)
    if album is None or tenant_id not in accessible_tenant_ids_for_album(db, album_id):
        return None
    if album.tenant_id != tenant_id and not partner_level_ok(album):
        # Hochgestuftes Album: für Partner wie unbekannt (K5)
        return None
    return album


def lock_accepted_share(db: Session, album: PhotoAlbum, tenant_id: int) -> bool:
    """Sperrt (FOR SHARE) die angenommene Freigabe eines Partners bis zum Ende der Transaktion.
    True für den Besitzer (keine Freigabe nötig) oder bei bestehender Freigabe. Schreibende Wege
    eines Partners rufen das vor dem Schreiben auf, damit sie mit revoke() nacheinander laufen."""
    if album.tenant_id == tenant_id:
        return True
    return (
        db.scalar(
            select(PhotoAlbumTenantShare.tenant_id)
            .where(
                PhotoAlbumTenantShare.album_id == album.id,
                PhotoAlbumTenantShare.tenant_id == tenant_id,
                PhotoAlbumTenantShare.status == "accepted",
            )
            .with_for_update(read=True)
        )
        is not None
    )


def accessible_album_ids_for_tenant(db: Session, tenant_id: int) -> list[uuid.UUID]:
    """Albums NOT owned by `tenant_id` that it can nonetheless see via an accepted share -
    the counterpart list_albums_with_stats unions with the tenant's own albums."""
    return list(
        db.scalars(
            select(PhotoAlbumTenantShare.album_id)
            .join(PhotoAlbum, PhotoAlbum.id == PhotoAlbumTenantShare.album_id)
            .where(
                PhotoAlbumTenantShare.tenant_id == tenant_id,
                PhotoAlbumTenantShare.status == "accepted",
                # Klassifizierung (K5): vertrauliche Alben sieht der Partner nicht
                partner_level_clause(),
            )
        )
    )


def shared_album_ids(db: Session, album_ids: list[uuid.UUID]) -> set[uuid.UUID]:
    """Die Alben aus `album_ids`, die gerade geteilt sind: offene oder angenommene
    Mandanten-Freigabe oder ein aktiver (nicht widerrufener, nicht abgelaufener) Album-Link.
    Eine offene Einladung zaehlt mit, weil der Partner beim Annehmen alles Freigegebene sieht."""
    if not album_ids:
        return set()
    tenant_shared = db.scalars(
        select(PhotoAlbumTenantShare.album_id).where(
            PhotoAlbumTenantShare.album_id.in_(album_ids), PhotoAlbumTenantShare.status.in_(("pending", "accepted"))
        )
    )
    linked = db.scalars(
        select(ShareLink.album_id).where(
            ShareLink.album_id.in_(album_ids),
            ShareLink.revoked_at.is_(None),
            or_(ShareLink.expires_at.is_(None), ShareLink.expires_at > datetime.now(UTC)),
        )
    )
    return set(tenant_shared) | set(linked)


def is_album_shared(db: Session, album_id: uuid.UUID) -> bool:
    return album_id in shared_album_ids(db, [album_id])


def hides_pending_items(album: PhotoAlbum, viewer_tenant_id: int | None) -> bool:
    """Noch nicht freigegebene Fotos (share_pending) sieht nur der Besitzer-Mandant."""
    return viewer_tenant_id != album.tenant_id


def release_pending(db: Session, album_id: uuid.UUID, file_ids: list[uuid.UUID] | None = None) -> int:
    """Gibt vorgemerkte Fotos frei (alle des Albums oder nur `file_ids`) - danach sehen
    Partner und Album-Links sie. Gibt die Anzahl freigegebener Fotos zurueck."""
    statement = update(PhotoAlbumItem).where(
        PhotoAlbumItem.album_id == album_id,
        PhotoAlbumItem.share_pending.is_(True),
        # Papierkorb-Fotos bleiben vorgemerkt: «Alle freigeben» gibt nur Sichtbares frei
        not_trashed_public_id(PhotoAlbumItem.file_id),
    )
    if file_ids is not None:
        statement = statement.where(PhotoAlbumItem.file_id.in_(file_ids))
    released = db.execute(statement.values(share_pending=False)).rowcount or 0
    db.commit()
    return released


def release_stale_pending(db: Session, album_id: uuid.UUID) -> None:
    """Vor dem (erneuten) Teilen eines gerade NICHT geteilten Albums: Vormerkungen aus einer
    frueheren, inzwischen beendeten Freigabe sind bedeutungslos - wer das Album jetzt teilt,
    teilt es als Ganzes. Bleibt ungecommittet; der Aufrufer committet mit der neuen Freigabe."""
    if not is_album_shared(db, album_id):
        db.execute(
            update(PhotoAlbumItem)
            .where(PhotoAlbumItem.album_id == album_id, PhotoAlbumItem.share_pending.is_(True))
            .values(share_pending=False)
        )


@dataclass
class PendingReleaseRow:
    album_id: uuid.UUID
    album_name: str
    album_kind: str
    pending_count: int


def list_pending_releases(
    db: Session, tenant_id: int, *, readable_assignment_ids: set[int] | None = None, max_level: int | None = None,
) -> list[PendingReleaseRow]:
    """Eigene, aktuell geteilte Alben mit noch nicht freigegebenen Fotos - fuer den Hinweis
    auf der Fotos-Seite. Mit Reichweite «nur zugewiesene» (Phase 4/5) fehlen automatische Alben
    nicht lesbarer Aufträge (Name = Auftragstitel), und Abgabe-Fotos solcher Aufträge zählen nicht."""
    query = (
        select(PhotoAlbum.id, PhotoAlbum.name, PhotoAlbum.kind, func.count())
        .join(PhotoAlbumItem, PhotoAlbumItem.album_id == PhotoAlbum.id)
        .where(
            PhotoAlbum.tenant_id == tenant_id,
            PhotoAlbumItem.share_pending.is_(True),
            not_trashed_public_id(PhotoAlbumItem.file_id),  # Papierkorb-Fotos gibt man nicht frei
        )
    )
    if max_level is not None:
        # Klassifizierung (K5): Alben über der Clearance nicht nennen
        query = query.where(content_access.effective_level_expr(PhotoAlbum) <= max_level)
    if readable_assignment_ids is not None:
        from app.services.context_visibility_service import abgabe_scope_clause

        query = query.outerjoin(StoredFile, StoredFile.public_id == PhotoAlbumItem.file_id).where(
            or_(PhotoAlbum.submission_assignment_id.is_(None), PhotoAlbum.submission_assignment_id.in_(list(readable_assignment_ids))),
            abgabe_scope_clause(StoredFile.id, readable_assignment_ids),
        )
    rows = db.execute(
        query
        .group_by(PhotoAlbum.id, PhotoAlbum.name, PhotoAlbum.kind)
        .order_by(PhotoAlbum.name)
    ).all()
    shared = shared_album_ids(db, [row[0] for row in rows])
    return [
        PendingReleaseRow(album_id=row[0], album_name=row[1], album_kind=row[2], pending_count=row[3])
        for row in rows
        if row[0] in shared
    ]


@dataclass
class AlbumShareRow:
    tenant_public_id: uuid.UUID
    # Name/Profilbild nur bei Trust zwischen Besitzer und Partner (tenant_trust_service) -
    # eine offene/abgelehnte Einladung an einen fremden Mandanten verraet sonst dessen Namen.
    tenant_name: str | None
    tenant_profile_image_url: str | None
    status: str
    # "eingeladen am" (created_at) bzw. "seit" (responded_at, beim Annehmen/Ablehnen gesetzt)
    # im Teilen-Dialog.
    invited_at: datetime
    responded_at: datetime | None
    share_location: bool
    partner_public_links: bool = True
    partner_photos_public: bool = True


def list_shares_for_album(db: Session, album_id: uuid.UUID) -> list[AlbumShareRow]:
    owner_tenant_id = db.scalar(select(PhotoAlbum.tenant_id).where(PhotoAlbum.id == album_id))
    if owner_tenant_id is None:
        return []
    return list_shares_for_albums(db, [album_id], owner_tenant_id=owner_tenant_id).get(album_id, [])


def list_shares_for_albums(db: Session, album_ids: list[uuid.UUID], *, owner_tenant_id: int) -> dict[uuid.UUID, list[AlbumShareRow]]:
    """Freigaben mehrerer Alben desselben Besitzers mit zwei Abfragen (Trust, Freigaben) statt
    drei je Album - für die Albenliste (files.py::list_albums)."""
    if not album_ids:
        return {}
    trusted = tenant_trust_service.trusted_tenant_ids(db, owner_tenant_id)
    rows = db.execute(
        select(
            PhotoAlbumTenantShare.album_id,
            PhotoAlbumTenantShare.status,
            PhotoAlbumTenantShare.created_at,
            PhotoAlbumTenantShare.responded_at,
            PhotoAlbumTenantShare.share_location,
            PhotoAlbumTenantShare.partner_public_links,
            PhotoAlbumTenantShare.partner_photos_public,
            Tenant.id,
            Tenant.public_id,
            Tenant.name,
            Tenant.profile_image_path,
        )
        .join(Tenant, Tenant.id == PhotoAlbumTenantShare.tenant_id)
        .where(PhotoAlbumTenantShare.album_id.in_(album_ids))
        .order_by(PhotoAlbumTenantShare.created_at)
    ).all()
    result: dict[uuid.UUID, list[AlbumShareRow]] = {}
    for row in rows:
        result.setdefault(row.album_id, []).append(
            AlbumShareRow(
                tenant_public_id=row.public_id,
                tenant_name=row.name if row.id in trusted else None,
                tenant_profile_image_url=build_tenant_profile_image_url(row.public_id, row.profile_image_path) if row.id in trusted else None,
                status=row.status,
                invited_at=row.created_at,
                responded_at=row.responded_at,
                share_location=row.share_location,
                partner_public_links=row.partner_public_links,
                partner_photos_public=row.partner_photos_public,
            )
        )
    return result


def invite(
    db: Session, album: PhotoAlbum, *, target_tenant_id: int, invited_by: int | None, share_location: bool = True
) -> PhotoAlbumTenantShare:
    """Jedes Album ist teilbar, auch automatisch gefuehrte (kind='cycle'/'submission'/
    'submission_element'): die Freigabe wirkt auf das Album als Ganzes, nicht auf eine
    Foto-Momentaufnahme. Alles, was beim Teilen im Album liegt, ist freigegeben; Fotos, die
    spaeter automatisch ueber die Upload-/Sync-Pipeline des Besitzers hineinfallen, sind bis
    zur manuellen Freigabe nur vorgemerkt (share_pending, siehe release_pending)."""
    if target_tenant_id == album.tenant_id:
        raise AlbumShareError("Dieser Mandant besitzt das Album bereits.")
    if not partner_level_ok(album):
        # Klassifizierung (K5): «vertraulich» verlässt die eigene Organisation nicht
        raise AlbumShareError("Vertrauliche Alben lassen sich nicht mit anderen Organisationen teilen.")
    existing = db.get(PhotoAlbumTenantShare, {"album_id": album.id, "tenant_id": target_tenant_id})
    if existing is not None:
        raise AlbumShareError("Für diesen Mandanten besteht bereits eine Freigabe oder Anfrage.")
    release_stale_pending(db, album.id)
    share = PhotoAlbumTenantShare(
        album_id=album.id, tenant_id=target_tenant_id, status="pending", invited_by=invited_by, share_location=share_location
    )
    db.add(share)
    try:
        db.commit()
    except IntegrityError as exc:
        db.rollback()
        constraint = getattr(getattr(exc.orig, "diag", None), "constraint_name", None)
        if constraint != "photo_album_tenant_share_pkey":
            raise
        # Zwei gleichzeitige Einladungen an denselben Mandanten: beide sahen oben noch keine
        # Freigabe, die zweite scheitert am Primärschlüssel - dieselbe Antwort wie bei einer
        # bestehenden Freigabe statt 500 (Nachtlauf 2026-11-25). Andere Verletzungen bleiben Fehler.
        raise AlbumShareError("Für diesen Mandanten besteht bereits eine Freigabe oder Anfrage.") from None
    db.refresh(share)
    return share


def _get_share_for_update(db: Session, album_id: uuid.UUID, tenant_id: int) -> PhotoAlbumTenantShare | None:
    """Freigabezeile gesperrt und frisch laden: gleichzeitige Änderungen derselben Freigabe
    (annehmen, beenden, Einstellungen) laufen nacheinander; wer nach dem Beenden kommt, findet
    keine Zeile mehr (fachlicher Fehler statt Konflikt beim Schreiben)."""
    return db.get(
        PhotoAlbumTenantShare,
        {"album_id": album_id, "tenant_id": tenant_id},
        with_for_update=True,
        populate_existing=True,
    )


def respond(db: Session, *, album_id: uuid.UUID, tenant_id: int, accept: bool, responded_by: int | None) -> PhotoAlbumTenantShare:
    share = _get_share_for_update(db, album_id, tenant_id)
    if share is None or share.status != "pending":
        raise AlbumShareError("Keine offene Anfrage für dieses Album gefunden.")
    if accept:
        album = db.get(PhotoAlbum, album_id)
        if album is None or not partner_level_ok(album):
            # Klassifizierung (K5): nach der Einladung hochgestuftes Album - für den Partner wie
            # unbekannt, Annehmen begründet weder Freigabe noch Trust (Ablehnen bleibt möglich)
            raise AlbumShareError("Keine offene Anfrage für dieses Album gefunden.")
    share.status = "accepted" if accept else "declined"
    share.responded_by = responded_by
    share.responded_at = datetime.now(UTC)
    if accept:
        # Erstes Annehmen begruendet den Trust zwischen beiden Mandanten (bleibt bestehen).
        owner_tenant_id = db.scalar(select(PhotoAlbum.tenant_id).where(PhotoAlbum.id == album_id))
        if owner_tenant_id is not None:
            tenant_trust_service.establish(db, owner_tenant_id, tenant_id)
    db.commit()
    db.refresh(share)
    return share


def revoke(db: Session, *, album_id: uuid.UUID, tenant_id: int, acting_tenant_id: int, album_owner_tenant_id: int) -> None:
    """Either side can end a share: the owner revokes it, or the shared-with tenant leaves it -
    both are the same operation (delete the row), just from different actors."""
    if acting_tenant_id not in (album_owner_tenant_id, tenant_id):
        raise AlbumShareError("Nur der Besitzer oder der geteilte Mandant kann diese Freigabe beenden.")
    share = _get_share_for_update(db, album_id, tenant_id)
    if share is None:
        raise AlbumShareError("Keine Freigabe für diesen Mandanten gefunden.")
    # Album wie die Best-of-Berechnung sperren (Reihenfolge Freigabe -> Album), damit eine laufende
    # Berechnung nicht auf eben entfernte Einträge schreibt.
    db.execute(select(PhotoAlbum.id).where(PhotoAlbum.id == album_id).with_for_update(key_share=True))
    db.delete(share)
    # Die Fotos des ausscheidenden Partners gehen mit (nur die Album-Einträge, die Dateien bleiben
    # in seinem Mandanten): sonst blieben sie beim Besitzer sichtbar und tauchten in dessen
    # öffentlichen Links auf - auch wenn der Partner sie dort ausgeblendet hatte
    # (partner_photos_public hing an der eben gelöschten Freigabezeile).
    if tenant_id != album_owner_tenant_id:
        partner_files = select(StoredFile.public_id).where(StoredFile.tenant_id == tenant_id)
        db.execute(delete(PhotoAlbumItem).where(PhotoAlbumItem.album_id == album_id, PhotoAlbumItem.file_id.in_(partner_files)))
    # Audit MAIN-SEC-003: öffentliche Links, die der Partner auf dieses Album angelegt hat,
    # enden mit der Freigabe (resolve_active prüft den Zugriff zusätzlich beim Abruf).
    db.execute(
        update(ShareLink)
        .where(ShareLink.album_id == album_id, ShareLink.tenant_id == tenant_id, ShareLink.revoked_at.is_(None))
        .values(revoked_at=datetime.now(UTC))
    )
    db.commit()


def update_share_settings(
    db: Session,
    *,
    album: PhotoAlbum,
    tenant_id: int,
    share_location: bool | None = None,
    partner_public_links: bool | None = None,
) -> PhotoAlbumTenantShare:
    """Einstellungen des Besitzers für einen Partner (die Route prüft die Besitzerschaft):
    Standort teilen und ob der Partner das Album öffentlich verlinken darf (SEC-002)."""
    share = _get_share_for_update(db, album.id, tenant_id)
    if share is None:
        raise AlbumShareError("Keine Freigabe für diesen Mandanten gefunden.")
    if share_location is not None:
        share.share_location = share_location
    if partner_public_links is not None:
        share.partner_public_links = partner_public_links
    db.commit()
    db.refresh(share)
    return share


def set_my_photos_public(db: Session, *, album_id: uuid.UUID, tenant_id: int, value: bool) -> PhotoAlbumTenantShare:
    """Entscheidung des Partners: dürfen seine Fotos in diesem Album in öffentlichen Links
    (auch des Besitzers) erscheinen (SEC-002)."""
    share = _get_share_for_update(db, album_id, tenant_id)
    if share is None or share.status == "declined":
        raise AlbumShareError("Keine Freigabe für diesen Mandanten gefunden.")
    share.partner_photos_public = value
    db.commit()
    db.refresh(share)
    return share


def may_create_public_link(db: Session, album: PhotoAlbum, tenant_id: int) -> bool:
    """Darf `tenant_id` dieses Album öffentlich verlinken? Der Besitzer immer, ein Partner nur mit
    angenommener Freigabe und Erlaubnis des Besitzers (partner_public_links, SEC-002)."""
    if album.tenant_id == tenant_id:
        return True
    share = db.get(PhotoAlbumTenantShare, {"album_id": album.id, "tenant_id": tenant_id})
    return share is not None and share.status == "accepted" and share.partner_public_links


def tenants_hidden_from_public_links(db: Session, album_id: uuid.UUID, link_tenant_id: int) -> set[int]:
    """Mandanten, deren Fotos in einem öffentlichen Link dieses Albums fehlen müssen: Partner (nicht
    der Link-Ersteller selbst), die partner_photos_public abgeschaltet haben (SEC-002)."""
    return set(
        db.scalars(
            select(PhotoAlbumTenantShare.tenant_id).where(
                PhotoAlbumTenantShare.album_id == album_id,
                PhotoAlbumTenantShare.partner_photos_public.is_(False),
                PhotoAlbumTenantShare.tenant_id != link_tenant_id,
            )
        )
    )


def location_shared_with(db: Session, viewer_tenant_id: int, stored_file_id: int, file_tenant_id: int) -> bool:
    """Darf ein Mandant den Standort (GPS) eines Fotos sehen, das ihm über ein geteiltes Album
    zugänglich ist (IMGMETA-007)? Im eigenen Mandanten immer. Sonst nur, wenn es ein Album mit
    diesem Foto gibt, in dem beide Seiten den Standort teilen: der Betrachter ist Besitzer oder
    Partner mit share_location, und der Mandant des Fotos ebenso (ein Partner, der eigene Fotos
    in ein fremdes Album legt, unterliegt dem Schalter seiner Freigabe)."""
    if viewer_tenant_id == file_tenant_id:
        return True
    album_ids = db.scalars(
        select(PhotoAlbumItem.album_id)
        .join(StoredFile, StoredFile.public_id == PhotoAlbumItem.file_id)
        .where(StoredFile.id == stored_file_id, PhotoAlbumItem.share_pending.is_(False))
    ).all()
    for album_id in album_ids:
        owner_tenant_id = db.scalar(select(PhotoAlbum.tenant_id).where(PhotoAlbum.id == album_id))
        if owner_tenant_id is None:
            continue
        location_by_tenant = dict(
            db.execute(
                select(PhotoAlbumTenantShare.tenant_id, PhotoAlbumTenantShare.share_location).where(
                    PhotoAlbumTenantShare.album_id == album_id, PhotoAlbumTenantShare.status == "accepted"
                )
            ).all()
        )

        def shares_location(tenant_id: int) -> bool:
            return tenant_id == owner_tenant_id or location_by_tenant.get(tenant_id) is True

        if shares_location(viewer_tenant_id) and shares_location(file_tenant_id):
            return True
    return False


@dataclass
class PendingShareRequest:
    album_id: uuid.UUID
    album_name: str
    owner_tenant_name: str
    created_at: datetime


def list_pending_for_tenant(db: Session, tenant_id: int) -> list[PendingShareRequest]:
    rows = db.execute(
        select(PhotoAlbumTenantShare.album_id, PhotoAlbum.name, Tenant.name, PhotoAlbumTenantShare.created_at)
        .join(PhotoAlbum, PhotoAlbum.id == PhotoAlbumTenantShare.album_id)
        .join(Tenant, Tenant.id == PhotoAlbum.tenant_id)
        .where(
            PhotoAlbumTenantShare.tenant_id == tenant_id, PhotoAlbumTenantShare.status == "pending",
            # Klassifizierung (K5): ein nach der Einladung hochgestuftes Album nennt der Partner nie
            partner_level_clause(),
        )
        .order_by(PhotoAlbumTenantShare.created_at.desc())
    ).all()
    return [
        PendingShareRequest(album_id=row[0], album_name=row[1], owner_tenant_name=row[2], created_at=row[3])
        for row in rows
    ]
