"""Sicherheitsmeldung an die anderen Plattform-Owner, wenn ein Vorfall abgeschlossen wird (1.12).

Seit 1.12 setzt ein angemeldeter Owner Status und Zuständigkeit eines Vorfalls ohne erneuten Passkey
(Nutzer-Entscheid 2026-12-03). Damit eine übernommene Session Vorfälle nicht unbemerkt schliessen
kann, bekommen alle **anderen** aktiven Owner eine Mail, sobald ein Vorfall auf «Erledigt» oder
«Fehlalarm» wechselt (auch über «Das war ich»). Kein Versand bei «In Bearbeitung», «Neu» oder
Wieder öffnen. Inhalt: Vorfall-Nummer, neuer Status, Akteur (Anzeigename des Admins), Zeit und Link
``/admin/security/incidents?incident=<id>`` - keine Daten der Betroffenen (Pseudonyme, Netze,
Mandanten). Nicht abschaltbar.

Kanal: die Plattform-Mail (Adminportal › Benachrichtigungen › E-Mail) an jede Owner-Adresse. Ist sie
nicht eingerichtet, geht ersatzweise eine Meldung auf den ntfy-Kanal der Überwachung (der Kanal ist
nicht persönlich, er erreicht alle, die ihn abonniert haben). Entprellt je Vorfall, Status und
Statuswechsel (Zeitleiste) über Redis (``DEDUPE_SECONDS``): Wiederholungen desselben Abschlusses melden nicht
doppelt, ein erneutes Schliessen nach Wieder öffnen meldet immer. Ist Redis weg, wird trotzdem gesendet.
Gibt es nur einen Owner, bekommt niemand eine Meldung (es gibt keinen anderen).

Empfänger, Konfiguration und Texte entstehen in der Anfrage (deren Session); der eigentliche Versand
läuft danach als Hintergrundaufgabe, damit ein langsamer SMTP-Server die Antwort nicht aufhält.
Fehler landen im Fehlerprotokoll (``record_system_error``), der Vorfall selbst ist dann schon gespeichert.
"""
from __future__ import annotations

import logging
from dataclasses import dataclass, field
from datetime import UTC, datetime

from fastapi import BackgroundTasks
from sqlalchemy import select
from sqlalchemy import text as text_sql
from sqlalchemy.orm import Session

from app.core.error_log import record_system_error
from app.core.redis_client import get_redis_sync
from app.models import PlatformAdmin, PlatformNotificationSettings

_logger = logging.getLogger(__name__)

NOTIFY_STATUSES = frozenset({"resolved", "false_positive"})
DEDUPE_SECONDS = 60 * 60
DEDUPE_PREFIX = "incident-closed-notice:"
# Plattform-Owner haben keine gespeicherte Sprache; Betreibersprache wie die ntfy-Meldungen
LANGUAGE = "de"


def incident_label(incident_id: int) -> str:
    return f"INC-{incident_id:04d}"


@dataclass
class Notice:
    emails: list = field(default_factory=list)  # email_transport.OutgoingEmail
    config: object | None = None  # email_transport.EmailConfig
    ntfy: object | None = None  # ntfy_client.NtfyMessage (Ersatz ohne Mail)
    actor_admin_id: int | None = None


def _first_notice(incident_id: int, status: str, change_id: int | None) -> bool:
    """True, wenn für genau diesen Abschluss noch nichts verschickt wurde. Der Schlüssel enthält die
    ID des Statuswechsels in der Zeitleiste: jedes Wieder öffnen und erneute Schliessen ist ein neuer
    Abschluss und meldet wieder (Security-Review 1.12 M1) - entprellt werden nur Wiederholungen
    desselben Abschlusses."""
    stamp = str(change_id) if change_id is not None else "none"
    try:
        return bool(get_redis_sync().set(f"{DEDUPE_PREFIX}{incident_id}:{status}:{stamp}", "1", nx=True, ex=DEDUPE_SECONDS))
    except Exception:  # noqa: BLE001 - Redis weg: lieber doppelt melden als eine Sicherheitsmeldung verlieren
        _logger.warning("Entprellung der Vorfall-Meldung nicht möglich (Redis), sende trotzdem")
        return True


def recipients(db: Session, *, actor_admin_id: int) -> list[PlatformAdmin]:
    """Alle aktiven Owner ausser dem Akteur."""
    return list(db.scalars(
        select(PlatformAdmin)
        .where(PlatformAdmin.is_active.is_(True), PlatformAdmin.role == "owner", PlatformAdmin.id != actor_admin_id)  # rbac-ok: Plattform-Admin-Rolle, kein Mandanten-Rollencode
        .order_by(PlatformAdmin.id)
    ))


def prepare(db: Session, *, incident_id: int, status: str, actor_admin_id: int, actor_name: str, at: datetime | None = None) -> Notice | None:
    """Meldung vorbereiten (Empfänger, Texte, Konfiguration) oder None, wenn nichts zu senden ist."""
    if status not in NOTIFY_STATUSES:
        return None
    owners = [owner for owner in recipients(db, actor_admin_id=actor_admin_id) if (owner.email or "").strip()]
    if not owners:
        return None
    change_id = db.scalar(
        text_sql("SELECT max(id) FROM security_incident_activity WHERE incident_id = :id AND kind = 'status'"), {"id": incident_id},
    )
    if not _first_notice(incident_id, status, change_id):
        return None
    # Platzhalter im Anzeigenamen nicht als Textbaustein auswerten (strings.text ersetzt nacheinander)
    actor_name = actor_name.replace("{", "(").replace("}", ")")
    from app.notifications import email_transport
    from app.notifications.render import render_incident_closed
    from app.documents.strings import text

    at = at or datetime.now(UTC)
    label = incident_label(incident_id)
    row = db.get(PlatformNotificationSettings, 1)
    admin_url = (row.admin_url or "").rstrip("/") if row is not None else ""
    path = f"/admin/security/incidents?incident={incident_id}"
    url = f"{admin_url}{path}" if admin_url else None
    config = email_transport.load_config(db)
    if config is not None:
        emails = []
        for owner in owners:
            rendered = render_incident_closed(
                lang=LANGUAGE, incident_label=label, status=status, actor_name=actor_name, at=at, url=url,
                recipient_name=owner.display_name or owner.email,
            )
            emails.append(email_transport.OutgoingEmail(to=owner.email.strip(), subject=rendered.subject, text=rendered.text, html=rendered.html))
        return Notice(emails=emails, config=config, actor_admin_id=actor_admin_id)
    if row is not None and row.ntfy_enabled:
        from app.services import ntfy_client
        from app.services.system_alert_service import _instance_label, format_local

        status_label = text(LANGUAGE, f"email.incidentClosed.status.{status}")
        return Notice(ntfy=ntfy_client.NtfyMessage(
            title=f"[{_instance_label()}] {label}: {status_label}",
            message=text(LANGUAGE, "email.incidentClosed.intro", incident=label, status=status_label, actor=actor_name, at=format_local(at)),
            priority=3,
            tags=["shield"],
            click=path,
        ), actor_admin_id=actor_admin_id)
    _logger.warning("Vorfall %s abgeschlossen, aber weder Mail noch ntfy eingerichtet: keine Meldung an andere Owner", label)
    return None


def deliver(notice: Notice) -> None:
    """Versand (Hintergrundaufgabe nach der Antwort). Wirft nie; Fehler ins Fehlerprotokoll."""
    from app.core.db import system_session

    if notice.emails:
        from app.notifications import delivery_status, email_transport

        sent = 0
        for email in notice.emails:
            try:
                email_transport.send(notice.config, email)
                sent += 1
            except email_transport.EmailError as exc:
                # Versandstatus (Ausfall-Erkennung, Login-Hinweis) und gedrosselt ins Fehlerprotokoll
                _logger.warning("Vorfall-Meldung per Mail fehlgeschlagen: %s", exc)
                with system_session("incident-closed-notice") as db:
                    delivery_status.record_failure(db, exc, kind="incident_closed")
            except Exception as exc:  # noqa: BLE001 - je Empfänger weiter; unerwartete Fehler festhalten
                _logger.warning("Vorfall-Meldung per Mail fehlgeschlagen: %s", exc)
                with system_session("incident-closed-notice") as db:
                    record_system_error(db, exc=exc, actor_admin_id=notice.actor_admin_id)
        if sent:
            with system_session("incident-closed-notice") as db:
                delivery_status.record_success(db)
        return
    if notice.ntfy is not None:
        from app.services.notification_settings_service import NotificationSettingsService

        with system_session("incident-closed-notice") as db:
            try:
                NotificationSettingsService().send(db, notice.ntfy)
            except Exception as exc:  # noqa: BLE001 - Vorfall ist gespeichert; Fehler festhalten
                _logger.warning("Vorfall-Meldung per ntfy fehlgeschlagen: %s", exc)
                db.rollback()
                record_system_error(db, exc=exc, actor_admin_id=notice.actor_admin_id)


def schedule(
    db: Session, background: BackgroundTasks, *, incident_id: int, status: str, actor_admin_id: int, actor_name: str,
) -> bool:
    """Nach einem Statuswechsel aufrufen (nach dem Commit). True, wenn eine Meldung eingeplant wurde.
    Ein Fehler beim Vorbereiten bricht die Anfrage nicht ab, er landet im Fehlerprotokoll."""
    try:
        notice = prepare(db, incident_id=incident_id, status=status, actor_admin_id=actor_admin_id, actor_name=actor_name)
    except Exception as exc:  # noqa: BLE001 - der Statuswechsel ist gespeichert; Meldung bestmöglich
        db.rollback()
        record_system_error(db, exc=exc, actor_admin_id=actor_admin_id)
        return False
    if notice is None:
        return False
    background.add_task(deliver, notice)
    return True
