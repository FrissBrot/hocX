"""Logo der Organisation in der Bibliothek des Document Studio (1.15).

Das Logo der Organisation (``tenant.profile_image_path``, Organisationsprofil und Einrichtung)
erscheint automatisch als Bild der Kategorie «Logos» in Document Studio › Bilder und Schriften,
damit Vorlagen es wie jedes andere Bild verwenden können. Genau ein Bibliothekseintrag je
Mandant trägt die Markierung ``document_asset.tenant_logo_source`` (Pfad des Profilbilds, aus dem
er zuletzt übernommen wurde; Migration 1030, eindeutiger Index).

- Neues oder ersetztes Logo: der bestehende Eintrag bekommt die neue Datei (keine Dublette); die
  alte Datei wird im Objektspeicher zum Löschen vorgemerkt.
- Logo entfernt: ein unbenutzter Eintrag wird gelöscht; ein verwendeter bleibt als gewöhnliches
  Bild (Markierung weg), damit nichts verwaist. Das Signet und das Logo im Erscheinungsbild folgen
  ohnehin direkt dem Organisationslogo (brand_service.resolve_brand) und fallen dann auf «leer»
  bzw. die Initialen zurück.
- Bestand: beim ersten Öffnen der Bibliothek nach dem Update (``ensure_tenant_logo_asset`` in
  GET /document-assets), ohne Knopf. Idempotent: ohne Änderung am Logo passiert nichts.

Keine neue Upload-Strecke: die Datei ist das beim Hochladen im Parser-Dienst geprüfte und als PNG
neu kodierte Profilbild (tenant_service._normalize_tenant_profile_image); sie wird hier zusätzlich
wie jedes Bild-Asset im Parser-Dienst geprüft (assets._validated_image) und zählt zum
Speicherkontingent. Alles mandantengebunden (tenant_id des Profilbilds).
"""
from __future__ import annotations

import hashlib
import uuid

from sqlalchemy import select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from app.core.storage import MAIN, InvalidObjectKey, ObjectNotFound, get_object_store, validate_key
from app.documents import assets as asset_service
from app.models import DocumentAsset, Tenant
from app.services import upload_pipeline


def tenant_logo_asset(db: Session, tenant_id: int) -> DocumentAsset | None:
    return db.scalar(select(DocumentAsset).where(DocumentAsset.tenant_id == tenant_id, DocumentAsset.tenant_logo_source.is_not(None)))


def _discard(db: Session, key: str) -> None:
    try:
        get_object_store().delete(db, MAIN, key)
    except InvalidObjectKey:
        pass


def sync_tenant_logo_asset(db: Session, tenant: Tenant, *, user_id: int | None = None) -> DocumentAsset | None:
    """Bibliothekseintrag an das aktuelle Organisationslogo angleichen (ohne Commit). Wirft
    ``AssetValidationError`` (ungültiges Bild, Kontingent) bzw. ``ParserUnavailable``."""
    current = tenant_logo_asset(db, tenant.id)
    key = tenant.profile_image_path
    if not key:
        if current is not None:
            if asset_service.asset_references(db, current):
                # Verwendet: als gewöhnliches Bild behalten (Vorlagen und Revisionen bleiben gültig)
                current.tenant_logo_source = None
            else:
                asset_service.delete_asset(db, current)
            db.flush()
        return None
    if current is not None and current.tenant_logo_source == key:
        return current
    store = get_object_store()
    try:
        from app.services.tenant_service import TENANT_PROFILE_IMAGE_MAX_BYTES

        content = store.get_bytes(MAIN, key, max_bytes=TENANT_PROFILE_IMAGE_MAX_BYTES)
    except (ObjectNotFound, InvalidObjectKey):
        return current
    checksum = hashlib.sha256(content).hexdigest()
    if current is not None and current.checksum_sha256 == checksum:
        current.tenant_logo_source = key
        db.flush()
        return current
    mime_type, suffix, width, height = asset_service._validated_image(content)
    try:
        previous = (current.file_size_bytes or 0) if current is not None else 0
        upload_pipeline.enforce_tenant_storage_quota(db, tenant_id=tenant.id, incoming_bytes=max(0, len(content) - previous))
    except upload_pipeline.UploadRejected as exc:
        raise asset_service.AssetValidationError("apiError.quotaExceeded") from exc
    new_key = validate_key(f"{asset_service.ASSET_DIR}/tenant-{tenant.id}/{uuid.uuid4().hex}{suffix}")
    store.put_bytes(db, MAIN, new_key, content, content_type=mime_type)
    if current is None:
        current = DocumentAsset(
            tenant_id=tenant.id,
            kind="image",
            category="logo",
            name=(tenant.name or "Logo")[: asset_service.MAX_NAME_LENGTH],
            original_name="logo.png",
            created_by=user_id,
        )
        db.add(current)
    else:
        _discard(db, current.storage_path)
    current.storage_path = new_key
    current.mime_type = mime_type
    current.file_size_bytes = len(content)
    current.checksum_sha256 = checksum
    current.width_px = width
    current.height_px = height
    current.tenant_logo_source = key
    try:
        db.flush()
    except Exception:
        store.discard_unregistered(MAIN, new_key)
        raise
    return current


def ensure_tenant_logo_asset(db: Session, tenant_id: int, *, user_id: int | None = None) -> bool:
    """Bestand und verpasste Änderungen nachziehen (Bibliothek öffnen). True = etwas geändert.
    Erwartete Fehler (Parser nicht erreichbar, Kontingent, Bild abgelehnt) lassen die Bibliothek
    unverändert; der nächste Aufruf versucht es erneut. Läuft in einem Savepoint, damit die Anfrage
    danach weiterarbeiten kann; unerwartete Fehler gehen an den Aufrufer."""
    from app.parser import client as parser_client

    tenant = db.get(Tenant, tenant_id)
    if tenant is None:
        return False
    current = tenant_logo_asset(db, tenant_id)
    if (current.tenant_logo_source if current is not None else None) == (tenant.profile_image_path or None):
        return False
    if current is None and not tenant.profile_image_path:
        return False
    savepoint = db.begin_nested()
    try:
        sync_tenant_logo_asset(db, tenant, user_id=user_id)
        savepoint.commit()
        return True
    except (asset_service.AssetValidationError, parser_client.ParserUnavailable, IntegrityError):
        # Erwartet (Kontingent voll, Bild abgelehnt, Parser kurz weg, gleichzeitiger zweiter Aufruf
        # am eindeutigen Index uq_document_asset_tenant_logo): Bibliothek bleibt wie sie ist
        savepoint.rollback()
        return False
    except Exception:
        savepoint.rollback()
        raise
