from fastapi import APIRouter, Depends, HTTPException
from sqlalchemy.orm import Session

from app.core.db import get_db
from app.core.permissions import P
from app.core.security import CurrentUser, get_current_user, require_permission
from app.models import Tenant
from app.repositories.file_repository import StoredFileRepository
from app.schemas.storage import StorageHistoryRead, StorageUsageRead
from app.services import document_read_service
from app.services import storage_usage_history_service as history_service
from app.services.storage_service import StorageService

router = APIRouter()
service = StorageService()


@router.get("/storage/usage", response_model=StorageUsageRead)
def get_storage_usage(db: Session = Depends(get_db), user: CurrentUser = Depends(get_current_user)):
    """Speicherverbrauch des aktuellen Mandanten mit Aufteilung nach Kategorie - nur fuer den
    Mandanten-Admin sichtbar, analog zu den anderen "Administration"-Seiten (Benutzer,
    Mandant-Einstellungen)."""
    require_permission(user, P.SETTINGS_MANAGE)
    if user.current_tenant_id is None:
        raise HTTPException(status_code=400, detail="No active tenant")
    return service.breakdown_for_tenant(db, user.current_tenant_id)


@router.get("/storage/history", response_model=StorageHistoryRead)
def get_storage_history(db: Session = Depends(get_db), user: CurrentUser = Depends(get_current_user)):
    """Verlauf 12 Monate (letzter Messwert je Monat) und Prognose «Kontingent reicht noch etwa N
    Monate» für Abo & Nutzung › Speicher (1.11). Nur der eigene Mandant; gleiche Berechtigung wie
    die Aufteilung oben."""
    require_permission(user, P.SETTINGS_MANAGE)
    if user.current_tenant_id is None:
        raise HTTPException(status_code=400, detail="No active tenant")
    # Nur die billige Gesamtsumme (eine Abfrage) statt der ganzen Aufteilung - die lädt der Reiter
    # schon über /storage/usage (Security-Review 1.11).
    tenant = db.get(Tenant, user.current_tenant_id)
    used = StoredFileRepository().total_bytes_for_tenant(db, user.current_tenant_id)
    return history_service.tenant_history(
        db, user.current_tenant_id, quota_bytes=tenant.storage_quota_bytes if tenant is not None else None, used_bytes=used, user=user
    )


@router.get("/storage/text-recognition")
def get_text_recognition_summary(db: Session = Depends(get_db), user: CurrentUser = Depends(get_current_user)):
    """Sammelstatus der Texterkennung (1.19, Design Nr. 85) für Abo & Nutzung › Speicher: wie viele Dateien
    durchsuchbar, ohne Text, nicht lesbar oder noch offen sind. Nur Zahlen, nur der eigene Mandant, gleiche
    Berechtigung wie die Aufteilung."""
    require_permission(user, P.SETTINGS_MANAGE)
    if user.current_tenant_id is None:
        raise HTTPException(status_code=400, detail="No active tenant")
    return document_read_service.text_recognition_summary(db, user.current_tenant_id)
