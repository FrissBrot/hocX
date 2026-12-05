"""Organisation löschen mit Frist (1.13, Bedrohungsmodell-Review TM-05).

Ein Plattform-Admin löscht eine Organisation nicht mehr sofort: ``schedule`` merkt sie zur Löschung
vor (``tenant.deletion_scheduled_at``/``deletion_due_at``, Frist ``tenant_deletion_grace_days``,
Standard 7 Tage). Ab dann ist die Organisation gesperrt, die Daten bleiben unverändert:

- keine neue Sitzung (``AuthService._finish_login``) und keine bestehende Sitzung löst mehr auf
  (``security.validate_session_token``, gilt auch für die Mitschreib-WebSocket-Verbindung),
- öffentliche Links antworten wie ein unbekannter Link: Freigabelinks
  (``share_link_service.resolve_active``), Kalender-Abos (``calendar_feed_service``), CalDAV
  (``caldav.connections``), Claude-Verbindungen (``claude_access``) und die Abgabebox
  (``abgabebox_tenant_locked()``, Migration 0810).

``cancel`` hebt die Vormerkung auf (jeder Owner, mit Passkey-Bestätigung), danach ist alles wieder
wie vorher. Nach Ablauf löscht der Job ``tenant_deletion_purge`` (``purge_due``) endgültig über die
bestehende Löschlogik (``AdminTenantService.delete_tenant``). Sofort löschen geht nur noch über
die Server-Konsole mit ausdrücklichem Flag (``python -m app.admin_cli delete-tenant --immediately``).

Jeder Schritt schreibt einen Audit-Eintrag und löst den Admin-Alarm (1.12.1) aus:
``tenant_deletion_scheduled``, ``tenant_deletion_cancelled``, ``tenant_deleted``.
"""
from __future__ import annotations

import logging
from datetime import UTC, datetime, timedelta

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.core.config import settings
from app.core.error_log import record_system_error
from app.models import Tenant

_logger = logging.getLogger(__name__)

JOB_NAME = "tenant_deletion_purge"
# Höchstens so viele Organisationen je Lauf (eine Löschung kann Minuten dauern)
PURGE_BATCH = 5


class DeletionStateError(ValueError):
    """Kuratierter Zustand (bereits vorgemerkt / nicht vorgemerkt) - die Route macht 409 daraus."""

    def __init__(self, code: str, message: str) -> None:
        super().__init__(message)
        self.code = code


def _now() -> datetime:
    return datetime.now(UTC)


def grace() -> timedelta:
    return timedelta(days=max(1, int(settings.tenant_deletion_grace_days)))


def is_pending(tenant: Tenant | None) -> bool:
    return tenant is not None and tenant.deletion_due_at is not None


def tenant_locked(db: Session, tenant_id: int | None) -> bool:
    """Ist die Organisation zur Löschung vorgemerkt (und damit gesperrt)? ``db.get`` nutzt die
    Identity-Map: wo der Mandant schon geladen ist, kostet das keine Abfrage."""
    if tenant_id is None:
        return False
    return is_pending(db.get(Tenant, tenant_id))


def schedule(db: Session, tenant_id: int, *, admin_id: int | None, now: datetime | None = None) -> Tenant | None:
    """Vormerken (mit Commit). None, wenn es die Organisation nicht gibt; DeletionStateError, wenn
    sie schon vorgemerkt ist (die Frist läuft nicht neu an)."""
    now = now or _now()
    tenant = db.scalar(select(Tenant).where(Tenant.id == tenant_id).with_for_update())
    if tenant is None:
        return None
    if tenant.deletion_due_at is not None:
        # Kein Rollback hier: die Sperre der Zeile endet mit der Session der Anfrage
        raise DeletionStateError("tenant_deletion_already_scheduled", "Die Organisation ist bereits zur Löschung vorgemerkt")
    tenant.deletion_scheduled_at = now
    tenant.deletion_due_at = now + grace()
    tenant.deletion_requested_by_admin_id = admin_id
    db.commit()
    db.refresh(tenant)
    return tenant


def cancel(db: Session, tenant_id: int) -> Tenant | None:
    """Vormerkung aufheben (mit Commit). None, wenn es die Organisation nicht (mehr) gibt;
    DeletionStateError, wenn sie nicht vorgemerkt ist."""
    tenant = db.scalar(select(Tenant).where(Tenant.id == tenant_id).with_for_update())
    if tenant is None:
        return None
    if tenant.deletion_due_at is None:
        # Kein Rollback hier: die Sperre der Zeile endet mit der Session der Anfrage
        raise DeletionStateError("tenant_deletion_not_scheduled", "Die Organisation ist nicht zur Löschung vorgemerkt")
    tenant.deletion_scheduled_at = None
    tenant.deletion_due_at = None
    tenant.deletion_requested_by_admin_id = None
    db.commit()
    db.refresh(tenant)
    return tenant


def delete_now(db: Session, tenant_id: int) -> dict | None:
    """Endgültig löschen (Job nach Ablauf, Server-Konsole). Liefert den Löschbericht oder None."""
    from app.services.admin_tenant_service import AdminTenantService

    return AdminTenantService().delete_tenant(db, tenant_id)


def _due_ids(db: Session, now: datetime) -> list[int]:
    return list(db.scalars(
        select(Tenant.id).where(Tenant.deletion_due_at.is_not(None), Tenant.deletion_due_at <= now)
        .order_by(Tenant.deletion_due_at, Tenant.id).limit(PURGE_BATCH)
    ))


def _claim(db: Session, tenant_id: int, now: datetime) -> bool:
    """Zeile sperren und prüfen, dass die Vormerkung noch fällig ist (ein gleichzeitiger Abbruch
    gewinnt: er hat die Spalte schon geleert bzw. wartet auf diese Sperre und findet danach nichts)."""
    row = db.execute(
        select(Tenant.id).where(Tenant.id == tenant_id, Tenant.deletion_due_at.is_not(None), Tenant.deletion_due_at <= now)
        .with_for_update(skip_locked=True)
    ).first()
    return row is not None


def purge_due(db: Session, *, now: datetime | None = None) -> dict:
    """Job ``tenant_deletion_purge``: fällige Vormerkungen endgültig löschen. Jede Organisation für
    sich - scheitert eine, bleibt sie vorgemerkt (Fehlerprotokoll) und der nächste Lauf versucht es
    erneut."""
    from app.auth_security import admin_action_alert
    from app.services.audit_service import AuditService

    now = now or _now()
    deleted = failed = 0
    for tenant_id in _due_ids(db, now):
        ref = admin_action_alert.tenant_ref(db, tenant_id)
        try:
            if not _claim(db, tenant_id, now):
                db.rollback()
                continue
            report = delete_now(db, tenant_id)
        except Exception as exc:  # noqa: BLE001 - nächste Organisation trotzdem; Fehler sichtbar
            db.rollback()
            failed += 1
            _logger.exception("Organisation %s konnte nicht endgültig gelöscht werden", tenant_id)
            record_system_error(db, exc=exc)
            continue
        if report is None:
            db.rollback()
            continue
        deleted += 1
        # tenant_id nicht setzen: der Mandant ist gelöscht (FK audit_log.tenant_id), betroffen steht in entity_id
        AuditService().log(db, action="admin.tenant_deleted", actor_email="job:tenant_deletion_purge", entity_type="tenant",
                           entity_id=tenant_id, details={"report": report, "via": "deletion_due"})
        admin_action_alert.alert(db, "tenant_deleted", actor=None, tenant=ref, system_actor="jobActor")
    return {"deleted": deleted, "failed": failed}

