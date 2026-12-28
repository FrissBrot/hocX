"""Mitteilungen des Betreibers an die Verwaltung der Vereine (Kategorie ``platform_notices``).

- geänderte Liste der Unterauftragsbearbeiter (LEG-004, DSG Art. 9 Abs. 3 / DSGVO Art. 28
Abs. 2: der Verein erfährt von einem neuen oder gewechselten Unterauftragsbearbeiter), auf
ausdrücklichen Auftrag des Betreibers;
- neue Version des Auftragsbearbeitungsvertrags (1.10), automatisch beim Veröffentlichen;
- Meldung einer Verletzung der Datensicherheit aus dem Verzeichnis (1.10), ausdrücklich je Verein;
- Mitteilung des Betreibers (Sammelaktion, 1.10) und Zahlungserinnerung/Mahnung (Cashflow, 1.10).

Empfänger sind die Konten mit ``settings.manage`` (Vereins-Admins). Pflichtmitteilung, nicht
abschaltbar. Unterauftragsbearbeiter: Versand nur auf ausdrücklichen Auftrag des Betreibers
(«Vereine informieren» im Adminportal, User-Entscheid 2026-11-28), nie automatisch nach einer
Änderung der Liste.
"""
from __future__ import annotations

from datetime import UTC, date, datetime, timedelta
from zoneinfo import ZoneInfo

from sqlalchemy import func, or_, select
from sqlalchemy.orm import Session

from app.core.config import settings
from app.core.permissions import P, effective_permissions
from app.models import Participant, TenantRole, TenantRolePermission, UserRole
from app.notifications import publish

KIND_SUBPROCESSORS = "platform.subprocessors_changed"
KIND_DPA = "platform.dpa_published"
KIND_BREACH = "platform.privacy_breach"
BREACH_MESSAGE_MAX = 10_000
KIND_ANNOUNCEMENT = "platform.announcement"
KIND_CHARGE_REMINDER = "platform.charge_reminder"
ANNOUNCEMENT_SUBJECT_MAX = 150
ANNOUNCEMENT_MESSAGE_MAX = 4000
_ZONE = ZoneInfo("Europe/Zurich")


def settings_managers_by_tenant(db: Session) -> dict[int, list[int]]:
    """Je Mandant die aktiven, anmeldefähigen Konten mit ``settings.manage`` (effektive Rechte über alle Rollen).
    Läuft ohne Mandantenbindung (Plattform-Admin), deshalb eine Abfrage über alle Mandanten."""
    rows = db.execute(
        select(UserRole.tenant_id, UserRole.user_id, TenantRole.system_key, TenantRolePermission.permission_key)
        .join(TenantRole, (TenantRole.id == UserRole.role_id) & (TenantRole.tenant_id == UserRole.tenant_id))
        .join(Participant, (Participant.id == UserRole.user_id) & (Participant.tenant_id == UserRole.tenant_id))
        .outerjoin(TenantRolePermission, TenantRolePermission.role_id == TenantRole.id)
        # Nur Konten, die sich anmelden können: ohne Login bzw. ausgetreten (Austrittsdatum vor heute,
        # wie Participant.has_left) zählten sie sonst als Empfänger und in der Vorschau mit.
        .where(
            Participant.is_active.is_(True),
            Participant.login_enabled.is_(True),
            or_(UserRole.expires_at.is_(None), UserRole.expires_at > func.now()),  # befristete Zuweisung (1.18)
            or_(Participant.left_at.is_(None), Participant.left_at >= datetime.now(_ZONE).date()),
        )
    ).all()
    keys: dict[tuple[int, int], list[str]] = {}
    systems: dict[tuple[int, int], list[str | None]] = {}
    for tenant_id, user_id, system_key, permission_key in rows:
        account = (tenant_id, user_id)
        keys.setdefault(account, [])
        systems.setdefault(account, []).append(system_key)
        if permission_key is not None:
            keys[account].append(permission_key)
    result: dict[int, list[int]] = {}
    for (tenant_id, user_id), permission_keys in sorted(keys.items()):
        if P.SETTINGS_MANAGE in effective_permissions(permission_keys, systems[(tenant_id, user_id)]):
            result.setdefault(tenant_id, []).append(user_id)
    return result


MESSAGE_MAX = 500


def recipient_preview(db: Session) -> dict[str, int]:
    """Empfängerkreis vor dem Versand: Zahl der Vereine mit mindestens einem Admin und der Konten."""
    managers = settings_managers_by_tenant(db)
    return {"tenants": len(managers), "recipients": sum(len(ids) for ids in managers.values())}


def notify_subprocessors_changed(
    db: Session, *, effective_date: date | None = None, message: str | None = None, now: datetime | None = None,
    notice_id: str | None = None,
) -> dict[str, int]:
    """Je Vereins-Admin eine Benachrichtigung (ohne Commit), ausgelöst ausdrücklich durch den
    Betreiber. ``effective_date``: Datum des Wechsels (Ankündigung vorab), ``message``: kurzer
    Text des Betreibers, ``notice_id``: öffentliche ID der festgehaltenen Mitteilung
    (``subprocessor_notice``, 1.11) mit den Änderungen für Popup und Mail. Der Zeitpunkt im
    Schlüssel trennt zwei bewusste Informationen."""
    moment = (now or datetime.now(UTC)).astimezone(_ZONE)
    payload = {
        "effective_date": effective_date.isoformat() if effective_date else None,
        "message": (message or "").strip()[:MESSAGE_MAX] or None,
    }
    if notice_id:
        payload["notice_id"] = notice_id
    managers = settings_managers_by_tenant(db)
    created = 0
    for tenant_id, recipient_ids in managers.items():
        created += publish(
            db, kind=KIND_SUBPROCESSORS, tenant_id=tenant_id, recipient_ids=recipient_ids, payload=payload,
            dedupe=moment.isoformat(timespec="seconds"),
        )
    return {"tenants": len(managers), "recipients": created}


def subprocessors_url() -> str | None:
    """Öffentliche Seite auf der Website-Domain; ohne konfigurierte Domain kein Link in der Mail."""
    domain = (settings.traefik_website_domain or "").strip()
    return f"https://{domain}/subprocessors" if domain else None


def notice_changes(db: Session, payload: dict | None) -> list[dict]:
    """Änderungen der Mitteilung, auf die eine Benachrichtigung verweist (1.11); ältere
    Benachrichtigungen ohne Verweis oder mit unbekannter ID: keine Liste."""
    import uuid as _uuid

    from app.services import subprocessor_service

    try:
        notice_id = _uuid.UUID(str((payload or {}).get("notice_id")))
    except ValueError:
        return []
    record = subprocessor_service.get_notice(db, notice_id)
    return subprocessor_service.public_changes(record.changes) if record is not None else []


def items_for(db: Session, notifications: list, recipient_id: int, **_) -> dict[int, dict]:
    del recipient_id
    url = subprocessors_url()
    return {
        notification.id: {
            "kind": notification.kind, "url": url,
            "effective_date": (notification.payload or {}).get("effective_date"),
            "message": (notification.payload or {}).get("message"),
            "changes": notice_changes(db, notification.payload),
        }
        for notification in notifications
    }


# ── Auftragsbearbeitungsvertrag (1.10) ──────────────────────────────────────────────────


def notify_dpa_published(db: Session, version) -> dict[str, int]:
    """Je Vereins-Admin eine Benachrichtigung zur neu veröffentlichten AVV-Version (ohne Commit).
    Einmal je Version und Konto (Dedupe über die öffentliche ID der Version)."""
    managers = settings_managers_by_tenant(db)
    created = 0
    for tenant_id, recipient_ids in managers.items():
        created += publish(
            db, kind=KIND_DPA, tenant_id=tenant_id, recipient_ids=recipient_ids,
            payload={"version_id": str(version.public_id)}, dedupe=str(version.public_id),
        )
    return {"tenants": len(managers), "recipients": created}


def dpa_items_for(db: Session, notifications: list, recipient_id: int, **_) -> dict[int, dict]:
    """Aktuelle Angaben zur Version. Überholt (kein Versand), wenn die Version nicht mehr existiert
    oder der Verein sie inzwischen angenommen hat."""
    import uuid as _uuid

    from app.models.legal_entities import DpaVersion, TenantDpaAcceptance

    del recipient_id
    items: dict[int, dict] = {}
    for notification in notifications:
        try:
            public_id = _uuid.UUID(str((notification.payload or {}).get("version_id")))
        except ValueError:
            continue
        version = db.scalar(select(DpaVersion).where(DpaVersion.public_id == public_id, DpaVersion.published_at.is_not(None)))
        if version is None:
            continue
        accepted = db.execute(
            select(DpaVersion.id, DpaVersion.version)
            .join(TenantDpaAcceptance, TenantDpaAcceptance.dpa_version_id == DpaVersion.id)
            .where(TenantDpaAcceptance.tenant_id == notification.tenant_id)
            .order_by(TenantDpaAcceptance.id.desc())
        ).all()
        if any(row.id == version.id for row in accepted):
            continue
        items[notification.id] = {
            "kind": notification.kind, "version": version.version, "valid_from": version.valid_from.isoformat(),
            "previous": accepted[0].version if accepted else None, "change_summary": version.change_summary,
        }
    return items


# ── Verletzung der Datensicherheit (1.10) ───────────────────────────────────────────────


def notify_privacy_breach(
    db: Session, *, tenant_id: int, reference: str, message: str, sent_at: datetime, managers: dict[int, list[int]] | None = None,
) -> int:
    """Meldung an die Vereins-Admins EINES Vereins (ohne Commit). Der Zeitpunkt im Schlüssel trennt
    Erst- und Nachmeldungen; liefert die Zahl der Empfänger. ``managers``: bereits ermittelte
    Vereins-Admins (settings_managers_by_tenant), damit mehrere Vereine nur eine Abfrage brauchen."""
    recipients = (managers if managers is not None else settings_managers_by_tenant(db)).get(tenant_id, [])
    return publish(
        db, kind=KIND_BREACH, tenant_id=tenant_id, recipient_ids=recipients,
        payload={"reference": reference, "message": message.strip()[:BREACH_MESSAGE_MAX]},
        dedupe=f"{reference}:{sent_at.isoformat()}",
    )


def breach_items_for(db: Session, notifications: list, recipient_id: int, **_) -> dict[int, dict]:
    del db, recipient_id
    return {
        notification.id: {
            "kind": notification.kind, "reference": (notification.payload or {}).get("reference"),
            "message": (notification.payload or {}).get("message"),
        }
        for notification in notifications
    }


# ── Mitteilung an die Vereins-Admins (Sammelaktion, 1.10) ────────────────────────────────────


def managers_for(db: Session, tenant_ids: list[int]) -> dict[int, list[int]]:
    """Konten mit ``settings.manage`` je gewähltem Mandant (fehlende Mandanten: leere Liste)."""
    managers = settings_managers_by_tenant(db)
    return {tenant_id: managers.get(tenant_id, []) for tenant_id in tenant_ids}


def publish_announcement(db: Session, *, tenant_id: int, recipient_ids: list[int], subject: str, message: str, announcement_id: str) -> int:
    """Eine Mitteilung je Admin eines Mandanten (ohne Commit). ``announcement_id`` (je Sendeaktion neu)
    verhindert Doppelte innerhalb derselben Aktion; ein erneutes Senden mit neuer Passkey-Bestätigung
    ist eine neue Mitteilung (begrenzt durch die Drosselung von 5 je Admin und Tag)."""
    payload = {"subject": subject.strip()[:ANNOUNCEMENT_SUBJECT_MAX], "message": message.strip()[:ANNOUNCEMENT_MESSAGE_MAX]}
    return publish(db, kind=KIND_ANNOUNCEMENT, tenant_id=tenant_id, recipient_ids=recipient_ids, payload=payload, dedupe=announcement_id)


def announcement_items_for(db: Session, notifications: list, recipient_id: int, **_) -> dict[int, dict]:
    del db, recipient_id
    return {
        notification.id: {
            "kind": notification.kind,
            "subject": (notification.payload or {}).get("subject") or "",
            "message": (notification.payload or {}).get("message") or "",
        }
        for notification in notifications
    }


# ── Zahlungserinnerung/Mahnung (Cashflow, 1.10) ────────────────────────────────────────────


def publish_charge_reminder(db: Session, *, tenant_id: int, recipient_ids: list[int], charge_id: str, level: int) -> int:
    """Erinnerung zu einer Forderung (ohne Commit); je Stufe höchstens einmal je Empfänger."""
    return publish(
        db, kind=KIND_CHARGE_REMINDER, tenant_id=tenant_id, recipient_ids=recipient_ids,
        payload={"charge_id": charge_id, "level": level}, dedupe=f"{charge_id}:{level}",
    )


def charge_reminder_items_for(db: Session, notifications: list, recipient_id: int, *, base_url: str | None = None, **_) -> dict[int, dict]:
    """Aktuelle Daten der Forderung; ist sie inzwischen bezahlt/erlassen, gilt die Mail als überholt."""
    import uuid

    from app.models import TenantCharge
    from app.services.cashflow_service import due_on

    del recipient_id
    items: dict[int, dict] = {}
    for notification in notifications:
        try:
            charge_id = uuid.UUID(str((notification.payload or {}).get("charge_id")))
        except ValueError:
            continue
        charge = db.get(TenantCharge, charge_id)
        if charge is None or charge.status != "open" or charge.tenant_id != notification.tenant_id:
            continue
        items[notification.id] = {
            "kind": notification.kind,
            "level": int((notification.payload or {}).get("level") or 1),
            "amount_rp": charge.amount_rp,
            "period_start": charge.period_start.isoformat(),
            # period_end ist der erste Tag der nächsten Periode (wie im Adminportal, periodLastDay)
            "period_end": (charge.period_end - timedelta(days=1)).isoformat(),
            "due_on": due_on(charge.period_start).isoformat(),
            "url": f"{base_url}/tenant-settings/abo" if base_url else None,
        }
    return items
