"""An-/Abmelden per Link (hocX 1.19, Roadmap D1; Konzept ``release-1.19/roadmap-D-KONZEPT.md`` Abschnitt 1).

Eingeladene bekommen in Erinnerung (D2) und Einladung (D3) die Knöpfe «Ich komme» / «Ich komme nicht».
Beide führen auf die öffentliche Seite ``/termin#token=…&answer=yes|no``; dort bestätigt die Person mit
einem Klick (Öffnen allein ändert nichts - Mail-Scanner folgen Links).

Entscheide 26.12.2026 (verbindlich):
- R1: Link für alle Termine mit Anwesenheit, je Termin abschaltbar (``event.rsvp_link_enabled``);
  vertrauliche Termine nie (Kanal ``share``, höchstens «intern», ``event_linkable``).
- R2: Zu-/Absage und Grund aus der Auswahl (``REASON_CATEGORIES``), keine freie Notiz.
- R3: Antworten bis Anmeldeschluss bzw. Terminbeginn; danach zeigt die Seite «nicht mehr möglich»;
  7 Tage nach dem Termin ist der Link ungültig.
- R4: auch Personen mit Login.

Sicherheit (SECURITY-RULES 1.5, 1.6, 3.2, 3.4, 3.6):
- 256 Bit Zufall (``secrets.token_urlsafe(32)``), gespeichert wird nur der SHA-256-Hash.
- Token nur im URL-Fragment und im POST-Body, nie in Pfad oder Query.
- Der Link bindet Mandant, Termin und Person. Bei jedem Zugriff wird neu geprüft: nicht widerrufen,
  nicht abgelaufen, Organisation nicht gesperrt, Termin vorhanden, Schalter an, Anwesenheit erfasst,
  Stufe höchstens «intern», Person aktiv und noch eingeladen. Scheitert eine Prüfung, gibt ``resolve``
  None - die Route antwortet dann immer gleich («Dieser Link ist nicht mehr gültig», kein Orakel).
  Zustände wie «abgesagt» oder «Frist vorbei» sieht nur, wer einen gültigen Link hat.
- Höchstens ``MAX_ACTIVE_LINKS`` aktive Links je Person und Termin (ältere werden widerrufen).

Schnittstelle für D2/D3: nur ``mail_links(db, event, participant_id, base_url)``.
"""
from __future__ import annotations

import hashlib
import secrets
from dataclasses import dataclass
from datetime import UTC, datetime, time, timedelta

from sqlalchemy import delete, func, or_, select, update
from sqlalchemy.orm import Session

from app.core.tenant_scope import bind_tenant_scope
from app.models import Event, EventAttendanceReason, EventRsvpToken, Participant, Tenant
from app.services import event_attendance_service as attendance

# Gültig bis so viele Tage nach dem (letzten) Termintag (R3)
VALID_AFTER_EVENT = timedelta(days=7)
# Mehrere Mails (Einladung, Erinnerungen) bringen je einen Link; ältere bleiben gültig, damit ein Link
# aus einer früheren Mail nicht ins Leere führt - aber höchstens so viele je Person und Termin.
MAX_ACTIVE_LINKS = 5
# Widerrufene bzw. abgelaufene Links werden so lange danach gelöscht (Job event_attendance_sync)
CLEANUP_AFTER = timedelta(days=30)
TOKEN_MAX_LENGTH = 200
PAGE_PATH = "/termin"


def hash_token(token: str) -> str:
    return hashlib.sha256(token.encode("utf-8")).hexdigest()


def _now() -> datetime:
    return datetime.now(UTC)


def expires_at(event: Event) -> datetime:
    """Ablauf des Links: Ende des (letzten) Termintags plus 7 Tage (R3), Ortszeit."""
    last_day = event.event_end_date if event.event_end_date and event.event_end_date >= event.event_date else event.event_date
    return datetime.combine(last_day, time(23, 59, 59), tzinfo=attendance.TZ) + VALID_AFTER_EVENT


def event_linkable(event: Event) -> bool:
    """Klassifizierung (Kanal share, K4/K6): nur Termine bis «intern» - vertrauliche nie (Entscheid 10.12.)."""
    from app.services import content_access

    return content_access.Clearance.share(event.tenant_id).can_see_object(event)


def link_available(event: Event) -> bool:
    """Darf es für diesen Termin überhaupt Links geben (Schalter, Anwesenheit, Stufe)?"""
    return bool(event.rsvp_link_enabled) and bool(event.attendance_enabled) and event_linkable(event)


def can_respond(event: Event, now: datetime | None = None) -> bool:
    """Antwort über den Link möglich: offen, nicht abgesagt, vor Beginn und vor dem Anmeldeschluss (R3)."""
    now = now or _now()
    return (
        not event.is_cancelled and event.attendance_closed_at is None
        and now < attendance.starts_at(event) and not attendance.registration_closed(event, now)
    )


def _invited(db: Session, event: Event, participant_id: int) -> bool:
    view = attendance.own_view(db, event, participant_id)
    return view is not None and not view.no_longer_invited


def _person_ok(db: Session, event: Event, participant_id: int) -> Participant | None:
    person = db.get(Participant, participant_id)
    if person is None or person.tenant_id != event.tenant_id or not person.is_active:
        return None
    return person


def issue(db: Session, event: Event, participant_id: int) -> str | None:
    """Neuer persönlicher Link (ohne Commit); None, wenn der Termin keinen Link vorsieht oder die Person
    nicht (mehr) eingeladen ist."""
    now = _now()
    if not link_available(event) or not can_respond(event, now):
        return None
    if _person_ok(db, event, participant_id) is None or not _invited(db, event, participant_id):
        return None
    from app.services.tenant_deletion_service import tenant_locked

    if tenant_locked(db, event.tenant_id):
        return None
    token = secrets.token_urlsafe(32)
    db.add(EventRsvpToken(
        tenant_id=event.tenant_id, event_id=event.id, participant_id=participant_id, token_hash=hash_token(token),
        created_at=now, expires_at=max(expires_at(event), now + timedelta(minutes=1)),
    ))
    db.flush()
    active = db.scalars(
        select(EventRsvpToken).where(
            EventRsvpToken.tenant_id == event.tenant_id, EventRsvpToken.event_id == event.id,
            EventRsvpToken.participant_id == participant_id, EventRsvpToken.revoked_at.is_(None), EventRsvpToken.expires_at > now,
        ).order_by(EventRsvpToken.created_at.desc(), EventRsvpToken.id.desc())
    ).all()
    for old in active[MAX_ACTIVE_LINKS:]:
        old.revoked_at = now
    return token


def mail_links(db: Session, event: Event, participant_id: int, base_url: str | None) -> dict[str, str] | None:
    """Knöpfe für Erinnerung/Einladung (D2/D3): ``{"yes": url, "no": url}`` oder None.

    Prüft Schalter, Stufe, Frist und Einladung selbst und legt dafür einen Link an (ohne Commit - der
    Versand committet). Beide Knöpfe tragen denselben Link; die Antwort ist nur vorgewählt."""
    if not base_url:
        return None
    token = issue(db, event, participant_id)
    if token is None:
        return None
    base = f"{base_url.rstrip('/')}{PAGE_PATH}#token={token}"
    return {"yes": f"{base}&answer=yes", "no": f"{base}&answer=no"}


@dataclass
class Access:
    token: EventRsvpToken
    event: Event
    person: Participant
    tenant_name: str


def resolve(db: Session, token: str, *, touch: bool = True) -> Access | None:
    """Gültiger Link oder None - ohne zu verraten, woran es scheitert.

    Die Suche nach dem Hash läuft im Systemkontext der Route; ein gültiger Link bindet danach den
    Mandanten des Links (RLS), alle weiteren Abfragen laufen nur noch dort."""
    if not token or len(token) > TOKEN_MAX_LENGTH:
        return None
    row = db.scalar(select(EventRsvpToken).where(EventRsvpToken.token_hash == hash_token(token)))
    now = _now()
    if row is None or row.revoked_at is not None or row.expires_at <= now:
        return None
    from app.services.tenant_deletion_service import tenant_locked

    if tenant_locked(db, row.tenant_id):
        return None
    bind_tenant_scope(db, row.tenant_id)
    access = _resolve_bound(db, row, now, touch=touch)
    if access is None:
        bind_tenant_scope(db, None)
    return access


def _resolve_bound(db: Session, row: EventRsvpToken, now: datetime, *, touch: bool) -> Access | None:
    event = db.scalar(select(Event).where(Event.id == row.event_id, Event.tenant_id == row.tenant_id))
    if event is None or now > expires_at(event):
        return None
    if not link_available(event):
        # Gesperrt (Anwesenheit/Schalter aus, Stufe über «intern»): endgültig widerrufen, damit der Link
        # nach dem Zurückstellen nicht wieder auflebt (Security-Review D1)
        row.revoked_at = now
        db.commit()
        return None
    person = _person_ok(db, event, row.participant_id)
    if person is None or not _invited(db, event, row.participant_id):
        return None
    if touch:
        row.last_used_at = now
        db.commit()
    tenant_name = db.scalar(select(Tenant.name).where(Tenant.id == row.tenant_id)) or ""
    return Access(token=row, event=event, person=person, tenant_name=tenant_name)


def state_of(event: Event, now: datetime | None = None) -> str:
    """Zustand für die Seite (nur nach gültigem Link): open · cancelled · started · deadline · closed."""
    now = now or _now()
    if event.is_cancelled:
        return "cancelled"
    if event.attendance_closed_at is not None:
        return "closed"
    if now >= attendance.starts_at(event):
        return "started"
    if attendance.registration_closed(event, now):
        return "deadline"
    return "open"


class AnswerRejected(Exception):
    """Antwort nicht (mehr) möglich; ``code`` ist der Zustand aus ``state_of``."""

    def __init__(self, code: str) -> None:
        super().__init__(code)
        self.code = code


def answer(db: Session, access: Access, rsvp: str, reason_category: str | None) -> None:
    """Zu- oder Absage über den Link (R2: Grund nur aus der Auswahl, keine freie Notiz). Eine früher in
    der App erfasste Notiz bleibt bei einer erneuten Absage erhalten. Committet selbst."""
    from app.services.audit_service import AuditService

    if rsvp not in attendance.RSVPS:
        raise ValueError(rsvp)
    event = attendance.lock_event(db, access.event)
    now = _now()
    # Nach der Sperre alles neu prüfen (Security-Review D1): ein gleichzeitiges «Links zurückziehen»
    # oder Ausschalten hält dieselbe Sperre - eine wartende Antwort darf danach nicht mehr schreiben.
    token = db.scalar(
        select(EventRsvpToken).where(EventRsvpToken.id == access.token.id).with_for_update().execution_options(populate_existing=True)
    )
    person = db.get(Participant, access.person.id, populate_existing=True)
    if (
        token is None or token.revoked_at is not None or token.expires_at <= now or now > expires_at(event)
        or not link_available(event) or person is None or not person.is_active
    ):
        raise AnswerRejected("invalid")
    state = state_of(event, now)
    if state != "open":
        raise AnswerRejected(state)
    attendance.sync_rows(db, event)
    row = attendance.own_row(db, event, access.person.id)
    if row is None or row.no_longer_invited:
        raise AnswerRejected("invalid")
    category = reason_category if rsvp == "declined" and reason_category in attendance.REASON_CATEGORIES else None
    note = None
    if rsvp == "declined" and row.rsvp == "declined":
        reason = db.get(EventAttendanceReason, row.id)
        note = reason.note if reason is not None else None
    attendance.set_rsvp(db, event, row, rsvp, actor_id=access.person.id, channel="link", reason_category=category, reason_note=note)
    from app.services.protocol_service import ProtocolService

    for protocol in attendance.event_protocols(db, event):
        if protocol.status != "abgeschlossen":
            ProtocolService().refresh_membership_blocks(db, protocol.id, commit=False, persist_attendance=True)
    # Ohne Grund (Gesundheitsdaten gehören nicht ins Aktivitätsprotokoll)
    AuditService().log(
        db, action="event.rsvp_link_answered", tenant_id=event.tenant_id, actor_user_id=access.person.id,
        entity_type="event", entity_id=event.id, details={"rsvp": rsvp, "channel": "link"}, commit=False,
    )
    db.commit()


def own_answer(db: Session, access: Access) -> tuple[str | None, bool, str | None]:
    """Eigene Rückmeldung (Antwort, verspätet, Grund-Kategorie) - ohne zu schreiben."""
    view = attendance.own_view(db, access.event, access.person.id)
    if view is None or view.rsvp is None:
        return None, False, None
    category = None
    if view.rsvp == "declined" and view.id is not None:
        reason = db.get(EventAttendanceReason, view.id)
        category = reason.category if reason is not None else None
    return view.rsvp, bool(view.rsvp_late), category


# ── Verwaltung (Termin-Dialog, Zugangslinks) ─────────────────────────────────────────


def _active_clause(now: datetime):
    return (EventRsvpToken.revoked_at.is_(None)) & (EventRsvpToken.expires_at > now)


def active_count(db: Session, event: Event) -> int:
    return int(db.scalar(
        select(func.count(EventRsvpToken.id)).where(
            EventRsvpToken.tenant_id == event.tenant_id, EventRsvpToken.event_id == event.id, _active_clause(_now()),
        )
    ) or 0)


def revoke_for_event(db: Session, event: Event) -> int:
    """«Links zurückziehen»: alle aktiven Links des Termins widerrufen (ohne Commit)."""
    now = _now()
    return int(db.execute(
        update(EventRsvpToken).where(
            EventRsvpToken.tenant_id == event.tenant_id, EventRsvpToken.event_id == event.id, _active_clause(now),
        ).values(revoked_at=now)
    ).rowcount or 0)


def on_event_rescheduled(db: Session, event: Event) -> None:
    """Termin verschoben: der Ablauf aktiver Links folgt dem neuen Datum (ohne Commit). Abgelaufene
    bleiben abgelaufen (Security-Review D1: kein Wiederbeleben)."""
    now = _now()
    db.execute(
        update(EventRsvpToken).where(
            EventRsvpToken.tenant_id == event.tenant_id, EventRsvpToken.event_id == event.id, _active_clause(now),
        ).values(expires_at=max(expires_at(event), now + timedelta(minutes=1)))
    )


def revoke_unlinkable(db: Session, *, now: datetime | None = None) -> int:
    """Links von Terminen, die keine Links mehr erlauben (Anwesenheit aus, Schalter aus, Stufe über
    «intern»), endgültig widerrufen - sonst lebten sie nach dem Zurückstellen wieder auf
    (Security-Review D1). ``resolve`` lehnt sie bis dahin ohnehin ab. Ohne Commit."""
    from app.services import content_access

    now = now or _now()
    blocked = select(Event.id).where(
        or_(
            Event.attendance_enabled.is_(False), Event.rsvp_link_enabled.is_(False),
            content_access.effective_level_expr(Event) > content_access.INTERNAL,
        )
    )
    return int(db.execute(
        update(EventRsvpToken).where(_active_clause(now), EventRsvpToken.event_id.in_(blocked)).values(revoked_at=now)
    ).rowcount or 0)


def cleanup(db: Session, *, now: datetime | None = None) -> int:
    """Im Job event_attendance_sync: Links gesperrter Termine widerrufen, widerrufene bzw. abgelaufene
    Links 30 Tage danach löschen. Committet."""
    revoke_unlinkable(db, now=now)
    limit = (now or _now()) - CLEANUP_AFTER
    deleted = db.execute(
        delete(EventRsvpToken).where(or_(EventRsvpToken.expires_at < limit, EventRsvpToken.revoked_at < limit))
    ).rowcount or 0
    db.commit()
    return int(deleted)
