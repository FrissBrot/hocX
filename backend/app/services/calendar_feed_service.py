"""Kalender-Abos ("Verknuepfungen"): abonnierbare iCal-Feeds, ueber die Apple Kalender und
Google Kalender die Termine bzw. Todos eines Benutzers nur lesend anzeigen.

Der Token in der Feed-URL ist die Authentifizierung (wie bei share_link_service.py), wird aber
nur als SHA-256-Hash (Nachschlagen) und Fernet-verschluesselt (erneutes Anzeigen in den
Einstellungen) gespeichert. Bei jedem Abruf wird der Benutzer frisch aufgeloest - deaktivierte
Konten, "ueberall abmelden" und Rollen-/Zugriffsaenderungen wirken sofort auf den Feed, und Todos
laufen durch dieselben Listing-Helfer wie GET /todos (eingeschraenkte Leser sehen also auch im
Kalender nur, was sie in hocX sehen).

Tag-Filter (1.9): ``filter_tags`` leer = alles; sonst erscheint ein Eintrag, wenn er mindestens
einen der Tags traegt (Termine: ``event.tag``, das Feld, das die Termin-Oberflaeche als «Tag»
zeigt; Pendenzen: ``protocol_todo.tags``). Vergleich ohne Gross-/Kleinschreibung. Aenderungen am
Filter behalten die URL. Info-Termine «Ferien & Feiertage» (``include_holidays``) erscheinen
unabhaengig vom Tag-Filter, sie tragen keine Vereins-Tags.

Alle Eintraege sind ganztaegig: Termine haben in hocX nur ein Datum, Todos ein Faelligkeitsdatum.
Ein eigener, kleiner Serializer statt einer iCal-Bibliothek - es werden nur VEVENTs mit
DATE-Werten erzeugt; Escaping und Zeilenfaltung folgen RFC 5545 (Abschnitte 3.1 und 3.3.11)."""

from __future__ import annotations

import hashlib
import secrets
from dataclasses import dataclass
from datetime import UTC, date, datetime, time, timedelta
from zoneinfo import ZoneInfo

from sqlalchemy import exists, or_, select
from sqlalchemy.dialects.postgresql import insert as pg_insert
from sqlalchemy.orm import Session

from app.core.secret_crypto import decrypt_secret, encrypt_secret
from app.core.permissions import P
from app.core.security import CurrentUser, build_current_user
from app.core.tenant_scope import bind_tenant_scope
from app.models.entities import AppUser, CalendarFeed, Event, Protocol
from app.services.event_visibility import event_feed_scope, event_read_scope
from app.repositories.event_repository import visible_event_condition
from app.schemas.protocol import TodoListItem
from app.services import erasure_journal
from app.services.access_service import AccessService
from app.services.event_categories import HOLIDAY_CATEGORY_ID
from app.services.protocol_todo_service import ProtocolTodoService

KINDS = ("events", "todos")
TODO_SCOPES = ("mine", "all")
# Beide Abos mit meetings.read - dieselbe Berechtigung wie GET /events und GET /todos, ein Abo öffnet
# also keinen neuen Zugang (E-11: Termine vorher nur für writer/admin, obwohl alle sie lesen durften).
_REQUIRED_PERMISSION = {
    "events": P.MEETINGS_READ,
    "todos": P.MEETINGS_READ,
}


def can_subscribe(user: CurrentUser, kind: str) -> bool:
    permission = _REQUIRED_PERMISSION.get(kind)
    return permission is not None and user.can(permission)

# 24 Bytes = 192 Bit Entropie, gleiches Mass wie share_link_service.generate_token().
_TOKEN_BYTES = 24
# Zeitfenster des Feeds: haelt die Datei klein (Kalender-Apps laden sie bei jedem Abruf ganz),
# deckt aber den ueblichen Blick zurueck und die Jahresplanung ab.
WINDOW_PAST_DAYS = 180
WINDOW_FUTURE_DAYS = 730
# Termine mit Uhrzeit (z. B. Sitzungen) haben kein Ende - angenommene Dauer im Kalender.
TIMED_EVENT_DURATION = timedelta(hours=1)
_LOCAL_TZ = ZoneInfo("Europe/Zurich")
# Obergrenze fuer die Todo-Abfrage - die Listing-Helfer paginieren, ein Feed will alles im Fenster.
_TODO_LIMIT = 5000
# last_accessed_at nur so oft schreiben - Kalender-Apps fragen teils minuetlich.
_ACCESS_WRITE_INTERVAL = timedelta(minutes=10)
_COMPLETED_TODO_CODES = frozenset({"done"})
_SKIPPED_TODO_CODES = frozenset({"cancelled"})

_todo_service = ProtocolTodoService()
_access_service = AccessService()


class CalendarFeedError(ValueError):
    """Erwartete Validierungsfehler (unbekannte Art/Option) - die Route macht daraus einen 422."""


@dataclass(frozen=True)
class FeedSettings:
    calendar_name: str
    todo_scope: str = "mine"
    include_completed: bool = False
    hide_details: bool = False
    filter_tags: tuple[str, ...] = ()
    # Info-Termine «Ferien & Feiertage» (services/event_categories.py) mitliefern
    include_holidays: bool = False


# Obergrenzen des Tag-Filters (auch CHECK in Migration 0350)
MAX_FILTER_TAGS = 20
MAX_TAG_LENGTH = 80


def normalize_tags(tags) -> tuple[str, ...]:
    """Getrimmt, Leerraum zusammengefasst, ohne Dubletten (Gross-/Kleinschreibung egal), in der
    Reihenfolge der Eingabe. CalendarFeedError bei zu vielen oder zu langen Tags."""
    seen: dict[str, str] = {}
    for raw in tags or ():
        value = " ".join(str(raw).split())
        if not value:
            continue
        if len(value) > MAX_TAG_LENGTH:
            raise CalendarFeedError(f"Ein Tag darf höchstens {MAX_TAG_LENGTH} Zeichen lang sein")
        seen.setdefault(value.casefold(), value)
    if len(seen) > MAX_FILTER_TAGS:
        raise CalendarFeedError(f"Höchstens {MAX_FILTER_TAGS} Tags im Filter")
    return tuple(seen.values())


def matches_tags(item_tags, filter_tags) -> bool:
    """«Mindestens einer der Tags»; ohne Filter passt alles."""
    if not filter_tags:
        return True
    wanted = {tag.casefold() for tag in filter_tags}
    return any(" ".join(str(tag).split()).casefold() in wanted for tag in item_tags or () if tag)


def generate_token() -> str:
    return secrets.token_urlsafe(_TOKEN_BYTES)


def hash_token(token: str) -> str:
    return hashlib.sha256(token.encode()).hexdigest()


def token_of(feed: CalendarFeed) -> str:
    return decrypt_secret(feed.token_encrypted)


def feed_path(feed: CalendarFeed) -> str:
    return f"/api/public/calendar/{token_of(feed)}.ics"


def _validate(kind: str, settings: FeedSettings) -> FeedSettings:
    if kind not in KINDS:
        raise CalendarFeedError("Unbekannte Kalenderart")
    if settings.todo_scope not in TODO_SCOPES:
        raise CalendarFeedError("Unbekannter Todo-Umfang")
    name = " ".join(settings.calendar_name.split())
    if not name or len(name) > 120:
        raise CalendarFeedError("Kalendername muss zwischen 1 und 120 Zeichen lang sein")
    return FeedSettings(
        calendar_name=name,
        todo_scope=settings.todo_scope,
        include_completed=settings.include_completed,
        hide_details=settings.hide_details,
        filter_tags=normalize_tags(settings.filter_tags),
        include_holidays=settings.include_holidays,
    )


def list_for_user(db: Session, user_id: int) -> list[CalendarFeed]:
    return list(db.scalars(select(CalendarFeed).where(CalendarFeed.user_id == user_id).order_by(CalendarFeed.kind)).all())


def get_for_user(db: Session, user_id: int, kind: str) -> CalendarFeed | None:
    return db.scalar(select(CalendarFeed).where(CalendarFeed.user_id == user_id, CalendarFeed.kind == kind))


def _assign_new_token(feed: CalendarFeed) -> None:
    token = generate_token()
    feed.token_hash = hash_token(token)
    feed.token_encrypted = encrypt_secret(token)
    feed.token_created_at = datetime.now(UTC)
    feed.last_accessed_at = None


def upsert(db: Session, *, user: CurrentUser, kind: str, settings: FeedSettings) -> tuple[CalendarFeed, bool]:
    """Legt den Feed dieser Art an oder aktualisiert seine Optionen - die URL bleibt dabei gleich,
    damit bestehende Abos weiterlaufen. Gibt (feed, created) zurueck."""
    settings = _validate(kind, settings)
    feed = get_for_user(db, user.user_id, kind)
    created = feed is None
    if feed is None:
        # Zwei gleichzeitige erste Anfragen (Doppelklick, zwei Tabs) legten sonst beide an; die
        # zweite scheiterte an uq_calendar_feed_user_kind (500). ON CONFLICT: die zweite wartet
        # auf die erste und übernimmt deren Feed (gleiche URL, Optionen dieser Anfrage).
        draft = CalendarFeed()
        _assign_new_token(draft)
        inserted_id = db.scalar(
            pg_insert(CalendarFeed)
            .values(
                tenant_id=user.current_tenant_id,
                user_id=user.user_id,
                kind=kind,
                calendar_name=settings.calendar_name,
                todo_scope=settings.todo_scope,
                include_completed=settings.include_completed,
                hide_details=settings.hide_details,
                filter_tags=list(settings.filter_tags),
                include_holidays=settings.include_holidays,
                token_hash=draft.token_hash,
                token_encrypted=draft.token_encrypted,
                token_created_at=draft.token_created_at,
            )
            .on_conflict_do_nothing(constraint="uq_calendar_feed_user_kind")
            .returning(CalendarFeed.id)
        )
        created = inserted_id is not None
        feed = get_for_user(db, user.user_id, kind)
        if feed is None:
            raise RuntimeError("Kalender-Abo konnte nicht angelegt werden")
    feed.calendar_name = settings.calendar_name
    feed.todo_scope = settings.todo_scope
    feed.include_completed = settings.include_completed
    feed.hide_details = settings.hide_details
    feed.filter_tags = list(settings.filter_tags)
    feed.include_holidays = settings.include_holidays
    feed.updated_at = datetime.now(UTC)
    db.commit()
    db.refresh(feed)
    return feed, created


def regenerate_token(db: Session, feed: CalendarFeed) -> CalendarFeed:
    """Neue URL - die alte ist ab sofort ungültig (bestehende Abos müssen neu eingerichtet werden).
    Im Löschjournal (Art ``calendar_feed_token``): ein Restore bringt die alte URL nicht zurück."""
    erasure_journal.record(db, "calendar_feed_token", feed.public_id, tenant_id=feed.tenant_id)
    _assign_new_token(feed)
    feed.updated_at = datetime.now(UTC)
    db.commit()
    db.refresh(feed)
    return feed


def delete(db: Session, feed: CalendarFeed) -> None:
    """Abo löschen; im Löschjournal, damit ein Restore die alte URL nicht wieder gültig macht."""
    erasure_journal.record(db, "calendar_feed", feed.public_id, tenant_id=feed.tenant_id)
    db.delete(feed)
    db.commit()


def rotate_token_replayed(db: Session, feed: CalendarFeed) -> None:
    """Nachspielen einer neuen Abo-URL nach einem Restore (ohne neuen Journal-Eintrag): die URL
    aus dem Sicherungsstand gilt nicht mehr, die neue zeigt die Einstellungsseite."""
    _assign_new_token(feed)
    feed.updated_at = datetime.now(UTC)
    db.commit()


def delete_replayed(db: Session, feed: CalendarFeed) -> None:
    db.delete(feed)
    db.commit()


def is_token_valid_for(feed: CalendarFeed, app_user: AppUser) -> bool:
    """False, wenn der Benutzer sich nach Ausstellung der URL "ueberall abgemeldet" hat (bzw. das
    Passwort geaendert wurde) - die Einstellungsseite zeigt den Feed dann als ungueltig an.
    Ebenso wie validate_session_token: Login entzogen oder ausgetreten (has_left - ein Austritt mit
    Datum in der Zukunft widerruft keine Sitzungen, greift also erst ueber diese Pruefung)."""
    if not app_user.login_enabled or app_user.has_left:
        return False
    revoked_at = app_user.session_revoke_at
    return revoked_at is None or feed.token_created_at >= revoked_at


def resolve(db: Session, token: str) -> tuple[CalendarFeed, CurrentUser] | None:
    """Feed + frisch aufgebauter CurrentUser des Besitzers, oder None - fuer jeden Grund
    (unbekannt, Konto inaktiv, Mandant gewechselt, Sitzungen widerrufen, Rolle ohne Lesezugriff)
    gleich, damit ein Ratender nichts daraus lernt."""
    if not token or len(token) > 128:
        return None
    feed = db.scalar(select(CalendarFeed).where(CalendarFeed.token_hash == hash_token(token)))
    if feed is None:
        return None
    app_user = db.get(AppUser, feed.user_id)
    if app_user is None or not app_user.is_active or app_user.tenant_id != feed.tenant_id:
        return None
    from app.services.tenant_deletion_service import tenant_locked

    if tenant_locked(db, feed.tenant_id):  # zur Löschung vorgemerkt (1.13): wie unbekannt
        return None
    if not is_token_valid_for(feed, app_user):
        return None
    user = build_current_user(db, app_user)
    if not can_subscribe(user, feed.kind):
        return None
    from app.core.mfa_policy import channel_blocked

    if channel_blocked(db, user, app_user):  # F-348 (1.15): MFA-Frist um bzw. Passkey fällig - wie ungültig
        return None
    # Wie get_optional_current_user: ab hier sieht der Abruf per Row-Level-Security nur noch
    # Daten dieses Mandanten (öffentliche Routen laufen sonst unbeschränkt).
    bind_tenant_scope(db, user.current_tenant_id)
    return feed, user


def touch(db: Session, feed: CalendarFeed, *, now: datetime | None = None) -> None:
    now = now or datetime.now(UTC)
    if feed.last_accessed_at is not None and now - feed.last_accessed_at < _ACCESS_WRITE_INTERVAL:
        return
    feed.last_accessed_at = now
    db.commit()


# --- iCal-Ausgabe -----------------------------------------------------------------------------


_LINE_BREAKING = frozenset("\x7f\u0085\u2028\u2029")


def _escape(value: str) -> str:
    """TEXT-Wert nach RFC 5545 3.3.11; uebrige Steuerzeichen fliegen raus (sie sind in iCal
    nicht erlaubt und brechen sonst einzelne Clients). Dazu DEL und die Unicode-Zeilentrenner
    U+0085/U+2028/U+2029: Parser mit ``splitlines()`` (z. B. Python ``icalendar``) beginnen dort
    eine neue Zeile - ein Termintext könnte so eigene Eigenschaften einschleusen."""
    value = value.replace("\r\n", "\n").replace("\r", "\n")
    value = "".join(ch for ch in value if ch == "\n" or ch == "\t" or (ord(ch) >= 0x20 and ch not in _LINE_BREAKING))
    return value.replace("\\", "\\\\").replace(";", "\\;").replace(",", "\\,").replace("\n", "\\n")


def _fold(line: str) -> str:
    """Zeilen hoechstens 75 Oktette, Fortsetzung mit CRLF + Leerzeichen (RFC 5545 3.1) - nach
    Bytes gezaehlt, ohne ein UTF-8-Zeichen zu zerteilen."""
    parts: list[str] = []
    current = ""
    current_len = 0
    limit = 75
    for ch in line:
        ch_len = len(ch.encode())
        if current_len + ch_len > limit:
            parts.append(current)
            current = ""
            current_len = 0
            limit = 74  # Folgezeilen beginnen mit einem Leerzeichen
        current += ch
        current_len += ch_len
    parts.append(current)
    return "\r\n ".join(parts)


def _date(value: date) -> str:
    return value.strftime("%Y%m%d")


def _timestamp(value: datetime) -> str:
    if value.tzinfo is None:
        value = value.replace(tzinfo=UTC)
    return value.astimezone(UTC).strftime("%Y%m%dT%H%M%SZ")


@dataclass(frozen=True)
class _Entry:
    uid: str
    start: date
    end_inclusive: date
    summary: str
    updated_at: datetime
    description: str | None = None
    location: str | None = None
    cancelled: bool = False
    transparent: bool = False
    # Uhrzeit in Schweizer Zeit (nur eintägige Termine); None = ganztägig.
    start_time: time | None = None
    # Endzeit am selben Tag; fehlt sie (oder liegt sie nicht nach dem Beginn), gilt TIMED_EVENT_DURATION.
    end_time: time | None = None


# Öffentlicher Name für services/caldav (Sammlung «Termine»)
EventEntry = _Entry


def vevent_lines(entry: _Entry, *, url: str | None = None) -> list[str]:
    """Ein VEVENT (ungefaltete Zeilen) - gemeinsam für das Kalender-Abo und die CalDAV-Sammlung
    «Termine» (services/caldav), damit beide dieselben Termine gleich darstellen."""
    modified = _timestamp(entry.updated_at)
    lines = [
        "BEGIN:VEVENT",
        f"UID:{entry.uid}",
        # Bewusst updated_at statt "jetzt": so ist die Ausgabe bei unveraenderten Daten
        # byte-gleich und der ETag-Abgleich (304) der Route greift.
        f"DTSTAMP:{modified}",
        f"LAST-MODIFIED:{modified}",
    ]
    if entry.start_time is not None and entry.end_inclusive == entry.start:
        # Mit Uhrzeit: in UTC ausgeben (Suffix Z), dann braucht es keinen VTIMEZONE-Block.
        start_utc = datetime.combine(entry.start, entry.start_time, tzinfo=_LOCAL_TZ).astimezone(UTC)
        if entry.end_time is not None and entry.end_time > entry.start_time:
            end_utc = datetime.combine(entry.start, entry.end_time, tzinfo=_LOCAL_TZ).astimezone(UTC)
        else:
            end_utc = start_utc + TIMED_EVENT_DURATION
        lines += [
            f"DTSTART:{start_utc.strftime('%Y%m%dT%H%M%SZ')}",
            f"DTEND:{end_utc.strftime('%Y%m%dT%H%M%SZ')}",
        ]
    else:
        lines += [
            f"DTSTART;VALUE=DATE:{_date(entry.start)}",
            # DTEND ist bei Ganztagesterminen exklusiv - der Tag nach dem letzten Tag.
            f"DTEND;VALUE=DATE:{_date(entry.end_inclusive + timedelta(days=1))}",
        ]
    lines.append(f"SUMMARY:{_escape(entry.summary)}")
    if entry.description:
        lines.append(f"DESCRIPTION:{_escape(entry.description)}")
    if entry.location:
        lines.append(f"LOCATION:{_escape(entry.location)}")
    lines.append(f"STATUS:{'CANCELLED' if entry.cancelled else 'CONFIRMED'}")
    lines.append(f"TRANSP:{'TRANSPARENT' if entry.transparent else 'OPAQUE'}")
    if url:
        lines.append(f"URL;VALUE=URI:{url}")
    lines.append("END:VEVENT")
    return lines


def _render_calendar(name: str, entries: list[_Entry]) -> str:
    lines = [
        "BEGIN:VCALENDAR",
        "VERSION:2.0",
        "PRODID:-//hocX//Kalender-Abo//DE",
        "CALSCALE:GREGORIAN",
        "METHOD:PUBLISH",
        f"X-WR-CALNAME:{_escape(name)}",
        # Wunsch an die Clients, stuendlich neu zu laden (Apple beachtet es, Google entscheidet selbst).
        "REFRESH-INTERVAL;VALUE=DURATION:PT1H",
        "X-PUBLISHED-TTL:PT1H",
    ]
    for entry in entries:
        lines += vevent_lines(entry)
    lines.append("END:VCALENDAR")
    return "".join(_fold(line) + "\r\n" for line in lines)


def _event_entries(db: Session, feed: CalendarFeed, user: CurrentUser, *, today: date) -> list[_Entry]:
    return event_entries(
        db, user, filter_tags=feed.filter_tags, include_holidays=feed.include_holidays, hide_details=feed.hide_details, today=today,
    )


def local_today(now: datetime | None = None) -> date:
    """Fachliches «heute» in Schweizer Zeit (Fenstergrenzen, überfällige Pendenzen)."""
    now = now or datetime.now(UTC)
    return (now if now.tzinfo else now.replace(tzinfo=UTC)).astimezone(_LOCAL_TZ).date()


def event_entries(
    db: Session, user: CurrentUser, *, filter_tags, include_holidays: bool, hide_details: bool, today: date, max_rows: int | None = None,
) -> list[_Entry]:
    """Termine, die die Person sieht (wie GET /events: ganzer Mandant mit ``meetings.read``), im
    Zeitfenster des Abos und nach Tag-Filter bzw. «Ferien & Feiertage». Gemeinsam für das
    Kalender-Abo und die CalDAV-Sammlung «Termine» (services/caldav/connections.py).
    Klassifizierung (K6, ``event_visibility.event_feed_scope``): vertrauliche Termine, die die Person
    in der App öffnen kann, erscheinen als neutraler Block «Vertraulich – in hocX öffnen» -
    unabhängig von ``hide_details`` (auch in CalDAV, das sonst Details zeigt).
    ``max_rows`` begrenzt die Abfrage (CalDAV ruft oft ab); None = ganzes Fenster wie bisher."""
    window_start = today - timedelta(days=WINDOW_PAST_DAYS)
    window_end = today + timedelta(days=WINDOW_FUTURE_DAYS)
    scope = event_feed_scope(user)
    # Gleiche Sichtbarkeit wie EventRepository.list: automatisch erzeugte Sitzungs-Platzhalter erst,
    # wenn tatsaechlich ein Protokoll daran haengt.
    events = db.scalars(
        select(Event)
        .where(
            Event.tenant_id == user.current_tenant_id,
            # Klassifizierung (K6, F2 = C): Termine, die die Person in der App öffnen kann; über der
            # Obergrenze des Abos («intern», Kanal feed) nur als neutraler Block (unten)
            scope.clause(),
            visible_event_condition(),
            Event.event_date <= window_end,
            or_(Event.event_date >= window_start, Event.event_end_date >= window_start),
            # Info-Termine «Ferien & Feiertage» nur, wenn das Abo sie ausdrücklich einschliesst
            *(() if include_holidays else (Event.event_category_id != HOLIDAY_CATEGORY_ID,)),
        )
        .order_by(Event.event_date, Event.id)
        .limit(max_rows)
    ).all()
    entries = []
    for event in events:
        # Der Tag-Filter gilt für Vereinstermine; Info-Termine «Ferien & Feiertage» tragen keine Tags
        # und kommen mit, sobald das Abo sie ausdrücklich einschliesst (include_holidays).
        if event.event_category_id != HOLIDAY_CATEGORY_ID and not matches_tags(
            [event.tag] if event.tag else [], filter_tags
        ):
            continue
        end = event.event_end_date if event.event_end_date and event.event_end_date >= event.event_date else event.event_date
        # DTEND ist exklusiv (+1 Tag): ein Enddatum am Kalenderende (Altdaten, z. B. 9999-12-31)
        # brächte sonst den ganzen Feed mit OverflowError zum Absturz.
        end = min(end, date.max - timedelta(days=1))
        if scope.redacted(event):
            # Vertraulich: nur Zeit und Absage, ohne Titel, Beschreibung und Ort
            entries.append(
                _Entry(
                    uid=f"event-{event.public_id}@hocx",
                    start=event.event_date,
                    end_inclusive=end,
                    summary=confidential_summary(user),
                    updated_at=event.updated_at,
                    cancelled=event.is_cancelled,
                    start_time=event.start_time,
                    end_time=event.end_time,
                )
            )
            continue
        entries.append(
            _Entry(
                uid=f"event-{event.public_id}@hocx",
                start=event.event_date,
                end_inclusive=end,
                summary=event.title,
                updated_at=event.updated_at,
                description=None if hide_details else (event.description or None),
                location=None if hide_details else (event.location or None),
                cancelled=event.is_cancelled,
                start_time=event.start_time,
                end_time=event.end_time,
            )
        )
    return entries


def _visible_todos(db: Session, feed: CalendarFeed, user: CurrentUser) -> list[TodoListItem]:
    return [todo for todo in visible_todos(db, user, feed.todo_scope) if matches_tags(todo.tags, feed.filter_tags)]


def visible_todos(db: Session, user: CurrentUser, todo_scope: str) -> list[TodoListItem]:
    """Dieselben Listing-Helfer und dieselbe Sichtbarkeit wie GET /todos bzw. /todos/my
    (AccessService.todo_read_scope, 1.14; auch fuer die CalDAV-Listen, services/caldav). Der Feed
    laeuft mit den aktuellen Rechten des Kontos - nie mit dem Stand beim Anlegen.
    Sammelpendenz: je Person ein Eintrag (die Kinder); die Eltern-Pendenz ohne eigene Person und
    ohne eigenen Status zum Abhaken entfaellt (wie Statistik und Exporte)."""
    tenant_id = user.current_tenant_id
    scope = _access_service.todo_read_scope(db, user)
    if todo_scope == "mine":
        todos = _todo_service.list_todos_for_user(db, tenant_id, user.user_id, limit=_TODO_LIMIT, todo_scope=scope)
    else:
        todos = _todo_service.list_todos_for_tenant(db, tenant_id, limit=_TODO_LIMIT, todo_scope=scope)
    hidden = _protocols_above_feed(db, user, {todo.protocol_id for todo in todos if todo.protocol_id is not None})
    # Pendenzen ohne Protokoll erben die Stufe ihres Abgabe-Auftrags (todo_levels): ebenfalls harte Grenze
    from app.services.notification_classification import todo_levels

    max_level = feed_clearance(user).max_level
    levels = todo_levels(db, tenant_id, [todo.id for todo in todos if todo.protocol_id is None], column="public_id")
    return [
        todo for todo in todos
        if todo.completion_mode != "individual" and todo.protocol_id not in hidden and levels.get(str(todo.id), 0) <= max_level
    ]


def confidential_summary(user: CurrentUser) -> str:
    """Titel des neutralen Blocks «Vertraulich – in hocX öffnen» in der Sprache der Person
    (frontend/messages/<locale>/documentPdf/calendar.json, ins Backend kopiert)."""
    from app.documents.strings import text

    return text(getattr(user, "preferred_language", None), "calendar.confidentialSummary")


def feed_clearance(user: CurrentUser):
    """Obergrenze der Abos ohne Anmeldung (ICS, CalDAV): Kanal ``feed``, nie über der Rolle."""
    from app.services.content_access import clearance_for

    return clearance_for(user, "feed")


def _protocols_above_feed(db: Session, user: CurrentUser, protocol_ids: set) -> set:
    """public_ids der Protokolle über der Feed-Obergrenze: deren Pendenzen erben die Stufe und
    fehlen im Abo (K4, harte Grenze; unabhängig von der Leseregel der App)."""
    if not protocol_ids:
        return set()
    from app.services.content_access import effective_level_expr

    return set(db.scalars(select(Protocol.public_id).where(
        Protocol.tenant_id == user.current_tenant_id, Protocol.public_id.in_(list(protocol_ids)),
        effective_level_expr(Protocol) > feed_clearance(user).max_level,
    )))


def _todo_description(todo: TodoListItem) -> str | None:
    lines = []
    if todo.protocol_number or todo.protocol_title:
        lines.append(" · ".join(part for part in (todo.protocol_number, todo.protocol_title) if part))
    if todo.assigned_participant_name:
        lines.append(todo.assigned_participant_name)
    if todo.resolved_due_label:
        lines.append(todo.resolved_due_label)
    if todo.reference_link:
        lines.append(todo.reference_link)
    return "\n".join(lines) or None


def _todo_entries(db: Session, feed: CalendarFeed, user: CurrentUser, *, today: date) -> list[_Entry]:
    window_start = today - timedelta(days=WINDOW_PAST_DAYS)
    window_end = today + timedelta(days=WINDOW_FUTURE_DAYS)
    entries = []
    for todo in _visible_todos(db, feed, user):
        due = todo.resolved_due_date
        # Todos ohne aufloesbares Datum (z. B. "naechste Sitzung" ohne geplanten Termin) haben im
        # Kalender keinen Platz.
        if due is None or due < window_start or due > window_end:
            continue
        code = todo.todo_status_code or ""
        if code in _SKIPPED_TODO_CODES:
            continue
        completed = code in _COMPLETED_TODO_CODES
        if completed and not feed.include_completed:
            continue
        entries.append(
            _Entry(
                uid=f"todo-{todo.id}@hocx",
                start=due,
                end_inclusive=due,
                # Sprachneutrale Markierung statt uebersetztem Praefix - das Backend kennt keine UI-Texte.
                summary=f"{'✓' if completed else '☐'} {todo.task}",
                updated_at=todo.updated_at,
                description=None if feed.hide_details else _todo_description(todo),
                # Todos blockieren keine Zeit in der Verfuegbarkeitsansicht.
                transparent=True,
            )
        )
    entries.sort(key=lambda entry: (entry.start, entry.uid))
    return entries


def render(db: Session, feed: CalendarFeed, user: CurrentUser, *, now: datetime | None = None) -> str:
    now = now or datetime.now(UTC)
    # Fachliches «heute» in Schweizer Zeit (Fenstergrenzen, überfällige Pendenzen).
    today = (now if now.tzinfo else now.replace(tzinfo=UTC)).astimezone(_LOCAL_TZ).date()
    if feed.kind == "events":
        entries = _event_entries(db, feed, user, today=today)
    else:
        entries = _todo_entries(db, feed, user, today=today)
    return _render_calendar(feed.calendar_name, entries)


# --- Tag-Auswahl und Vorschau (Verwaltung) -----------------------------------------------------


def tag_options(db: Session, user: CurrentUser) -> dict[str, list[str]]:
    """Vorschläge für den Tag-Filter: Tags der Termine des Mandanten und Tags der Pendenzen, die
    die Person sieht (eingeschränkte Leser also nur aus ihren Pendenzen - kein Blick auf fremde)."""
    def _sorted(values) -> list[str]:
        seen: dict[str, str] = {}
        for raw in values:
            value = " ".join(str(raw or "").split())
            if value:
                seen.setdefault(value.casefold(), value)
        return sorted(seen.values(), key=str.casefold)[:500]

    # Nur Tags der Termine, die die Person sieht (K6)
    event_tags = db.scalars(
        select(Event.tag).where(event_read_scope(user).clause(), Event.tag.is_not(None)).distinct().limit(2000)
    ).all()
    todo_tags = [tag for todo in visible_todos(db, user, "all") for tag in (todo.tags or [])]
    return {"events": _sorted(event_tags), "todos": _sorted(todo_tags)}


def preview_count(db: Session, user: CurrentUser, kind: str, settings: FeedSettings, *, now: datetime | None = None) -> int:
    """So viele Einträge enthielte ein Abo mit diesen Optionen gerade (Vorschau «x passen»)."""
    settings = _validate(kind, settings)
    draft = CalendarFeed(
        kind=kind, calendar_name=settings.calendar_name, todo_scope=settings.todo_scope,
        include_completed=settings.include_completed, hide_details=True, filter_tags=list(settings.filter_tags),
        include_holidays=settings.include_holidays,
    )
    now = now or datetime.now(UTC)
    today = (now if now.tzinfo else now.replace(tzinfo=UTC)).astimezone(_LOCAL_TZ).date()
    entries = _event_entries(db, draft, user, today=today) if kind == "events" else _todo_entries(db, draft, user, today=today)
    return len(entries)
