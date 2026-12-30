"""Admin-Alarm bei sensiblen Plattform-Aktionen (1.12.1, Bedrohungsmodell-Review 2026-12-04 TM-05).

Jede zerstörerische oder abflussrelevante Aktion eines Plattform-Admins (Liste ``ACTIONS``) meldet
sich sofort bei allen **anderen** aktiven Plattform-Admins mit Rolle owner per Mail und zusätzlich
mit Priorität «kritisch» auf dem ntfy-Kanal der Überwachung. Damit fällt eine übernommene Session,
ein Insider oder ein Fehlklick auf, bevor das Audit-Log jemand liest. Nicht abschaltbar.

Inhalt: Aktion, Akteur (Anzeigename des Admins - nie die E-Mail - bzw. «Server-Konsole» für ``admin_cli``), Zeit,
betroffene Organisation (Name + public_id), bei Admin-Konten deren Anzeigename, Link auf die
passende Seite im Adminportal (``PlatformNotificationSettings.admin_url`` wie bei
``incident_notice``). Keine Personendaten Dritter: keine E-Mail-Adressen betroffener Konten,
keine Secrets, keine Inhalte.

Kanäle unabhängig voneinander: Mail an jede andere Owner-Adresse (Plattform-Mail, Adminportal ›
Benachrichtigungen › E-Mail) und ntfy (nicht persönlich - erreicht alle, die den Kanal
abonniert haben, darum auch ohne andere Owner). Fällt ein Kanal aus oder ist er nicht
eingerichtet, geht der andere trotzdem. Ändert die Aktion selbst einen Kanal (Mail/ntfy-
Einstellungen), wird die Konfiguration **vor** der Änderung mitgenommen (``snapshot``): wer den
Alarmkanal abstellt, löst den Alarm noch über den alten Kanal aus.

Ablauf: ``alert`` bereitet Empfänger, Texte und Konfiguration in der Session der Anfrage vor (nach
dem Commit der Aktion) und versendet in einem eigenen Thread - sofort, auch wenn die Antwort ein
langer Download ist (Export). Der Admin-CLI versendet synchron. Kein Fehler hier lässt die Aktion
scheitern: Vorbereitungs- und Versandfehler landen in ``system_error_log`` (``record_system_error``).
"""
from __future__ import annotations

import logging
import threading
import uuid
from dataclasses import dataclass, field, replace
from datetime import UTC, datetime
from typing import TYPE_CHECKING

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.core.error_log import record_system_error
from app.models import PlatformAdmin, PlatformNotificationSettings, Tenant

if TYPE_CHECKING:
    from app.core.admin_security import CurrentAdmin

_logger = logging.getLogger(__name__)

# Plattform-Owner haben keine gespeicherte Sprache; Betreibersprache wie die ntfy-Meldungen
LANGUAGE = "de"
# ntfy-Priorität «kritisch» wie die Systemalarme (system_alert_service._PRIORITY["critical"])
NTFY_PRIORITY = 4
NTFY_TAGS = ("rotating_light", "shield")
CLI = "cli"


@dataclass(frozen=True)
class ActionSpec:
    """``path``: Seite im Adminportal; ``{tenant}`` wird durch die public_id der Organisation ersetzt,
    ``fallback`` gilt ohne Organisation (z. B. Konto ohne Organisation)."""
    path: str
    fallback: str | None = None


# Feste Liste der Aktionscodes. Jede Aufrufstelle nennt genau einen Code; Tests prüfen je Code, dass
# die zugehörige Route/der CLI-Befehl genau einen Alarm auslöst (tests/test_admin_action_alert.py).
ACTIONS: dict[str, ActionSpec] = {
    "tenant_deleted": ActionSpec("/admin/security/audit"),
    # 1.13 (TM-05): Löschen nur noch mit Frist - Vormerken und Abbrechen melden sich ebenfalls
    "tenant_deletion_scheduled": ActionSpec("/admin/tenants/{tenant}"),
    "tenant_deletion_cancelled": ActionSpec("/admin/tenants/{tenant}"),
    "tenant_data_cleanup": ActionSpec("/admin/tenants/{tenant}/activity"),
    "tenant_exported": ActionSpec("/admin/tenants/{tenant}/activity"),
    "tenant_cloned": ActionSpec("/admin/tenants/{tenant}/activity"),
    "restore_full": ActionSpec("/admin/backups"),
    "restore_tenant": ActionSpec("/admin/backups"),
    "admin_created": ActionSpec("/admin/admins"),
    "admin_role_changed": ActionSpec("/admin/admins"),
    "admin_status_changed": ActionSpec("/admin/admins"),
    "admin_password_reset": ActionSpec("/admin/admins"),
    "admin_mfa_reset": ActionSpec("/admin/admins"),
    "admin_passkey_setup_allowed": ActionSpec("/admin/admins"),
    "user_password_reset": ActionSpec("/admin/tenants/{tenant}/users", fallback="/admin/users"),
    "user_mfa_reset": ActionSpec("/admin/tenants/{tenant}/users", fallback="/admin/users"),
    # Login-Adresse, Login an/aus oder Rolle eines Kontos durch den Plattform-Admin (Kontoübernahme
    # über «Passwort vergessen», Rechteausweitung)
    "user_access_changed": ActionSpec("/admin/tenants/{tenant}/users", fallback="/admin/users"),
    # Eigene Passkeys des Akteurs (gestohlene Session richtet sich einen eigenen Passkey ein)
    "admin_passkey_added": ActionSpec("/admin/admins"),
    "admin_passkey_removed": ActionSpec("/admin/admins"),
    "admin_sessions_ended": ActionSpec("/admin/security/incidents"),
    "security_events_exported": ActionSpec("/admin/security/audit"),
    "tenant_import_authorized": ActionSpec("/admin/tenants"),
    "recovery_kit_script": ActionSpec("/admin/backups"),
    # 1.14 (H-08): Backup-Ziele hinzugefügt/geändert/entfernt - nur über die Server-Konfiguration
    # möglich, erkannt vom backup-worker beim Start (Umleiten der Backups fällt so auf)
    "backup_targets_changed": ActionSpec("/admin/backups"),
    "security_settings_changed": ActionSpec("/admin/settings/notifications"),
    # 1.20 (RB3, TM-05): Vier-Augen-Anträge - Antrag (die anderen Owner sollen entscheiden) und Entscheid
    "approval_requested": ActionSpec("/admin/approvals"),
    "approval_approved": ActionSpec("/admin/approvals"),
    "approval_rejected": ActionSpec("/admin/approvals"),
}

# Bereiche für security_settings_changed (Text email.adminActionAlert.areas.<code>) und ihre Seite
AREAS: dict[str, str] = {
    "ntfy": "/admin/settings/notifications",
    "email": "/admin/settings/notifications",
    "status_token": "/admin/settings/notifications",
    "backup_settings": "/admin/backups",
    "backup_protection": "/admin/backups",
    "claude_access": "/admin/claude-access",
}


class AdminAlarmDeliveryError(RuntimeError):
    """Versand eines Admin-Alarms gescheitert (Eintrag im Fehlerprotokoll)."""


@dataclass(frozen=True)
class TenantRef:
    name: str
    public_id: uuid.UUID | str


@dataclass(frozen=True)
class Channels:
    """Versandkonfiguration zu einem Zeitpunkt (``snapshot``): Mail-Konfiguration, ntfy-Ziel, Admin-URL."""
    email: object | None = None  # email_transport.EmailConfig
    ntfy_server_url: str | None = None
    ntfy_topic: str | None = None
    ntfy_token: str | None = None
    admin_url: str = ""

    @property
    def ntfy(self) -> bool:
        return bool(self.ntfy_server_url and self.ntfy_topic)


@dataclass
class Notice:
    action: str
    emails: list = field(default_factory=list)  # email_transport.OutgoingEmail
    email_config: object | None = None
    ntfy: object | None = None  # ntfy_client.NtfyMessage (click bereits absolut oder None)
    channels: Channels = field(default_factory=Channels)
    actor_admin_id: int | None = None


def snapshot(db: Session) -> Channels:
    """Aktuelle Kanäle; vor einer Änderung an Mail/ntfy aufrufen und an ``alert(before=...)`` geben."""
    from app.core.secret_crypto import decrypt_secret
    from app.notifications import email_transport

    row = db.get(PlatformNotificationSettings, 1)
    if row is None:
        return Channels()
    ntfy_on = bool(row.ntfy_enabled and row.ntfy_server_url and row.ntfy_topic)
    return Channels(
        email=email_transport.load_config(db),
        ntfy_server_url=row.ntfy_server_url if ntfy_on else None,
        ntfy_topic=row.ntfy_topic if ntfy_on else None,
        ntfy_token=decrypt_secret(row.ntfy_token_encrypted) if ntfy_on and row.ntfy_token_encrypted else None,
        admin_url=(row.admin_url or "").rstrip("/"),
    )


def _merge(before: Channels | None, now: Channels) -> Channels:
    """Kanäle von vorher haben Vorrang (abgestellter Kanal meldet noch); fehlt einer, gilt der neue."""
    if before is None:
        return now
    merged = before
    if merged.email is None:
        merged = replace(merged, email=now.email)
    if not merged.ntfy:
        merged = replace(merged, ntfy_server_url=now.ntfy_server_url, ntfy_topic=now.ntfy_topic, ntfy_token=now.ntfy_token)
    if not merged.admin_url:
        merged = replace(merged, admin_url=now.admin_url)
    return merged


def tenant_ref(db: Session, tenant_id: int | None) -> TenantRef | None:
    """Name und public_id einer Organisation (vor dem Löschen aufrufen)."""
    if tenant_id is None:
        return None
    row = db.execute(select(Tenant.name, Tenant.public_id).where(Tenant.id == tenant_id)).first()
    return TenantRef(name=row.name, public_id=row.public_id) if row is not None else None


def recipients(db: Session, *, actor_admin_id: int | None) -> list[PlatformAdmin]:
    """Alle aktiven Owner ausser dem Akteur (CLI: alle aktiven Owner)."""
    from app.core import platform_authz

    query = select(PlatformAdmin).where(PlatformAdmin.is_active.is_(True), platform_authz.owner_condition())
    if actor_admin_id is not None:
        query = query.where(PlatformAdmin.id != actor_admin_id)
    return list(db.scalars(query.order_by(PlatformAdmin.id)))


def _plain(value: object) -> str:
    """Platzhalter in Namen nicht als Textbaustein auswerten (strings.text ersetzt nacheinander)."""
    return " ".join(str(value).replace("{", "(").replace("}", ")").split())[:200]


def _path(action: str, tenant: TenantRef | None, area: str | None) -> str:
    spec = ACTIONS[action]
    if action == "security_settings_changed" and area in AREAS:
        return AREAS[area]
    if "{tenant}" in spec.path:
        if tenant is None:
            return spec.fallback or "/admin/security/audit"
        return spec.path.replace("{tenant}", str(tenant.public_id))
    return spec.path


def _facts(lang: str, *, tenant: TenantRef | None, new_name: str | None, target_admin: str | None, role: str | None,
           active: bool | None, area: str | None, credentials: bool, due_at: datetime | None = None,
           backup_target_changes: list[dict] | None = None, approval: tuple[str, str] | None = None) -> list[str]:
    from app.documents.strings import text

    base = "email.adminActionAlert"
    facts: list[str] = []
    if tenant is not None:
        facts.append(text(lang, f"{base}.fact.organisation", name=_plain(tenant.name), id=tenant.public_id))
    if new_name:
        facts.append(text(lang, f"{base}.fact.newName", name=_plain(new_name)))
    if target_admin:
        facts.append(text(lang, f"{base}.fact.admin", name=_plain(target_admin)))
    if role:
        facts.append(text(lang, f"{base}.fact.role", role=_plain(role)))
    if active is not None:
        facts.append(text(lang, f"{base}.fact.active", status=text(lang, f"{base}.status.{'active' if active else 'inactive'}")))
    if area:
        facts.append(text(lang, f"{base}.fact.area", area=text(lang, f"{base}.areas.{area}")))
    if credentials:
        facts.append(text(lang, f"{base}.fact.credentials"))
    if approval is not None:
        code, group = approval
        facts.append(text(lang, f"{base}.fact.approval", code=_plain(code), group=text(lang, f"{base}.approvalGroups.{group}")))
    if due_at is not None:
        from app.services.system_alert_service import format_local

        facts.append(text(lang, f"{base}.fact.deletionDue", at=format_local(due_at)))
    for change in backup_target_changes or []:
        kind = change.get("change") if change.get("change") in ("added", "changed", "removed") else "changed"
        name = _plain(change.get("name") or text(lang, f"{base}.backupTargetDefault", id=int(change.get("target_id") or 0)))
        facts.append(text(lang, f"{base}.fact.backupTarget", id=int(change.get("target_id") or 0), name=name,
                          change=text(lang, f"{base}.backupTargetChange.{kind}")))
    return facts


def action_label(lang: str, action: str, *, credentials: bool = False) -> str:
    from app.documents.strings import text

    key = "tenant_exported_credentials" if action == "tenant_exported" and credentials else action
    return text(lang, f"email.adminActionAlert.actions.{key}")


def prepare(
    db: Session, action: str, *, actor_admin_id: int | None, actor_name: str, tenant: TenantRef | None = None,
    new_name: str | None = None, target_admin: str | None = None, role: str | None = None, active: bool | None = None,
    area: str | None = None, credentials: bool = False, before: Channels | None = None, at: datetime | None = None,
    due_at: datetime | None = None, backup_target_changes: list[dict] | None = None, approval: tuple[str, str] | None = None,
) -> Notice | None:
    """Meldung vorbereiten oder None, wenn kein Kanal eingerichtet ist (dann Eintrag im Fehlerprotokoll)."""
    if action not in ACTIONS:
        raise ValueError(f"Unbekannte Admin-Alarm-Aktion: {action}")
    if action == "security_settings_changed" and area not in AREAS:
        raise ValueError(f"Unbekannter Bereich für den Admin-Alarm: {area}")
    from app.notifications import email_transport
    from app.notifications.render import render_admin_action_alert
    from app.services import ntfy_client
    from app.services.system_alert_service import _instance_label, format_local

    at = at or datetime.now(UTC)
    channels = _merge(before, snapshot(db))
    path = _path(action, tenant, area)
    url = f"{channels.admin_url}{path}" if channels.admin_url else None
    actor = _plain(actor_name)
    label = action_label(LANGUAGE, action, credentials=credentials)
    facts = _facts(LANGUAGE, tenant=tenant, new_name=new_name, target_admin=target_admin, role=role, active=active, area=area,
                   credentials=credentials, due_at=due_at, backup_target_changes=backup_target_changes, approval=approval)
    notice = Notice(action=action, channels=channels, actor_admin_id=actor_admin_id)
    if channels.email is not None:
        for owner in recipients(db, actor_admin_id=actor_admin_id):
            address = (owner.email or "").strip()
            if not address:
                continue
            rendered = render_admin_action_alert(
                lang=LANGUAGE, action_label=label, actor_name=actor, at=at, facts=facts, url=url,
                recipient_name=_plain(owner.display_name or address),
            )
            notice.emails.append(email_transport.OutgoingEmail(to=address, subject=rendered.subject, text=rendered.text, html=rendered.html))
        notice.email_config = channels.email
    if channels.ntfy:
        from app.documents.strings import text

        intro = text(LANGUAGE, "email.adminActionAlert.intro", actor=actor, at=format_local(at), action=label)
        notice.ntfy = ntfy_client.NtfyMessage(
            title=f"[{_instance_label()}] {text(LANGUAGE, 'email.title.adminActionAlert')}: {label}",
            message="\n".join([intro, *facts]),
            priority=NTFY_PRIORITY,
            tags=list(NTFY_TAGS),
            click=url,
        )
    if not notice.emails and notice.ntfy is None:
        if channels.email is None and not channels.ntfy:
            # Kein Kanal: der Alarm erreicht niemanden - sichtbar machen statt still verlieren. Eigene
            # Session: ein Fehler beim Protokollieren darf die Session der Anfrage nicht zurückrollen.
            _record(AdminAlarmDeliveryError(f"Admin-Alarm {action}: weder Mail noch ntfy eingerichtet"), actor_admin_id)
        return None
    return notice


def _record(exc: Exception, actor_admin_id: int | None) -> None:
    """Fehler in einer eigenen Session ins Fehlerprotokoll (wirft nie)."""
    from app.core.db import system_session

    try:
        with system_session("admin-action-alert") as db:
            record_system_error(db, exc=exc, actor_admin_id=actor_admin_id)
    except Exception:  # noqa: BLE001 - Protokollieren selbst gescheitert: bleibt im Log
        _logger.exception("Fehler beim Admin-Alarm konnte nicht protokolliert werden: %s", exc)


def deliver(notice: Notice) -> None:
    """Versand beider Kanäle unabhängig voneinander. Wirft nie; Fehler ins Fehlerprotokoll."""
    from app.core.db import system_session

    if notice.emails:
        from app.notifications import delivery_status, email_transport

        sent = 0
        for email in notice.emails:
            try:
                email_transport.send(notice.email_config, email)
                sent += 1
            except Exception as exc:  # noqa: BLE001 - je Empfänger weiter; ntfy geht unabhängig davon
                _logger.warning("Admin-Alarm %s per Mail fehlgeschlagen: %s", notice.action, exc)
                if isinstance(exc, email_transport.EmailError):
                    # Versandstatus (Ausfall-Erkennung, Login-Hinweis); wirft nie
                    try:
                        with system_session("admin-action-alert") as db:
                            delivery_status.record_failure(db, exc, kind="admin_action_alert")
                    except Exception:  # noqa: BLE001 - Status ist Zusatz; der Fehler geht unten ins Protokoll
                        _logger.exception("Versandstatus nach Admin-Alarm nicht gespeichert")
                _record(AdminAlarmDeliveryError(f"Admin-Alarm {notice.action} per Mail: {exc}"), notice.actor_admin_id)
        if sent:
            try:
                with system_session("admin-action-alert") as db:
                    delivery_status.record_success(db)
            except Exception:  # noqa: BLE001 - Versandstatus ist Zusatz
                _logger.exception("Versandstatus nach Admin-Alarm nicht gespeichert")
    if notice.ntfy is not None:
        from app.services import ntfy_client

        try:
            ntfy_client.send(server_url=notice.channels.ntfy_server_url, topic=notice.channels.ntfy_topic,
                             token=notice.channels.ntfy_token, message=notice.ntfy)
        except Exception as exc:  # noqa: BLE001 - Mail ist (oder war) unabhängig davon unterwegs
            _logger.warning("Admin-Alarm %s per ntfy fehlgeschlagen: %s", notice.action, exc)
            _record(AdminAlarmDeliveryError(f"Admin-Alarm {notice.action} per ntfy: {exc}"), notice.actor_admin_id)


def _dispatch(notice: Notice) -> None:
    """Versand sofort in einem eigenen Thread (auch während eines langen Downloads). Tests ersetzen das."""
    threading.Thread(target=deliver, args=(notice,), name=f"admin-action-alert-{notice.action}", daemon=True).start()


def alert(
    db: Session, action: str, *, actor: CurrentAdmin | None, tenant: TenantRef | None = None, tenant_id: int | None = None,
    new_name: str | None = None, target_admin: str | None = None, role: str | None = None, active: bool | None = None,
    area: str | None = None, credentials: bool = False, before: Channels | None = None, sync: bool = False,
    system_actor: str | None = None, due_at: datetime | None = None, backup_target_changes: list[dict] | None = None,
    approval: tuple[str, str] | None = None,
) -> bool:
    """Nach der (committeten) Aktion aufrufen. ``actor`` None heisst Server-Konsole (admin_cli) bzw.,
    mit ``system_actor`` (Textschlüssel unter email.adminActionAlert, z. B. ``jobActor``), ein
    Hintergrundjob. True, wenn eine Meldung unterwegs ist. Fehler brechen die Aktion nie ab."""
    try:
        if tenant is None and tenant_id is not None:
            tenant = tenant_ref(db, tenant_id)
        from app.documents.strings import text

        if actor is None:
            actor_admin_id, actor_name = None, text(LANGUAGE, f"email.adminActionAlert.{system_actor or 'cliActor'}")
        else:
            # Nie die E-Mail-Adresse: ohne Anzeigenamen ein neutraler Text mit der internen Nummer
            actor_admin_id = actor.admin_id
            actor_name = (actor.display_name or "").strip() or text(LANGUAGE, "email.adminActionAlert.adminFallback", id=actor.admin_id)
        notice = prepare(
            db, action, actor_admin_id=actor_admin_id, actor_name=actor_name, tenant=tenant, new_name=new_name,
            target_admin=target_admin, role=role, active=active, area=area, credentials=credentials, before=before,
            due_at=due_at, backup_target_changes=backup_target_changes, approval=approval,
        )
    except Exception as exc:  # noqa: BLE001 - die Aktion ist gespeichert; Alarm bestmöglich, Fehler sichtbar
        _logger.exception("Admin-Alarm %s konnte nicht vorbereitet werden", action)
        try:
            db.rollback()  # die Aktion ist committet; nur die abgebrochene Vorbereitung verwerfen
        except Exception:  # noqa: BLE001 - eine committete Aktion endet nie mit 500 wegen des Alarms
            _logger.exception("Rollback nach gescheitertem Admin-Alarm fehlgeschlagen")
        _record(exc, actor.admin_id if actor is not None else None)
        return False
    if notice is None:
        return False
    if sync:
        deliver(notice)
    else:
        _dispatch(notice)
    return True


def safe_snapshot(db: Session) -> Channels | None:
    """``snapshot`` ohne Risiko für die Aktion: bei Fehlern None (dann gelten die Kanäle danach)."""
    try:
        return snapshot(db)
    except Exception as exc:  # noqa: BLE001
        _logger.exception("Kanäle für den Admin-Alarm nicht lesbar")
        try:
            db.rollback()
        except Exception:  # noqa: BLE001
            _logger.exception("Rollback nach unlesbaren Alarm-Kanälen fehlgeschlagen")
        _record(exc, None)
        return None
