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
# Stand im Pendenz-Popup (GET …/reminder, 1.18): je Öffnen und nach dem Senden einmal
STATUS_REQUESTS_PER_HOUR = 300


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


def remind(
    db: Session, todo: ProtocolTodo, *, actor_user_id: int | None, now: datetime | None = None, only: set[int] | None = None,
) -> ReminderResult:
    """Erinnerungen anlegen (ohne Commit). Wirft ``ReminderError``, wenn niemand erinnert wurde:
    ``todo_reminder_nobody`` (niemand offen bzw. nur man selbst), ``todo_reminder_too_soon`` (alle
    in den letzten 24 h schon erinnert) oder ``todo_reminder_limit`` (Tagesgrenze der Organisation).
    ``only`` (1.18, Auswahl im Popover): nur diese Personen (interne IDs); wer kein Ziel der Pendenz
    ist, fällt still weg - eine Auswahl ohne gültiges Ziel ergibt ``todo_reminder_nobody``."""
    now = now or _now()
    pairs = [(item, pid) for item, pid in targets(db, todo) if pid != actor_user_id and (only is None or pid in only)]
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


# ── Stand für das Pendenz-Popup (1.18, Design «Pendenz Erinnern») ──────────────────────────


@dataclass(frozen=True)
class RecipientStatus:
    participant_id: int
    name: str
    is_self: bool
    channels: tuple[str, ...]
    last_reminded_at: datetime | None
    available: bool
    retry_at: datetime | None


@dataclass(frozen=True)
class ReminderStatus:
    released: bool
    recipients: list[RecipientStatus]
    last_reminded_at: datetime | None
    last_reminded_by_id: int | None
    last_reminded_by: str | None
    last_reminded_names: list[str]


def channels_for(db: Session, tenant_id: int, participant_id: int) -> tuple[str, ...]:
    """Über welche Kanäle eine Erinnerung die Person erreichen würde - dieselben Prüfungen wie beim
    Versand (dispatch: Adresse, Login/«ohne Login benachrichtigen», Mail-Einstellung der Kategorie;
    inbox: Konto mit Login, App-Einstellung). Leer = sie bekäme nichts."""
    from app.notifications import inbox
    from app.notifications.catalog import KINDS
    from app.notifications.dispatch import preference_enabled, recipient_block_reason

    spec = KINDS[KIND]
    channels: list[str] = []
    person = db.get(Participant, participant_id)
    if spec.mail and recipient_block_reason(person, tenant_id, spec.group) is None and preference_enabled(db, participant_id, spec.category):
        channels.append("email")
    if spec.inbox and inbox.eligible(db, KIND, tenant_id, [participant_id]):
        channels.append("app")
    return tuple(channels)


def status(db: Session, todo: ProtocolTodo, *, actor_user_id: int | None, now: datetime | None = None) -> ReminderStatus:
    """Wer sich erinnern liesse (je Person Kanäle, zuletzt erinnert, ab wann wieder) und die letzte
    Erinnerung zur Pendenz (wann, von wem, an wen). Schreibt nichts."""
    now = now or _now()
    try:
        pairs = targets(db, todo)
        released = True
    except ReminderError:
        pairs, released = [], False
    ids = [item.id for item, _ in pairs] or [todo.id]
    latest = _latest(db, todo.tenant_id, ids)
    people = [pid for _, pid in pairs]
    names = dict(db.execute(
        select(Participant.id, Participant.display_name).where(Participant.id.in_(people), Participant.tenant_id == todo.tenant_id)
    ).all()) if people else {}
    recipients: list[RecipientStatus] = []
    for item, pid in pairs:
        last = latest.get((item.id, pid))
        last_at = last[1] if last is not None else None
        retry = last_at + INTERVAL if last_at is not None and last_at > now - INTERVAL else None
        is_self = pid == actor_user_id
        channels = () if is_self else channels_for(db, todo.tenant_id, pid)
        recipients.append(RecipientStatus(
            participant_id=pid, name=names.get(pid) or "", is_self=is_self, channels=channels, last_reminded_at=last_at,
            available=not is_self and retry is None and bool(channels), retry_at=retry,
        ))
    # Letzte Erinnerung: jüngster Zeitpunkt; dieselbe Aktion (gleiche Transaktion) teilt ihn
    rows = db.execute(
        select(Notification.created_at, Notification.recipient_id, Notification.payload)
        .where(Notification.tenant_id == todo.tenant_id, Notification.kind == KIND, Notification.subject_id.in_(ids))
        .order_by(Notification.created_at.desc(), Notification.id.desc())
        .limit(200)
    ).all()
    last_at = rows[0][0] if rows else None
    batch = [row for row in rows if row[0] == last_at] if rows else []
    by = (batch[0][2] or {}).get("by") if batch else None
    by_id = by if isinstance(by, int) else None
    extra = {pid for _, pid, _ in batch} | ({by_id} if by_id is not None else set())
    missing = extra - set(names)
    if missing:
        names.update(dict(db.execute(
            select(Participant.id, Participant.display_name).where(Participant.id.in_(missing), Participant.tenant_id == todo.tenant_id)
        ).all()))
    return ReminderStatus(
        released=released, recipients=recipients, last_reminded_at=last_at, last_reminded_by_id=by_id,
        last_reminded_by=names.get(by_id) if by_id is not None else None,
        last_reminded_names=[names[pid] for pid in dict.fromkeys(pid for _, pid, _ in batch) if names.get(pid)],
    )
