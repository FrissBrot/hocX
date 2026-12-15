"""Kontaktdaten im Block «Personen anzeigen» stufen das offene Protokoll sofort (hocX 1.17, P4-Folge).

Nutzer-Entscheid 15.12.2026 «Sofort vertraulich, mit Hinweis»: sobald ein Personen-Block Adresse,
Telefon oder Geburtsdatum zeigt, ist das OFFENE Protokoll mindestens «vertraulich» - nicht erst beim
Abschluss. Personen-Blöcke ändern sich auf vielen Wegen (Block anlegen, Einstellungen, Daten
aktualisieren, Rückgängig, Vorlagen-Abgleich, Anlegen aus der Vorlage, Block oder Traktandum
löschen). Statt jeden Weg einzeln anzupassen, merkt sich dieser Session-Hook jede Änderung eines
Personen-Blocks und führt die Mindeststufe vor dem Commit nach
(``protocol_classification.sync_contact_level``) - in derselben Transaktion wie die Änderung.

- ``before_flush``: neue, geänderte und gelöschte Personen-Blöcke sowie gelöschte Traktanden mit
  Personen-Block vormerken (Protokoll-ID; «entfernt», wenn vorher Kontaktdaten da waren).
- ``before_commit``: ausstehende Änderungen zuerst schreiben (flush), dann je Protokoll nachführen.

Lücken sind fail-safe: ein Weg ohne ORM (rohes SQL) lässt die Stufe höchstens zu hoch stehen;
das Hinzufügen von Kontaktspalten geht nur über die ORM-Wege der Routen. Beim Abschluss setzt
``apply_at_close`` die Stufe ohnehin noch einmal.
"""
from __future__ import annotations

from typing import Any

from sqlalchemy import event, inspect, select
from sqlalchemy.orm import Session

_KEY = "hocx_people_contact_sync"
_LATE_KEY = "hocx_people_contact_sync_late"


def _people_config(value: Any) -> dict | None:
    """Block, der die Stufe des offenen Protokolls sofort bestimmen kann: Personen-Block (P4) oder ein
    Block, der auf eine Liste zeigt (1.18, P5: vertrauliche Listen)."""
    if not isinstance(value, dict):
        return None
    if value.get("people_block") is True:
        return value
    from app.services.list_classification import refers_to_list

    return value if refers_to_list(value) else None


def _level_source(config: Any) -> bool:
    """Kontaktdaten im Personen-Block oder Verweis auf eine Liste (ob vertraulich, rechnet der Abgleich)."""
    from app.services.list_classification import refers_to_list
    from app.services.people_block_service import has_contacts

    return has_contacts(config) or refers_to_list(config)


def _mark(session: Session, protocol_id: int | None, *, removed: bool) -> None:
    if protocol_id is None:
        return
    pending: dict[int, bool] = session.info.setdefault(_KEY, {})
    pending[protocol_id] = pending.get(protocol_id, False) or removed


def _protocol_of_element(session: Session, element_id: int | None) -> int | None:
    from app.models import ProtocolElement

    if element_id is None:
        return None
    with session.no_autoflush:
        return session.scalar(select(ProtocolElement.protocol_id).where(ProtocolElement.id == element_id))


@event.listens_for(Session, "before_flush")
def _collect(session: Session, _flush_context: Any, _instances: Any) -> None:
    from app.models import ProtocolElement, ProtocolElementBlock

    has_contacts = _level_source
    for obj in session.new:
        if isinstance(obj, ProtocolElementBlock) and _people_config(obj.configuration_snapshot_json) is not None:
            if obj.protocol_element_id is None:
                # Traktandum entsteht im selben Flush: nach dem Flush auflösen (before_commit)
                session.info.setdefault(_LATE_KEY, []).append(obj)
                continue
            _mark(session, _protocol_of_element(session, obj.protocol_element_id), removed=False)
    for obj in session.dirty:
        if not isinstance(obj, ProtocolElementBlock):
            continue
        state = inspect(obj)
        config_history = state.attrs.configuration_snapshot_json.history
        element_history = state.attrs.protocol_element_id.history
        if not config_history.has_changes() and not element_history.has_changes():
            continue
        current = obj.configuration_snapshot_json
        if _people_config(current) is None and not any(_people_config(old) is not None for old in config_history.deleted or ()):
            # Kein Personen-Block (auch vorher nicht)
            continue
        # Vorheriger Wert unbekannt (in place geändert, flag_modified): vorsichtshalber «entfernt» prüfen
        unknown = config_history.has_changes() and not config_history.deleted
        old_configs = list(config_history.deleted or ()) or [current]
        had = unknown or any(has_contacts(old) for old in old_configs)
        now = has_contacts(current)
        _mark(session, _protocol_of_element(session, obj.protocol_element_id), removed=had and not now)
        for old_element in element_history.deleted or ():
            # Block in ein anderes Traktandum verschoben: auch das bisherige Protokoll nachführen
            _mark(session, _protocol_of_element(session, old_element), removed=had)
    for obj in session.deleted:
        if isinstance(obj, ProtocolElementBlock):
            if has_contacts(obj.configuration_snapshot_json):
                _mark(session, _protocol_of_element(session, obj.protocol_element_id), removed=True)
        elif isinstance(obj, ProtocolElement):
            # Blöcke fallen per ON DELETE CASCADE mit: vorher nachsehen, ob einer Kontaktdaten hatte
            with session.no_autoflush:
                configs = session.scalars(
                    select(ProtocolElementBlock.configuration_snapshot_json).where(ProtocolElementBlock.protocol_element_id == obj.id)
                ).all()
            if any(has_contacts(config) for config in configs):
                _mark(session, obj.protocol_id, removed=True)


@event.listens_for(Session, "before_commit")
def _apply(session: Session) -> None:
    if not session.info.get(_KEY) and not session.info.get(_LATE_KEY) and session._is_clean():  # noqa: SLF001 - nur Kurzschluss ohne Änderungen
        return
    if not session._is_clean():  # noqa: SLF001
        # Erst schreiben: before_flush merkt sich dabei die Personen-Blöcke dieses Commits
        session.flush()
    for block in session.info.pop(_LATE_KEY, None) or []:
        _mark(session, _protocol_of_element(session, block.protocol_element_id), removed=False)
    pending: dict[int, bool] = session.info.pop(_KEY, None) or {}
    if not pending:
        return
    from app.services import protocol_classification

    for protocol_id in sorted(pending):
        protocol_classification.sync_contact_level(session, protocol_id, removed=pending[protocol_id])


@event.listens_for(Session, "after_soft_rollback")
def _discard(session: Session, previous_transaction: Any) -> None:
    # Nur die äusserste Transaktion: ein zurückgerollter Savepoint verwirft nicht die Vormerkungen
    # der Änderungen davor (sonst bliebe eine hinzugefügte Kontaktspalte ohne Stufe). Überzählige
    # Vormerkungen schaden nicht - sync_contact_level rechnet aus dem Stand der Datenbank.
    if previous_transaction.nested or previous_transaction.parent is not None:
        return
    session.info.pop(_KEY, None)
    session.info.pop(_LATE_KEY, None)
