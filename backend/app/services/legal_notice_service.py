"""Hinweise des Betreibers beim Öffnen von hocX (1.10, Versionsplan «Rechtliches»).

Für Konten mit ``settings.manage`` (Vereins-Admins) des aktuellen Mandanten:

- **Auftragsbearbeitungsvertrag:** Gibt es eine aktuelle Version, die der Verein noch nicht
  angenommen hat, erscheint beim Öffnen ein Popup («Ansehen und annehmen» / «Später»). «Später»
  merkt sich nur der Browser für die laufende Sitzung; das Popup kommt beim nächsten Öffnen wieder,
  bis jemand mit ``settings.manage`` angenommen hat. Bis dahin gilt die zuletzt angenommene
  Fassung weiter (Vertragsversion ≠ Softwareversion, Entscheid 2026-11-28). Nichts wird gesperrt.
- **Unterauftragsbearbeiter:** Hat der Betreiber die Vereine über eine geänderte Liste informiert
  (Benachrichtigung ``platform.subprocessors_changed`` an dieses Konto), erscheint die jüngste
  solche Mitteilung einmal als Popup zur Kenntnis. Schliessen = zur Kenntnis genommen
  (``legal_notice_ack``). Benachrichtigungen werden nach 90 Tagen gelöscht, das begrenzt das Popup
  auf Mitteilungen der letzten 90 Tage. Ab 1.11 mit den Änderungen seit der vorherigen Mitteilung
  (``subprocessor_notice.changes`` über ``payload.notice_id``, siehe subprocessor_service).
"""
from __future__ import annotations

import uuid
from dataclasses import dataclass
from datetime import datetime

from sqlalchemy import select
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.orm import Session

from app.models import Notification
from app.models.legal_entities import DpaVersion, LegalNoticeAck, TenantDpaAcceptance
from app.notifications import platform as platform_notices
from app.services import dpa_service

KIND_SUBPROCESSORS = "subprocessors"


@dataclass(frozen=True)
class DpaNotice:
    version_id: uuid.UUID
    version: str
    title: str
    valid_from: object
    # Zuletzt angenommene Version des Vereins (gilt bis zur Annahme weiter), None = noch keine
    previous_version: str | None
    change_summary: str | None = None


@dataclass(frozen=True)
class SubprocessorNotice:
    notice_id: uuid.UUID
    notified_at: datetime
    effective_date: str | None
    message: str | None
    url: str | None
    # Neu/geändert/entfällt seit der vorherigen Mitteilung (leer: Ankündigung ohne Änderung oder
    # Mitteilung von vor 1.11)
    changes: tuple[dict, ...] = ()


def dpa_notice(db: Session, tenant_id: int) -> DpaNotice | None:
    current = dpa_service.current_version(db)
    if current is None or dpa_service.has_accepted(db, tenant_id, current.id):
        return None
    previous = db.scalar(
        select(DpaVersion.version)
        .join(TenantDpaAcceptance, TenantDpaAcceptance.dpa_version_id == DpaVersion.id)
        .where(TenantDpaAcceptance.tenant_id == tenant_id)
        .order_by(TenantDpaAcceptance.id.desc())
        .limit(1)
    )
    return DpaNotice(
        version_id=current.public_id, version=current.version, title=current.title, valid_from=current.valid_from,
        previous_version=previous, change_summary=current.change_summary,
    )


def _latest_subprocessor_notification(db: Session, tenant_id: int, user_id: int) -> Notification | None:
    return db.scalar(
        select(Notification)
        .where(
            Notification.tenant_id == tenant_id, Notification.recipient_id == user_id,
            Notification.kind == platform_notices.KIND_SUBPROCESSORS,
        )
        .order_by(Notification.id.desc())
        .limit(1)
    )


def _acknowledged(db: Session, tenant_id: int, user_id: int, notice_ref: int) -> bool:
    return db.scalar(
        select(LegalNoticeAck.id).where(
            LegalNoticeAck.tenant_id == tenant_id, LegalNoticeAck.user_id == user_id,
            LegalNoticeAck.kind == KIND_SUBPROCESSORS, LegalNoticeAck.notice_ref == notice_ref,
        )
    ) is not None


def subprocessor_notice(db: Session, tenant_id: int, user_id: int) -> SubprocessorNotice | None:
    """Nur die jüngste Mitteilung: ältere sind durch sie überholt und erscheinen nicht mehr."""
    row = _latest_subprocessor_notification(db, tenant_id, user_id)
    if row is None or _acknowledged(db, tenant_id, user_id, row.id):
        return None
    payload = row.payload or {}
    return SubprocessorNotice(
        notice_id=row.public_id, notified_at=row.created_at, effective_date=payload.get("effective_date"),
        message=payload.get("message"), url=platform_notices.subprocessors_url(),
        changes=tuple(platform_notices.notice_changes(db, payload)),
    )


def acknowledge_subprocessors(db: Session, *, tenant_id: int, user_id: int, notice_id: uuid.UUID) -> bool:
    """Kenntnisnahme der Mitteilung ``notice_id`` (öffentliche ID der Benachrichtigung). Nur eine
    eigene Benachrichtigung dieses Kontos im aktuellen Mandanten; sonst False (Route: 404).
    Wiederholt ist harmlos (idempotent)."""
    row = db.scalar(
        select(Notification).where(
            Notification.public_id == notice_id, Notification.tenant_id == tenant_id, Notification.recipient_id == user_id,
            Notification.kind == platform_notices.KIND_SUBPROCESSORS,
        )
    )
    if row is None:
        return False
    db.execute(
        insert(LegalNoticeAck)
        .values(tenant_id=tenant_id, user_id=user_id, kind=KIND_SUBPROCESSORS, notice_ref=row.id)
        .on_conflict_do_nothing(constraint="uq_legal_notice_ack")
    )
    db.flush()
    return True
