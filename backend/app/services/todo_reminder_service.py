"""Manuelles Erinnern an offene Pendenzen (hocX 1.16, Paket T1, Entscheid 8 vom 12.12.2026).

Bearbeitende (meetings.edit, Prüfung in der Route) erinnern
- eine Person einer Sammelpendenz (Aktion «Erinnern» an deren Kind-Pendenz),
- alle offenen Personen einer Sammelpendenz («Alle Offenen erinnern» an der Eltern-Pendenz) oder
- die Verantwortlichen einer gewöhnlichen Pendenz (Dialog der Pendenz).

Regeln:
- Fester Text (Mailvorlage ``todo.reminder`` bzw. App-Eintrag), keine freie Notiz - kein Weg, über
  hocX beliebige Mails zu verschicken.
- Nur offene, freigegebene Pendenzen (wie die automatische Erinnerung: ohne Protokoll immer, sonst
  erst ab Protokollabschluss), nie an die handelnde Person selbst.
- Je Pendenz und Person höchstens einmal in 24 Stunden, je Organisation höchstens 200 pro Tag
  (Kalendertag Europe/Zurich).
- Zustellung über ``publish`` (Art ``todo.reminder_manual``, Kategorie «Erinnerungen»): es gelten die
  Benachrichtigungs-Einstellungen der Person (App und Mail je nach Wahl).

Quelle für Sperre und Anzeige («Zuletzt erinnert … von …») sind die Benachrichtigungszeilen selbst
(Tabelle ``notification``) - keine eigene Spalte. Gleichzeitige Anfragen: der dedupe-Schlüssel enthält
die ID der letzten Erinnerung an diese Person; wer dieselbe Lage sieht, erzeugt denselben Schlüssel,
nur eine Zeile entsteht (uq_notification_dedupe_key). Die Tagesgrenze der Organisation zählt und
schreibt unter einer Transaktionssperre je Mandant (TODO_REMINDER_LOCK_NAMESPACE), damit gleichzeitige
«Alle Offenen erinnern» sie nicht mehrfach ausschöpfen.
"""
from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime, time, timedelta, timezone
from zoneinfo import ZoneInfo

from sqlalchemy import func, select, text
from sqlalchemy.orm import Session

from app.core.lock_ids import TODO_REMINDER_LOCK_NAMESPACE
from app.models import Notification, Participant, ProtocolTodo
from app.notifications import publish
from app.notifications import todos as todo_notifications

TZ = ZoneInfo("Europe/Zurich")
KIND = "todo.reminder_manual"
INTERVAL = timedelta(hours=24)
TENANT_DAILY_LIMIT = 200
# Anfragen je handelnder Person und Stunde (Kosten begrenzen; Route, Redis)
REQUESTS_PER_HOUR = 60


class ReminderError(ValueError):
    """Erwartete Ablehnung mit stabilem Code (Route: 409 bzw. 429 mit ``retry_at``)."""

    def __init__(self, code: str, message: str, *, retry_at: datetime | None = None) -> None:
        super().__init__(message)
        self.code = code
        self.retry_at = retry_at


@dataclass(frozen=True)
class ReminderResult:
    reminded: int
    too_soon: int
    limited: int
    retry_at: datetime | None


def _now() -> datetime:
    return datetime.now(timezone.utc)


def _start_of_day(now: datetime) -> datetime:
    local = now.astimezone(TZ)
    return datetime.combine(local.date(), time(0), tzinfo=TZ)


def targets(db: Session, todo: ProtocolTodo) -> list[tuple[ProtocolTodo, int]]:
    """(Pendenz, Person) je Empfänger: Eltern-Pendenz → ihre offenen Kinder, sonst die
    Verantwortlichen der Pendenz selbst. Leer, wenn nichts offen ist. Wirft ``ReminderError``,
    solange die Pendenz nicht freigegeben ist (Protokoll-Entwurf)."""
    from app.services import todo_collective_service as collective

    if todo.pending_delete:
        return []
    if not todo_notifications.released(db, todo):
        raise ReminderError("todo_reminder_not_released", "Pendenzen aus einem Protokoll-Entwurf werden erst nach dem Abschluss gemeldet.")
    if collective.is_parent(todo):
        return [
            (child, child.assigned_participant_id)
            for child in collective.open_children(db, todo.id) if child.assigned_participant_id is not None
        ]
    if not todo_notifications._is_open(db, todo):
        return []
    return [(todo, pid) for pid in todo_notifications.assignee_ids(db, todo) if pid is not None]


def _latest(db: Session, tenant_id: int, todo_ids: list[int]) -> dict[tuple[int, int], tuple[int, datetime]]:
    """Letzte manuelle Erinnerung je (Pendenz, Person): (Zeilen-ID, Zeitpunkt)."""
    if not todo_ids:
        return {}
    rows = db.execute(
        select(Notification.subject_id, Notification.recipient_id, func.max(Notification.id), func.max(Notification.created_at))
        .where(Notification.tenant_id == tenant_id, Notification.kind == KIND, Notification.subject_id.in_(todo_ids))
        .group_by(Notification.subject_id, Notification.recipient_id)
    ).all()
    return {(subject_id, recipient_id): (last_id, created_at) for subject_id, recipient_id, last_id, created_at in rows}


def sent_today(db: Session, tenant_id: int, *, now: datetime | None = None) -> int:
    """Manuelle Erinnerungen der Organisation seit Mitternacht (Ortszeit)."""
    return int(db.scalar(
        select(func.count(Notification.id)).where(
            Notification.tenant_id == tenant_id, Notification.kind == KIND, Notification.created_at >= _start_of_day(now or _now()),
        )
    ) or 0)


def remind(db: Session, todo: ProtocolTodo, *, actor_user_id: int | None, now: datetime | None = None) -> ReminderResult:
    """Erinnerungen anlegen (ohne Commit). Wirft ``ReminderError``, wenn niemand erinnert wurde:
    ``todo_reminder_nobody`` (niemand offen bzw. nur man selbst), ``todo_reminder_too_soon`` (alle
    in den letzten 24 h schon erinnert) oder ``todo_reminder_limit`` (Tagesgrenze der Organisation)."""
    now = now or _now()
    pairs = [(item, pid) for item, pid in targets(db, todo) if pid != actor_user_id]
    if not pairs:
        raise ReminderError("todo_reminder_nobody", "Niemand zu erinnern: keine offene Person.")
    # Tagesgrenze: Zählen und Schreiben unter einer Sperre je Mandant (bis Commit/Rollback der Anfrage)
    db.execute(text("SELECT pg_advisory_xact_lock(:ns, :tenant_id)"), {"ns": TODO_REMINDER_LOCK_NAMESPACE, "tenant_id": todo.tenant_id})
    latest = _latest(db, todo.tenant_id, [item.id for item, _ in pairs])
    remaining = max(0, TENANT_DAILY_LIMIT - sent_today(db, todo.tenant_id, now=now))
    reminded = too_soon = limited = 0
    retry: list[datetime] = []
    for item, participant_id in pairs:
        last = latest.get((item.id, participant_id))
        if last is not None and last[1] > now - INTERVAL:
            too_soon += 1
            retry.append(last[1] + INTERVAL)
            continue
        if remaining <= 0:
            limited += 1
            continue
        created = publish(
            db, kind=KIND, tenant_id=todo.tenant_id, recipient_ids=[participant_id], subject_id=item.id,
            payload={"by": actor_user_id}, dedupe=f"{item.id}:{last[0] if last is not None else 0}",
        )
        if created:
            reminded += 1
            remaining -= 1
        else:
            # Gleichzeitig schon erinnert (gleicher dedupe-Schlüssel)
            too_soon += 1
            retry.append(now + INTERVAL)
    if reminded == 0:
        if limited:
            raise ReminderError(
                "todo_reminder_limit", "Die Organisation hat heute schon zu viele Erinnerungen verschickt.",
                retry_at=_start_of_day(now) + timedelta(days=1),
            )
        raise ReminderError("todo_reminder_too_soon", "Diese Person wurde in den letzten 24 Stunden schon erinnert.", retry_at=min(retry))
    return ReminderResult(reminded=reminded, too_soon=too_soon, limited=limited, retry_at=min(retry) if retry else None)


def last_reminders(db: Session, children: dict[int, int]) -> dict[int, tuple[datetime, str | None]]:
    """Letzte manuelle Erinnerung je Kind-Pendenz (ID → Mandant): Zeitpunkt und Name der Person, die
    erinnert hat (nur Personen desselben Mandanten). Für die Personentabelle der Sammelpendenz."""
    by_tenant: dict[int, list[int]] = {}
    for child_id, tenant_id in children.items():
        by_tenant.setdefault(tenant_id, []).append(child_id)
    result: dict[int, tuple[datetime, str | None]] = {}
    for tenant_id, ids in by_tenant.items():
        rows = db.execute(
            select(Notification.subject_id, Notification.created_at, Notification.payload)
            .where(Notification.tenant_id == tenant_id, Notification.kind == KIND, Notification.subject_id.in_(ids))
            .order_by(Notification.subject_id, Notification.created_at.desc(), Notification.id.desc())
        ).all()
        latest: dict[int, tuple[datetime, int | None]] = {}
        for subject_id, created_at, payload in rows:
            if subject_id not in latest:
                by = (payload or {}).get("by")
                latest[subject_id] = (created_at, by if isinstance(by, int) else None)
        actor_ids = {by for _, by in latest.values() if by is not None}
        names = dict(db.execute(
            select(Participant.id, Participant.display_name).where(Participant.id.in_(actor_ids), Participant.tenant_id == tenant_id)
        ).all()) if actor_ids else {}
        for subject_id, (created_at, by) in latest.items():
            result[subject_id] = (created_at, names.get(by) if by is not None else None)
    return result
