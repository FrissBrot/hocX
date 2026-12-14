"""Termin direkt im Protokoll-Block anlegen (hocX 1.17, Entscheide 14.12.2026).

Im Dialog «Termin verknüpfen» legt «Neuen Termin erstellen» einen Termin an und verknüpft ihn im
selben Schritt (``POST /protocol-elements/{id}/blocks`` mit ``new_event``, eine Transaktion - bricht
die Person ab, entsteht nichts). Regeln:

- **Recht:** ``meetings.edit`` wie im Kalender; Protokoll offen, lesbar, eigener Mandant (Route).
- **Stufe (K6):** Vorgabe = Stufe des Protokolls, höchstens die eigene Clearance (``app_cap``),
  mindestens «intern». Wählbar ist jede Stufe aus ``SELECTABLE_LEVELS`` bis zur kleineren der
  beiden Grenzen - ein Termin aus einem vertraulichen Protokoll steht so nicht still «intern» im
  Kalender, im Abo und in Mails, und niemand legt einen Termin an, den er danach nicht sieht.
- **Herkunft:** ``event.origin_protocol_id`` (Migration 1410) und Audit ``event.created`` mit
  ``source = protocol_block``.
- **Rückgängig:** nur sofort (Toast), höchstens ``UNDO_WINDOW`` nach dem Anlegen, nur dieselbe
  Person, nur solange der Termin unberührt ist (``lock_version`` 1, keine Bezüge ausser den
  automatischen). Die Marke ``created_event`` steht in der Block-Konfiguration (nie in der Vorlage,
  nie in der API-Antwort). Danach gilt «Verknüpfung lösen»: der Termin bleibt im Kalender.
"""
from __future__ import annotations

from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from typing import Any

from sqlalchemy import text
from sqlalchemy.orm import Session

from app.core.security import CurrentUser
from app.models import Event, ProtocolElementBlock
from app.services import content_access, file_classification
from app.services.event_visibility import event_level_cap_for_protocol

UNDO_WINDOW = timedelta(minutes=10)
# Schlüssel der Marke in der Block-Konfiguration (FormConfig kennt ihn nicht: nur intern)
CREATED_EVENT_KEY = "created_event"

# Bezüge, die beim Anlegen automatisch entstehen und mit dem Termin verschwinden dürfen
# (Zyklus-Zuordnung; Vorlagen-Zeiger «nächster/letzter Termin» werden per SET NULL nachgeführt).
_AUTOMATIC_REFERENCES = {("event_cycle", "event_id"), ("template", "next_event_id"), ("template", "last_event_id")}


@dataclass(frozen=True)
class NewEventLevels:
    """Stufen für das Formular «Neuer Termin»: Vorgabe und wählbare Stufen."""

    default: int
    selectable: tuple[int, ...]
    # Höchste Stufe, die das Protokoll zuliesse (zeigt das Formular als Hinweis, wenn die eigene
    # Clearance tiefer liegt)
    protocol_level: int


def new_event_levels(db: Session, user: CurrentUser, protocol_id: int) -> NewEventLevels:
    protocol_level = event_level_cap_for_protocol(db, protocol_id)
    cap = min(protocol_level, file_classification.app_cap(user))
    selectable = tuple(level for level in file_classification.SELECTABLE_LEVELS if level <= cap)
    default = max(selectable) if selectable else content_access.INTERNAL
    return NewEventLevels(default=default, selectable=selectable, protocol_level=protocol_level)


def resolve_new_event_level(db: Session, user: CurrentUser, protocol_id: int, requested: int | None) -> int | None:
    """Stufe des neuen Termins oder None, wenn die gewünschte Stufe nicht erlaubt ist (über dem
    Protokoll, über der eigenen Clearance oder keine wählbare Stufe)."""
    levels = new_event_levels(db, user, protocol_id)
    if not levels.selectable:
        return None
    if requested is None and levels.default < levels.protocol_level:
        # Clearance unter der Stufe des Protokolls (z. B. Lesekreis-Ausnahme): ein Titel aus einem
        # vertraulichen Protokoll ginge sonst still «intern» in Kalender und Abo - nur mit
        # ausdrücklich gewählter Stufe (das Formular sendet sie nach dem sichtbaren Hinweis).
        return None
    level = levels.default if requested is None else requested
    return level if level in levels.selectable else None


def created_event_marker(event: Event, user: CurrentUser, now: datetime | None = None) -> dict[str, Any]:
    return {"event_id": event.id, "user_id": user.user_id, "at": (now or datetime.now(UTC)).isoformat()}


def strip_internal_config(config: dict[str, Any]) -> dict[str, Any]:
    """Konfiguration für die API: ohne Rückgängig-Marke (interne IDs, Konto)."""
    if CREATED_EVENT_KEY in config:
        config = {key: value for key, value in config.items() if key != CREATED_EVENT_KEY}
    return config


def keep_stored_marker(new_config: dict[str, Any], stored_config: dict[str, Any] | None) -> dict[str, Any]:
    """Generischer Block-PATCH (ganze Konfiguration vom Client): die Marke kommt nie vom Client -
    die gespeicherte bleibt, eine mitgeschickte wird verworfen (sonst liesse sich «dieselbe
    Person» und das Zeitfenster fälschen)."""
    config = {key: value for key, value in new_config.items() if key != CREATED_EVENT_KEY}
    stored = (stored_config or {}).get(CREATED_EVENT_KEY)
    if stored is not None:
        config[CREATED_EVENT_KEY] = stored
    return config


class UndoRefused(Exception):
    """Rückgängig nicht (mehr) möglich: ``code`` für die 409-Antwort."""

    def __init__(self, code: str) -> None:
        super().__init__(code)
        self.code = code


def _marker_time(marker: dict[str, Any]) -> datetime | None:
    try:
        at = datetime.fromisoformat(str(marker.get("at")))
    except ValueError:
        return None
    return at if at.tzinfo is not None else None


def undo_target(db: Session, user: CurrentUser, block: ProtocolElementBlock, protocol_id: int, *, now: datetime | None = None) -> Event:
    """Termin, den «Rückgängig» mit dem Block löschen darf - gesperrt (FOR UPDATE), sonst
    UndoRefused. Prüft Marke (dieselbe Person, Zeitfenster, derselbe Termin wie verknüpft),
    Herkunft, Unverändertheit und Bezüge."""
    config = block.configuration_snapshot_json or {}
    marker = config.get(CREATED_EVENT_KEY)
    if not isinstance(marker, dict):
        raise UndoRefused("undo_not_available")
    event_id = marker.get("event_id")
    at = _marker_time(marker)
    if (
        not isinstance(event_id, int) or isinstance(event_id, bool)
        or marker.get("user_id") != user.user_id
        or config.get("repeat_source_id") != event_id
        or at is None
    ):
        raise UndoRefused("undo_not_available")
    if (now or datetime.now(UTC)) - at > UNDO_WINDOW:
        raise UndoRefused("undo_expired")
    # Wie EventService.delete_event: geteilter Zyklus-Lock vor der Zeilensperre
    from app.services.event_cycle_service import lock_cycle_assignments

    lock_cycle_assignments(db, user.current_tenant_id, exclusive=False)
    event = db.query(Event).filter(
        Event.id == event_id, Event.tenant_id == user.current_tenant_id,
    ).with_for_update().populate_existing().one_or_none()
    if event is None or event.origin_protocol_id != protocol_id:
        raise UndoRefused("undo_not_available")
    if (event.lock_version or 1) != 1 or event_in_use(db, event, keep_block_id=block.id):
        raise UndoRefused("event_in_use")
    return event


def event_in_use(db: Session, event: Event, *, keep_block_id: int) -> bool:
    """Hat der Termin inzwischen Bezüge, die eine Person gesetzt hat? Alle Fremdschlüssel auf
    ``event`` aus dem Katalog (neue Tabellen zählen automatisch mit), ausser den automatischen;
    Anwesenheit nur mit Rückmeldung oder Status, Pendenzen nur von Hand gesetzte Fälligkeit; dazu
    weitere Protokoll-Blöcke, die den Termin zeigen."""
    references = db.execute(text(
        """
        SELECT c.conrelid::regclass::text AS table_name, a.attname AS column_name,
               quote_ident(a.attname) AS quoted_column
        FROM pg_constraint c
        CROSS JOIN LATERAL unnest(c.conkey, c.confkey) AS k(local_attnum, ref_attnum)
        JOIN pg_attribute ra ON ra.attrelid = c.confrelid AND ra.attnum = k.ref_attnum AND ra.attname = 'id'
        JOIN pg_attribute a ON a.attrelid = c.conrelid AND a.attnum = k.local_attnum
        WHERE c.contype = 'f' AND c.confrelid = 'public.event'::regclass
        """
    )).all()
    for table_name, column_name, quoted_column in references:
        if (table_name, column_name) in _AUTOMATIC_REFERENCES:
            continue
        condition = ""
        if (table_name, column_name) == ("event_attendance", "event_id"):
            condition = " AND (rsvp IS NOT NULL OR status IS NOT NULL)"
        elif (table_name, column_name) == ("protocol_todo", "due_event_id"):
            condition = " AND submission_assignment_id IS NULL AND task_package_item_id IS NULL"
        # Tabellen- und Spaltenname kommen aus pg_constraint (regclass bzw. quote_ident), der Wert gebunden
        found = db.scalar(text(f"SELECT 1 FROM {table_name} WHERE {quoted_column} = :event_id{condition} LIMIT 1"), {"event_id": event.id})  # sql-ok: Bezeichner aus dem Systemkatalog, Wert gebunden
        if found is not None:
            return True
    other_block = db.scalar(text(
        """
        SELECT 1 FROM protocol_element_block b
        JOIN protocol_element e ON e.id = b.protocol_element_id
        JOIN protocol p ON p.id = e.protocol_id
        WHERE p.tenant_id = :tenant_id AND b.id <> :keep
          AND b.configuration_snapshot_json ->> 'repeat_source_id' = :event_id
        LIMIT 1
        """
    ), {"tenant_id": event.tenant_id, "keep": keep_block_id, "event_id": str(event.id)})
    return other_block is not None
