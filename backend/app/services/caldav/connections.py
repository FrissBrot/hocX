"""Verbindungen «Termine und Pendenzen auf dem Gerät» (CalDAV): Verwaltung, Anmeldung, Inhalt der
Sammlungen.

Ein Gerät = ein CalDAV-Konto (1.10, Entscheid User 2026-11-30) mit bis zu zwei Sammlungen:
«Termine» (VEVENT, nur lesend, Filter wie beim Kalender-Abo) und «Pendenzen» (VTODO).

Sicherheitsmodell (Plan 2026-11-29, Entscheide User):
- Eine Verbindung je Gerät mit eigenem, zufälligem Benutzernamen und App-Passwort. Gespeichert
  wird nur der SHA-256-Hash (das Passwort hat ~124 Bit Zufall - ein langsamer Hash brächte nichts,
  kostete aber bei jedem Abruf). Das Passwort steht nie in einer URL und nie in einem Log.
- Bei jedem Abruf wird die Person frisch aufgelöst (wie calendar_feed_service.resolve): Konto aktiv,
  Login erlaubt, nicht ausgetreten, «überall abmelden» nach dem Passwort widerruft auch hier,
  ``meetings.read``. Danach ist die Session per RLS an den Mandanten gebunden.
- Die Liste enthält genau, was dieselben Listing-Helfer wie GET /todos bzw. /todos/my liefern,
  gefiltert nach Tags wie beim Kalender-Abo. Die Termine kommen aus derselben Abfrage wie das
  Kalender-Abo (calendar_feed_service.event_entries: Mandant, Zeitfenster, Tags, Feiertage).
- Schreiben (nur erledigt/wieder offen) nur, wenn Verein UND Verbindung es erlauben und die Person
  die Pendenz in hocX selbst erledigen darf (todo_status_service.may_change_status).
"""
from __future__ import annotations

import base64
import binascii
import hashlib
import hmac
import secrets
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta

from sqlalchemy import delete, select
from sqlalchemy.orm import Session

from app.core.permissions import P
from app.core.secret_crypto import decrypt_secret, encrypt_secret
from app.core.security import CurrentUser, build_current_user
from app.core.tenant_scope import bind_tenant_scope
from app.models import CalDavConnection, CalDavProfileTicket
from app.models.entities import AppUser, Tenant
from app.schemas.protocol import TodoListItem
from app.services import calendar_feed_service, erasure_journal
from app.services.caldav import ical

TODO_SCOPES = ("mine", "all")
# Sammlungen je Verbindung (Pfadsegment unter /api/caldav/calendars/<verbindung>/)
COLLECTION_TODOS = "todos"
COLLECTION_EVENTS = "events"
COLLECTIONS = (COLLECTION_EVENTS, COLLECTION_TODOS)
# Rückfall für Bestandsgeräte, die Termine später einschalten, ohne einen Namen mitzuschicken
DEFAULT_EVENT_LIST_NAME = "hocX – Termine"
# Lesbares App-Passwort (zum Abtippen auf einem zweiten Gerät): 5 Gruppen à 5 Zeichen aus 31
# eindeutigen Zeichen (ohne 0/o, 1/l/i) - ~124 Bit.
_ALPHABET = "abcdefghjkmnpqrstuvwxyz23456789"
_GROUPS = 5
_GROUP_LEN = 5
PASSWORD_MAX_LEN = 64
USERNAME_MAX_LEN = 40
PROFILE_TICKET_TTL = timedelta(minutes=10)
# Erledigte Pendenzen bleiben so lange in der Liste (Erinnerungen zeigt sie unter «Erledigte»);
# danach verschwinden sie, damit die Liste klein bleibt.
COMPLETED_VISIBLE_DAYS = 30
MAX_ITEMS = 1000
# Obergrenze der Termin-Abfrage je Abruf (vor Tag-Filter und Kürzung auf MAX_ITEMS)
MAX_EVENT_ROWS = 5000
# Historie für sync-collection: so viele letzte Stände kennt der Server
SYNC_HISTORY = 4
_ACCESS_WRITE_INTERVAL = timedelta(minutes=5)
# Für ein Konto, das es nicht gibt, trotzdem einen Hash vergleichen (gleiche Laufzeit)
_DUMMY_HASH = hashlib.sha256(b"hocx-caldav-dummy").hexdigest()


class CalDavError(ValueError):
    """Erwartete Validierungsfehler der Verwaltung (Route: 422)."""


@dataclass(frozen=True)
class ConnectionSettings:
    name: str
    list_name: str
    todo_scope: str = "mine"
    filter_tags: tuple[str, ...] = ()
    allow_complete: bool = False
    # 1.10: Sammlung «Termine» (Standard der API bleibt «nur Pendenzen», das Frontend wählt beide vor)
    include_events: bool = False
    include_todos: bool = True
    event_list_name: str | None = None
    event_filter_tags: tuple[str, ...] = ()
    include_holidays: bool = False


def _random(length: int) -> str:
    return "".join(secrets.choice(_ALPHABET) for _ in range(length))


def generate_password() -> str:
    return "-".join(_random(_GROUP_LEN) for _ in range(_GROUPS))


def generate_username() -> str:
    return f"hocx-{_random(10)}"


def hash_secret(value: str) -> str:
    return hashlib.sha256(value.encode()).hexdigest()


def _clean(value: str, *, max_len: int, what: str) -> str:
    value = " ".join(value.split())
    if not value or len(value) > max_len:
        raise CalDavError(f"{what} muss zwischen 1 und {max_len} Zeichen lang sein")
    return value


def validate(settings: ConnectionSettings) -> ConnectionSettings:
    if settings.todo_scope not in TODO_SCOPES:
        raise CalDavError("Unbekannter Umfang")
    if not settings.include_events and not settings.include_todos:
        raise CalDavError("Termine oder Pendenzen auswählen")
    try:
        tags = calendar_feed_service.normalize_tags(settings.filter_tags)
        event_tags = calendar_feed_service.normalize_tags(settings.event_filter_tags)
    except calendar_feed_service.CalendarFeedError as exc:
        raise CalDavError(str(exc)) from exc
    event_list_name = settings.event_list_name
    if event_list_name is not None or settings.include_events:
        event_list_name = _clean(event_list_name or DEFAULT_EVENT_LIST_NAME, max_len=120, what="Kalendername")
    return ConnectionSettings(
        name=_clean(settings.name, max_len=80, what="Gerätename"),
        list_name=_clean(settings.list_name, max_len=120, what="Listenname"),
        todo_scope=settings.todo_scope,
        filter_tags=tags,
        allow_complete=bool(settings.allow_complete),
        include_events=bool(settings.include_events),
        include_todos=bool(settings.include_todos),
        event_list_name=event_list_name,
        event_filter_tags=event_tags,
        include_holidays=bool(settings.include_holidays),
    )


def _apply(connection: CalDavConnection, settings: ConnectionSettings) -> None:
    connection.name = settings.name
    connection.list_name = settings.list_name
    connection.todo_scope = settings.todo_scope
    connection.filter_tags = list(settings.filter_tags)
    connection.allow_complete = settings.allow_complete
    connection.include_events = settings.include_events
    connection.include_todos = settings.include_todos
    # Name nur überschreiben, wenn einer kommt (Bestandsgerät ohne Termine behält NULL)
    if settings.event_list_name is not None:
        connection.event_list_name = settings.event_list_name
    connection.event_filter_tags = list(settings.event_filter_tags)
    connection.include_holidays = settings.include_holidays


def enabled_collections(connection: CalDavConnection) -> tuple[str, ...]:
    """Sammlungen, die das Gerät sieht (Reihenfolge: Termine, Pendenzen)."""
    return tuple(
        kind for kind, on in ((COLLECTION_EVENTS, connection.include_events), (COLLECTION_TODOS, connection.include_todos)) if on
    )


def collection_name(connection: CalDavConnection, collection: str) -> str:
    if collection == COLLECTION_EVENTS:
        return connection.event_list_name or DEFAULT_EVENT_LIST_NAME
    return connection.list_name


def account_name(tenant_name: str) -> str:
    """Name des Kontos auf dem Gerät (Profil, Home-Sammlung) - sprachneutral, die Sammlungen tragen
    die übersetzten Namen («hocX – Termine (…)», «hocX – Pendenzen (…)»)."""
    return f"hocX ({' '.join(tenant_name.split())[:100]})"


# --- Verwaltung (angemeldet, eigene Verbindungen) -----------------------------------------------


def list_for_user(db: Session, user_id: int) -> list[CalDavConnection]:
    return list(db.scalars(select(CalDavConnection).where(CalDavConnection.user_id == user_id).order_by(CalDavConnection.created_at)).all())


def get_own(db: Session, user: CurrentUser, public_id) -> CalDavConnection | None:
    """Nur eigene Verbindungen des aktuellen Mandanten; fremde und unbekannte gleich (None)."""
    return db.scalar(select(CalDavConnection).where(
        CalDavConnection.public_id == public_id,
        CalDavConnection.user_id == user.user_id,
        CalDavConnection.tenant_id == user.current_tenant_id,
    ))


MAX_CONNECTIONS_PER_USER = 10


def create(db: Session, *, user: CurrentUser, settings: ConnectionSettings) -> tuple[CalDavConnection, str, str]:
    """Neue Verbindung. Gibt (Verbindung, Passwort, Profil-Ticket) zurück - Passwort und Ticket
    gibt es nur in dieser Antwort."""
    settings = validate(settings)
    if len(list_for_user(db, user.user_id)) >= MAX_CONNECTIONS_PER_USER:
        raise CalDavError(f"Höchstens {MAX_CONNECTIONS_PER_USER} Geräte pro Person")
    password = generate_password()
    connection = CalDavConnection(
        tenant_id=user.current_tenant_id,
        user_id=user.user_id,
        username=generate_username(),
        secret_hash=hash_secret(password),
        secret_created_at=datetime.now(UTC),
    )
    _apply(connection, settings)
    db.add(connection)
    db.flush()
    ticket = issue_ticket(db, connection, password)
    db.commit()
    db.refresh(connection)
    return connection, password, ticket


def update(db: Session, connection: CalDavConnection, settings: ConnectionSettings) -> CalDavConnection:
    """Optionen ändern - Benutzername, Passwort und Adresse bleiben (Gerät läuft weiter)."""
    settings = validate(settings)
    _apply(connection, settings)
    connection.updated_at = datetime.now(UTC)
    db.commit()
    db.refresh(connection)
    return connection


def reset_password(db: Session, connection: CalDavConnection) -> tuple[str, str]:
    """Neues Passwort (das alte gilt sofort nicht mehr) + neues Profil-Ticket. Im Löschjournal
    (Art ``caldav_secret``), damit ein Restore von davor das alte Passwort nicht zurückbringt."""
    erasure_journal.record(db, "caldav_secret", connection.public_id, tenant_id=connection.tenant_id)
    password = generate_password()
    connection.secret_hash = hash_secret(password)
    connection.secret_created_at = datetime.now(UTC)
    connection.last_accessed_at = None
    connection.last_client = None
    connection.sync_snapshot = None
    connection.event_sync_snapshot = None
    db.execute(delete(CalDavProfileTicket).where(CalDavProfileTicket.connection_id == connection.id))
    ticket = issue_ticket(db, connection, password)
    db.commit()
    db.refresh(connection)
    return password, ticket


def revoke(db: Session, connection: CalDavConnection) -> None:
    """Widerruf = Löschen; im Löschjournal, damit ein Restore das Passwort nicht zurückbringt."""
    erasure_journal.record(db, "caldav_connection", connection.public_id, tenant_id=connection.tenant_id)
    db.delete(connection)
    db.commit()


def invalidate_secret_replayed(db: Session, connection: CalDavConnection) -> None:
    """Nachspielen eines Passwort-Resets nach einem Restore: das Passwort aus dem Sicherungsstand
    gilt nicht mehr, ein neues kennt niemand - die Person setzt es in den Verknüpfungen neu.
    Ohne neuen Journal-Eintrag."""
    connection.secret_hash = hash_secret(generate_password())
    connection.secret_created_at = datetime.now(UTC)
    connection.sync_snapshot = None
    db.execute(delete(CalDavProfileTicket).where(CalDavProfileTicket.connection_id == connection.id))
    db.commit()


def revoke_replayed(db: Session, connection: CalDavConnection) -> None:
    """Nachspielen aus dem Löschjournal (Replay im Löschjournal): ohne neuen Journal-Eintrag."""
    db.delete(connection)
    db.commit()


def is_secret_valid_for(connection: CalDavConnection, app_user: AppUser | None) -> bool:
    """Wie calendar_feed_service.is_token_valid_for."""
    if app_user is None or not app_user.is_active or not app_user.login_enabled or app_user.has_left:
        return False
    if app_user.tenant_id != connection.tenant_id:
        return False
    revoked_at = app_user.session_revoke_at
    return revoked_at is None or connection.secret_created_at >= revoked_at


def tenant_write_allowed(db: Session, tenant_id: int) -> bool:
    return bool(db.scalar(select(Tenant.caldav_write_allowed).where(Tenant.id == tenant_id)))


def can_user_complete(user: CurrentUser) -> bool:
    return user.can(P.MEETINGS_EDIT) or user.can(P.TODOS_COMPLETE_OWN)


def write_state(db: Session, connection: CalDavConnection, user: CurrentUser) -> str:
    """``on`` | ``off`` (Verbindung nur lesend) | ``blocked`` (Verein sperrt) | ``no_permission``.
    Gilt nur für die Sammlung «Pendenzen» (Abhaken). «Termine» sind immer nur lesend
    (Entscheid User 2026-11-30) - siehe collection_writable."""
    if not tenant_write_allowed(db, connection.tenant_id):
        return "blocked"
    if not can_user_complete(user):
        return "no_permission"
    return "on" if connection.allow_complete else "off"


def collection_writable(db: Session, connection: CalDavConnection, user: CurrentUser, collection: str) -> bool:
    """Darf das Gerät in dieser Sammlung Inhalt ändern? Termine: nie (Entscheid User 2026-11-30,
    schreibende Termine per CalDAV sind nicht geplant)."""
    if collection == COLLECTION_TODOS:
        return write_state(db, connection, user) == "on"
    return False


# --- Profil-Ticket (Apple .mobileconfig) --------------------------------------------------------


def issue_ticket(db: Session, connection: CalDavConnection, password: str) -> str:
    """Einmaliger, 10 Minuten gültiger Download des Konfigurationsprofils. Das Passwort liegt bis
    dahin verschlüsselt in der Datenbank. Abgelaufene Tickets (aller Mandanten in dieser RLS-
    Sicht) werden bei der Gelegenheit gelöscht - kein eigener Aufräumjob nötig."""
    now = datetime.now(UTC)
    db.execute(delete(CalDavProfileTicket).where(CalDavProfileTicket.expires_at < now))
    token = secrets.token_urlsafe(32)
    db.add(CalDavProfileTicket(
        tenant_id=connection.tenant_id,
        connection_id=connection.id,
        token_hash=hash_secret(token),
        secret_encrypted=encrypt_secret(password),
        expires_at=now + PROFILE_TICKET_TTL,
    ))
    db.flush()
    return token


def redeem_ticket(db: Session, token: str) -> tuple[CalDavConnection, CurrentUser, str] | None:
    """(Verbindung, Person, Passwort) - das Ticket ist danach verbraucht. None für jeden Grund."""
    if not token or len(token) > 128:
        return None
    now = datetime.now(UTC)
    ticket = db.scalar(select(CalDavProfileTicket).where(CalDavProfileTicket.token_hash == hash_secret(token)).with_for_update())
    if ticket is None:
        return None
    connection = db.get(CalDavConnection, ticket.connection_id)
    password = decrypt_secret(ticket.secret_encrypted)
    expired = ticket.expires_at <= now
    db.delete(ticket)
    db.commit()
    if expired or connection is None or not hmac.compare_digest(hash_secret(password), connection.secret_hash):
        return None
    resolved = _resolve_user(db, connection)
    if resolved is None:
        return None
    return connection, resolved, password


# --- Anmeldung beim Abruf ----------------------------------------------------------------------


def parse_basic(header: str | None) -> tuple[str, str] | None:
    if not header or len(header) > 512:
        return None
    scheme, _, value = header.partition(" ")
    if scheme.lower() != "basic" or not value:
        return None
    try:
        decoded = base64.b64decode(value.strip(), validate=True).decode("utf-8")
    except (binascii.Error, UnicodeDecodeError, ValueError):
        return None
    if "\x00" in decoded:
        # NUL ist gültiges UTF-8, aber PostgreSQL kann es nicht vergleichen: die Suche nach dem
        # Benutzernamen scheiterte mit DataError (500 plus Fehlerprotokoll, ohne Anmeldung)
        return None
    username, sep, password = decoded.partition(":")
    if not sep or not username or not password or len(username) > USERNAME_MAX_LEN or len(password) > PASSWORD_MAX_LEN:
        return None
    return username.strip().lower(), password.strip()


def _resolve_user(db: Session, connection: CalDavConnection) -> CurrentUser | None:
    app_user = db.get(AppUser, connection.user_id)
    if not is_secret_valid_for(connection, app_user):
        return None
    from app.services.tenant_deletion_service import tenant_locked

    if tenant_locked(db, connection.tenant_id):  # zur Löschung vorgemerkt (1.13): wie ungültig
        return None
    user = build_current_user(db, app_user)
    if user.current_tenant_id != connection.tenant_id or not user.can(P.MEETINGS_READ):
        return None
    from app.core.mfa_policy import channel_blocked

    if channel_blocked(db, user, app_user):  # F-348 (1.15): MFA-Frist um bzw. Passkey fällig - wie ungültig
        return None
    bind_tenant_scope(db, user.current_tenant_id)
    return user


def authenticate(db: Session, username: str, password: str) -> tuple[CalDavConnection, CurrentUser] | None:
    """Verbindung + frisch aufgebaute Person, oder None - für jeden Grund gleich (kein Orakel)."""
    connection = db.scalar(select(CalDavConnection).where(CalDavConnection.username == username))
    expected = connection.secret_hash if connection is not None else _DUMMY_HASH
    if not hmac.compare_digest(hash_secret(password), expected) or connection is None:
        return None
    user = _resolve_user(db, connection)
    if user is None:
        return None
    return connection, user


def client_family(user_agent: str | None) -> str:
    """Nur die grobe Familie für «Verbindung erkannt» - der User-Agent selbst wird nicht gespeichert."""
    agent = (user_agent or "").lower()
    if "davx5" in agent or "davdroid" in agent:
        return "davx5"
    if "thunderbird" in agent:
        return "thunderbird"
    if any(marker in agent for marker in ("ios/", "macos/", "mac os", "dataaccessd", "reminders", "calendaragent", "accountsd", "iphone", "ipad", "darwin")):
        return "apple"
    return "other"


def touch(db: Session, connection: CalDavConnection, user_agent: str | None, *, now: datetime | None = None) -> None:
    now = now or datetime.now(UTC)
    family = client_family(user_agent)
    if connection.last_accessed_at is not None and now - connection.last_accessed_at < _ACCESS_WRITE_INTERVAL and connection.last_client == family:
        return
    connection.last_accessed_at = now
    connection.last_client = family
    db.commit()


# --- Inhalt der Liste --------------------------------------------------------------------------


@dataclass(frozen=True)
class Member:
    name: str  # Ressourcenname «<uuid>.ics» bzw. «event-<uuid>.ics»
    todo: TodoListItem | None
    ics: str
    etag: str
    # Anzeigename (DAV:displayname) und - für Termine - der belegte Zeitraum [start, end) in UTC
    # für den time-range-Filter von calendar-query
    title: str = ""
    start: datetime | None = None
    end: datetime | None = None


def _included(todo: TodoListItem, *, now: datetime) -> bool:
    if todo.pending_delete:
        return False
    code = todo.todo_status_code or "open"
    if code == "cancelled":
        return False
    if code == "done":
        completed = todo.completed_at or todo.updated_at
        if completed.tzinfo is None:
            completed = completed.replace(tzinfo=UTC)
        return now - completed <= timedelta(days=COMPLETED_VISIBLE_DAYS)
    return True


def visible(db: Session, user: CurrentUser, *, todo_scope: str, filter_tags, now: datetime | None = None) -> list[TodoListItem]:
    now = now or datetime.now(UTC)
    todos = [
        todo for todo in calendar_feed_service.visible_todos(db, user, todo_scope)
        if calendar_feed_service.matches_tags(todo.tags, filter_tags) and _included(todo, now=now)
    ]
    # Offene zuerst (nach Fälligkeit), damit die Obergrenze erledigte trifft
    todos.sort(key=lambda todo: ((todo.todo_status_code or "") == "done", todo.resolved_due_date is None, todo.resolved_due_date or datetime.max.date(), str(todo.id)))
    return todos[:MAX_ITEMS]


def members(db: Session, connection: CalDavConnection, user: CurrentUser, *, link_for) -> list[Member]:
    result = []
    for todo in visible(db, user, todo_scope=connection.todo_scope, filter_tags=connection.filter_tags):
        body = ical.render(todo, url=link_for(todo))
        result.append(Member(name=f"{todo.id}.ics", todo=todo, ics=body, etag=etag_of(body), title=todo.task))
    return result


def visible_events(db: Session, user: CurrentUser, *, filter_tags, include_holidays: bool, now: datetime | None = None):
    """Termine wie im Kalender-Abo (gleiche Abfrage, gleiches Zeitfenster), mit Details: das Gerät
    meldet sich mit eigenem Passwort an, anders als eine Abo-URL, die man weitergeben kann.
    Vertrauliche Termine gibt ``event_entries`` trotzdem nur als neutralen Block aus (K6, Kanal
    feed: App-Passwort ohne MFA, höchstens «intern» mit Inhalt)."""
    today = calendar_feed_service.local_today(now)
    entries = calendar_feed_service.event_entries(
        db, user, filter_tags=filter_tags, include_holidays=include_holidays, hide_details=False, today=today,
        max_rows=MAX_EVENT_ROWS,
    )
    if len(entries) <= MAX_ITEMS:
        return entries
    # Zu viele: kommende Termine zuerst behalten, dann die jüngste Vergangenheit
    upcoming = [entry for entry in entries if entry.end_inclusive >= today]
    past = [entry for entry in entries if entry.end_inclusive < today]
    kept = upcoming[:MAX_ITEMS] + past[::-1][: max(0, MAX_ITEMS - len(upcoming))]
    return sorted(kept, key=lambda entry: (entry.start, entry.uid))


def event_members(db: Session, connection: CalDavConnection, user: CurrentUser, *, url: str | None) -> list[Member]:
    result = []
    for entry in visible_events(db, user, filter_tags=connection.event_filter_tags or (), include_holidays=connection.include_holidays):
        body = ical.render_event(entry, url=url)
        start, end = ical.event_span(entry)
        result.append(Member(
            name=ical.event_resource_name(entry), todo=None, ics=body, etag=etag_of(body), title=entry.summary, start=start, end=end,
        ))
    return result


def etag_of(body: str) -> str:
    return '"' + hashlib.sha256(body.encode()).hexdigest()[:32] + '"'


def _short(etag: str) -> str:
    return etag.strip('"')[:16]


def _snapshot_attr(collection: str) -> str:
    return "event_sync_snapshot" if collection == COLLECTION_EVENTS else "sync_snapshot"


def sync_token(items: list[Member], connection: CalDavConnection, collection: str = COLLECTION_TODOS) -> str:
    """Ändert sich mit jedem Eintrag, jeder Mitgliedschaft und dem Listennamen (Apple lädt dann neu)."""
    digest = hashlib.sha256()
    if collection == COLLECTION_EVENTS:
        # Pendenzen ohne Präfix: Tokens der Bestandsgeräte bleiben gültig (kein Voll-Abgleich nach dem Update)
        digest.update(b"events\n")
    digest.update(collection_name(connection, collection).encode())
    for item in sorted(items, key=lambda member: member.name):
        digest.update(f"\n{item.name}:{item.etag}".encode())
    return f"urn:hocx:sync:{digest.hexdigest()[:32]}"


def remember(db: Session, connection: CalDavConnection, token: str, items: list[Member], collection: str = COLLECTION_TODOS) -> None:
    """Merkt den aktuellen Stand für sync-collection (nur wenn er neu ist), je Sammlung getrennt."""
    attr = _snapshot_attr(collection)
    history = list((getattr(connection, attr, None) or {}).get("history", []))
    if history and history[0].get("token") == token:
        return
    history.insert(0, {"token": token, "members": {item.name: _short(item.etag) for item in items}})
    setattr(connection, attr, {"history": history[:SYNC_HISTORY]})
    db.commit()


def changes_since(connection: CalDavConnection, token: str, items: list[Member], collection: str = COLLECTION_TODOS) -> tuple[list[Member], list[str]] | None:
    """(geändert/neu, entfernt) seit ``token`` - None, wenn der Token unbekannt ist (Client muss
    neu synchronisieren, RFC 6578 3.2: valid-sync-token)."""
    for entry in (getattr(connection, _snapshot_attr(collection), None) or {}).get("history", []):
        if entry.get("token") != token:
            continue
        old = entry.get("members") or {}
        current = {item.name: item for item in items}
        changed = [item for item in items if old.get(item.name) != _short(item.etag)]
        removed = sorted(name for name in old if name not in current)
        return changed, removed
    return None
