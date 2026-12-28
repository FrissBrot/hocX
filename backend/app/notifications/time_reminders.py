"""Erinnerung «Woche nicht eingereicht» (hocX 1.19, Reste Zeiterfassung, Entscheid E9 vom 28.12.2026).

- Organisation: ``time_settings.week_reminder`` (Vorgabe an, Einstellungen › Zeit › Erfassung). Fester Versand
  **Montag ab 07:00 Ortszeit (Europe/Zurich) für die Vorwoche** - derselbe feste Morgen wie die übrigen
  Erinnerungen (``event_reminders``), darum keine Wahl von Wochentag/Uhrzeit (Brief 76 vereinfacht, E9).
- Person: Kategorie ``time_reminders`` in den Benachrichtigungen (App und/oder E-Mail, nur sichtbar mit
  ``time.track``). Abo-Funktion ``time_tracking`` muss voll gebucht sein.
- Wer: Personen mit eigenen Einträgen der Vorwoche im **Entwurf** oder **zurückgewiesen**, die sie noch einreichen
  können - Projekt geplant/aktiv und nicht archiviert, Monat nicht gesperrt. Einträge, die eine Leitung für Personen
  ohne Login erfasst hat, erinnern niemanden (ohne Login keine Benachrichtigung). Wer gar nichts erfasst hat, wird
  nicht erinnert: hocX weiss nicht, wer erfassen müsste (keine Überwachung, Bau-Prüfung 2.5).
- Loop ``time_week_reminders`` (job-worker, alle 30 Minuten, eigene Lock-ID): idempotent über ``dedupe`` = Montag der
  Vorwoche - je Person und Woche höchstens eine Erinnerung, auch bei mehreren Läufen oder Neustarts.
- Beim Versand rechnet der Lader neu (``items_for``): ist inzwischen alles eingereicht, entfällt die Mail.
- Inhalt nur Woche und Anzahl offener Einträge - keine Projekte, Texte oder Stunden.
"""
from __future__ import annotations

from datetime import UTC, date, datetime, timedelta

from sqlalchemy import and_, exists, func, select
from sqlalchemy.orm import Session

from app.core.swiss_date import SWISS_TZ
from app.core.tenant_scope import tenant_scope
from app.models import TenantFeature
from app.notifications import publish

KIND = "time.week_open"
REMINDER_WEEKDAY = 0  # Montag
REMINDER_HOUR = 7
OPEN_STATUSES = ("draft", "rejected")
FEATURE = "time_tracking"


def week_of(today: date) -> tuple[date, date]:
    """Vorwoche (Montag bis Sonntag) zu einem Montag ``today``."""
    start = today - timedelta(days=today.weekday() + 7)
    return start, start + timedelta(days=6)


def open_counts(db: Session, tenant_id: int, week_start: date, week_end: date, person_ids: list[int] | None = None) -> dict[int, int]:
    """Offene (noch einreichbare) Einträge der Woche je Person. Gleiche Regeln wie das Einreichen in ``time_service``:
    Projekt geplant/aktiv und nicht archiviert, Monat nicht gesperrt."""
    from app.models.project_entities import Project
    from app.models.time_entities import TimeEntry, TimePeriodLock
    from app.services.time_service import TRACKABLE_PROJECT_STATUSES

    locked = exists().where(and_(
        TimePeriodLock.tenant_id == TimeEntry.tenant_id,
        TimePeriodLock.month == func.date_trunc("month", TimeEntry.work_date).cast(TimePeriodLock.month.type),
    ))
    statement = (
        select(TimeEntry.person_user_id, func.count())
        .join(Project, and_(Project.tenant_id == TimeEntry.tenant_id, Project.id == TimeEntry.project_id))
        .where(
            TimeEntry.tenant_id == tenant_id, TimeEntry.person_user_id.is_not(None),
            TimeEntry.status.in_(OPEN_STATUSES), TimeEntry.work_date >= week_start, TimeEntry.work_date <= week_end,
            Project.status.in_(TRACKABLE_PROJECT_STATUSES), Project.archived_at.is_(None), ~locked,
        )
        .group_by(TimeEntry.person_user_id)
    )
    if person_ids is not None:
        statement = statement.where(TimeEntry.person_user_id.in_(person_ids))
    return {int(person): int(count) for person, count in db.execute(statement).all()}


def _tracks_time(db: Session, user_id: int) -> bool:
    from app.core.permissions import P
    from app.core.security import load_role_permissions

    return P.TIME_TRACK.value in load_role_permissions(db, user_id)[0]


def scan(db: Session, *, now: datetime | None = None) -> dict[str, int]:
    """Ein Lauf des Loops (idempotent). Nur montags ab 07:00 Ortszeit; ``now`` für Tests."""
    now = now or datetime.now(UTC)
    if now.tzinfo is None:
        now = now.replace(tzinfo=UTC)
    local = now.astimezone(SWISS_TZ)
    counts = {"tenants": 0, "notifications": 0}
    if local.weekday() != REMINDER_WEEKDAY or local.hour < REMINDER_HOUR:
        return counts
    week_start, week_end = week_of(local.date())
    tenant_ids = list(db.scalars(select(TenantFeature.tenant_id).where(
        TenantFeature.feature_code == FEATURE, TenantFeature.access == "full").order_by(TenantFeature.tenant_id)))
    for tenant_id in tenant_ids:
        # Je Mandant gebunden (SECURITY-RULES 1.5): RLS als zweite Sicherung neben den Filtern
        with tenant_scope(db, tenant_id):
            counts["notifications"] += _scan_tenant(db, tenant_id, week_start, week_end)
            counts["tenants"] += 1
        # Je Mandant festschreiben: kurze Transaktionen, ein Fehler später verliert nichts (idempotent über dedupe)
        db.commit()
    return counts


def _scan_tenant(db: Session, tenant_id: int, week_start: date, week_end: date) -> int:
    from app.services.time_service import settings_for

    if not settings_for(db, tenant_id).week_reminder:
        return 0
    created = 0
    for person_id, count in sorted(open_counts(db, tenant_id, week_start, week_end).items()):
        if not _tracks_time(db, person_id):
            continue
        created += publish(
            db, kind=KIND, tenant_id=tenant_id, recipient_ids=[person_id], subject_id=None,
            payload={"week": week_start.isoformat(), "open": count}, dedupe=week_start.isoformat(),
        )
    return created


def items_for(db: Session, notifications: list, recipient_id: int, **_) -> dict[int, dict]:
    """Versand: je Eintrag die Woche und die heute noch offenen Einträge. Alles eingereicht (oder Erinnerung
    inzwischen ausgeschaltet): kein Eintrag - die Mail entfällt («obsolete»)."""
    from app.models import AppUser
    from app.services.time_service import settings_for

    person = db.get(AppUser, recipient_id)
    if person is None:
        return {}
    if not settings_for(db, person.tenant_id).week_reminder:
        return {}
    # Abo-Funktion zwischen Anlage und Versand gekündigt: keine Erinnerung mehr (Security-Review N2)
    if db.scalar(select(TenantFeature.access).where(TenantFeature.tenant_id == person.tenant_id,
                                                    TenantFeature.feature_code == FEATURE)) != "full":
        return {}
    items: dict[int, dict] = {}
    for notification in notifications:
        raw = (notification.payload or {}).get("week")
        try:
            week_start = date.fromisoformat(str(raw))
        except ValueError:
            continue
        count = open_counts(db, person.tenant_id, week_start, week_start + timedelta(days=6), [recipient_id]).get(recipient_id, 0)
        if count:
            items[notification.id] = {"week": week_start.isoformat(), "week_end": (week_start + timedelta(days=6)).isoformat(),
                                      "open": count}
    return items
