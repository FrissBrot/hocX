"""Termin direkt im Protokoll-Block anlegen (hocX 1.17, Entscheide 14.12.2026).

Sicherheitsfokus: Anlegen und Verknüpfen sind ein Schritt (bei einem Fehler bleibt kein Termin);
die Stufe folgt dem Protokoll und liegt nie über ihm oder über der eigenen Clearance; «Rückgängig»
löscht nur den eben selbst angelegten, unberührten Termin (Server prüft, Marke nie vom Client);
die Herkunft zeigt Titel und Link nur Personen, die das Protokoll lesen dürfen."""
from __future__ import annotations

from datetime import UTC, date, datetime, timedelta

import pytest
from fastapi import HTTPException
from pydantic import ValidationError
from sqlalchemy import select, text

from app.api.routes import events as event_routes
from app.api.routes import protocol_elements as element_routes
from app.models import Event, ProtocolElementBlock
from app.schemas.event import EventCreate
from app.schemas.protocol import ProtocolBlockNewEvent, ProtocolElementBlockCreate, ProtocolElementBlockUpdate
from app.services import protocol_block_event
from app.services.content_access import CONFIDENTIAL, INTERNAL

from tests.factories import make_app_user, make_current_user, make_event, make_protocol_todo, make_tenant
from tests.test_protocol_editor_blocks import _elements, _setup


def _code(call) -> tuple[int, str]:
    with pytest.raises(HTTPException) as exc_info:
        call()
    detail = exc_info.value.detail
    return exc_info.value.status_code, (detail["code"] if isinstance(detail, dict) else str(detail))


def _user(db, tenant, *, role="admin", email="neu-termin@example.com", **kwargs):
    account = make_app_user(db, email, first_name="Neu", last_name="Termin", tenant_id=tenant.id, role_code=role)
    return make_current_user(tenant.id, role, user_id=account.id, **kwargs)


def _create(db, element, user, **event):
    values = {"title": "Auftritt am Frühlingsmarkt", "event_date": date(2027, 3, 14), **event}
    return element_routes.create_protocol_element_block(
        element.public_id,
        ProtocolElementBlockCreate(element_type="event_link", new_event=ProtocolBlockNewEvent(**values)),
        db=db, user=user,
    )


def _block(db, public_id) -> ProtocolElementBlock:
    return db.scalar(select(ProtocolElementBlock).where(ProtocolElementBlock.public_id == public_id))


def _event(db, public_id) -> Event | None:
    return db.scalar(select(Event).where(Event.public_id == public_id))


def _audit(db, action: str, event_id: int) -> list[dict]:
    return [row[0] for row in db.execute(text(
        "SELECT details_json FROM audit_log WHERE action = :action AND entity_type = 'event' AND entity_id = :id"
    ), {"action": action, "id": event_id})]


def test_create_links_new_event_in_one_step_with_origin_and_audit(db):
    tenant, _template, protocol, _admin = _setup(db)
    begr = _elements(db, protocol.id)[0]
    user = _user(db, tenant)

    read = _create(db, begr, user, tag="Auftritt", start_time="10:00", location="Dorfplatz")

    assert read.created_event is not None and read.created_event.has_origin_protocol
    event = _event(db, read.created_event.id)
    block = _block(db, read.id)
    config = block.configuration_snapshot_json
    assert event.tenant_id == tenant.id and event.origin_protocol_id == protocol.id
    assert (event.title, event.tag, event.location, event.classification) == ("Auftritt am Frühlingsmarkt", "Auftritt", "Dorfplatz", INTERNAL)
    assert config["repeat_source_id"] == event.id and block.title_snapshot == event.title
    # Marke nur intern: nie in der Antwort
    assert config["created_event"]["user_id"] == user.user_id
    assert "created_event" not in read.configuration_snapshot_json
    # ... auch nicht in der Blockliste des Protokolls
    listed = element_routes.list_protocol_elements(protocol.public_id, db=db, user=user)
    assert all("created_event" not in (b.configuration_snapshot_json or {}) for el in listed for b in el.blocks)
    [details] = _audit(db, "event.created", event.id)
    assert details == {"source": "protocol_block", "protocol_id": str(protocol.public_id), "block_id": str(block.public_id)}


def test_calendar_create_is_audited_too(db):
    tenant = make_tenant(db)
    user = _user(db, tenant, email="kalender@example.com")
    created = event_routes.create_event(EventCreate(title="Probe", event_date=date(2027, 1, 5)), db=db, user=user)
    assert _audit(db, "event.created", created.id) == [{"source": "calendar"}] and not created.has_origin_protocol


def test_failure_after_event_leaves_no_event(db, monkeypatch):
    tenant, _template, protocol, _admin = _setup(db)
    begr = _elements(db, protocol.id)[0]
    user = _user(db, tenant)
    before = db.scalar(select(text("count(*)")).select_from(Event).where(Event.tenant_id == tenant.id))

    def broken(*_args, **_kwargs):
        raise element_routes.BlockError("too_many_blocks", "zu viele")

    monkeypatch.setattr(element_routes.block_service, "create_block", broken)
    # Savepoint = Transaktion der Anfrage (get_db schliesst ohne Commit)
    request = db.begin_nested()
    assert _code(lambda: _create(db, begr, user)) == (409, "too_many_blocks")
    request.rollback()
    assert db.scalar(select(text("count(*)")).select_from(Event).where(Event.tenant_id == tenant.id)) == before


def test_new_event_and_event_id_together_or_on_other_type_rejected(db):
    tenant, _template, protocol, _admin = _setup(db)
    begr = _elements(db, protocol.id)[0]
    user = _user(db, tenant)
    existing = make_event(db, tenant.id, title="Probe")
    new = ProtocolBlockNewEvent(title="X", event_date=date(2027, 1, 1))
    assert _code(lambda: element_routes.create_protocol_element_block(
        begr.public_id, ProtocolElementBlockCreate(element_type="event_link", event_id=existing.public_id, new_event=new), db=db, user=user,
    )) == (422, "setting_not_allowed")
    assert _code(lambda: element_routes.create_protocol_element_block(
        begr.public_id, ProtocolElementBlockCreate(element_type="text", new_event=new), db=db, user=user,
    )) == (422, "setting_not_allowed")
    # Eingabe: leerer Titel, zu langer Tag, Datum ausserhalb, unbekannte Felder
    for bad in ({"title": "  "}, {"tag": "x" * 101}, {"event_date": date(3100, 1, 1)}, {"tenant_id": 5}):
        with pytest.raises(ValidationError):
            ProtocolBlockNewEvent(**{"title": "X", "event_date": date(2027, 1, 1), **bad})


def test_level_follows_protocol_capped_by_clearance(db):
    tenant, _template, protocol, _admin = _setup(db)
    begr = _elements(db, protocol.id)[0]
    protocol.classification = CONFIDENTIAL
    db.flush()
    cleared = _user(db, tenant, max_classification=CONFIDENTIAL)
    internal_only = _user(db, tenant, email="intern@example.com", max_classification=INTERNAL)

    defaults = element_routes.get_new_event_defaults(begr.public_id, db=db, user=cleared)
    assert (defaults.classification_default, defaults.classification_selectable) == (CONFIDENTIAL, [INTERNAL, CONFIDENTIAL])
    read = _create(db, begr, cleared)
    assert _event(db, read.created_event.id).classification == CONFIDENTIAL
    # «intern» wählen ist erlaubt (kein Herabstufen)
    assert _event(db, _create(db, begr, cleared, classification=INTERNAL).created_event.id).classification == INTERNAL

    # Clearance «intern» in vertraulichem Protokoll (schreibt es z. B. über die Lesekreis-Ausnahme):
    # Vorgabe «intern», vertraulich abgelehnt
    levels = protocol_block_event.new_event_levels(db, internal_only, protocol.id)
    assert (levels.default, levels.selectable, levels.protocol_level) == (INTERNAL, (INTERNAL,), CONFIDENTIAL)
    assert protocol_block_event.resolve_new_event_level(db, internal_only, protocol.id, CONFIDENTIAL) is None
    # Ohne ausdrückliche Wahl nicht still «intern» (Security-Review)
    assert protocol_block_event.resolve_new_event_level(db, internal_only, protocol.id, None) is None
    assert protocol_block_event.resolve_new_event_level(db, internal_only, protocol.id, INTERNAL) == INTERNAL

    # Internes Protokoll: nie höher als das Protokoll, nie «öffentlich»
    protocol.classification = INTERNAL
    db.flush()
    for level in (CONFIDENTIAL, 0, 3):
        assert _code(lambda: _create(db, begr, cleared, classification=level)) == (400, "event_level_not_allowed")


def test_rights_tenant_and_closed_protocol(db):
    tenant, _template, protocol, _admin = _setup(db)
    begr = _elements(db, protocol.id)[0]
    reader = make_current_user(tenant.id, permissions=frozenset({"meetings.read"}))
    assert _code(lambda: _create(db, begr, reader))[0] == 403
    stranger = _user(db, make_tenant(db), email="fremd@example.com")
    assert _code(lambda: _create(db, begr, stranger))[0] == 404
    assert _code(lambda: element_routes.get_new_event_defaults(begr.public_id, db=db, user=stranger))[0] == 404
    protocol.status = "abgeschlossen"
    db.flush()
    assert _code(lambda: _create(db, begr, _user(db, tenant)))[0] == 409


def test_rate_limit_applies(db, monkeypatch):
    tenant, _template, protocol, _admin = _setup(db)
    begr = _elements(db, protocol.id)[0]
    user = _user(db, tenant)
    seen: list[str] = []

    def limit(key, **_kwargs):
        seen.append(key)
        if key.startswith("protocol-event-create:"):
            raise HTTPException(status_code=429, detail="Too many requests")

    monkeypatch.setattr(element_routes, "enforce_rate_limit", limit)
    assert _code(lambda: _create(db, begr, user))[0] == 429
    assert f"protocol-event-create:{user.user_id}" in seen


def test_undo_deletes_block_and_event(db):
    tenant, _template, protocol, _admin = _setup(db)
    begr = _elements(db, protocol.id)[0]
    user = _user(db, tenant)
    read = _create(db, begr, user)
    event = _event(db, read.created_event.id)
    event_id = event.id

    element_routes.delete_protocol_element_block(read.id, with_created_event=True, db=db, user=user)

    db.expire_all()
    assert _block(db, read.id) is None and db.get(Event, event_id) is None
    assert _audit(db, "event.deleted", event_id) == [{"source": "protocol_block_undo", "protocol_id": str(protocol.public_id)}]


def test_undo_refused_for_other_person_late_touched_or_used(db):
    tenant, _template, protocol, _admin = _setup(db)
    begr = _elements(db, protocol.id)[0]
    user = _user(db, tenant)
    other = _user(db, tenant, email="andere@example.com")

    def created():
        read = _create(db, begr, user)
        return read, _event(db, read.created_event.id)

    def undo(read, who=user):
        return _code(lambda: element_routes.delete_protocol_element_block(read.id, with_created_event=True, db=db, user=who))

    read, event = created()
    assert undo(read, other) == (409, "undo_not_available")

    read, event = created()
    block = _block(db, read.id)
    config = dict(block.configuration_snapshot_json)
    config["created_event"] = {**config["created_event"], "at": (datetime.now(UTC) - timedelta(minutes=11)).isoformat()}
    block.configuration_snapshot_json = config
    db.flush()
    assert undo(read) == (409, "undo_expired")

    read, event = created()
    event.lock_version = 2
    db.flush()
    assert undo(read) == (409, "event_in_use")

    read, event = created()
    todo = make_protocol_todo(db, read.id and _block(db, read.id).id, task="Plakate")
    todo.due_event_id = event.id
    db.flush()
    assert undo(read) == (409, "event_in_use")

    # Termin bleibt in allen Fällen; Block ohne Rückgängig löschen lässt ihn im Kalender
    read, event = created()
    event_id = event.id
    element_routes.delete_protocol_element_block(read.id, db=db, user=user)
    db.expire_all()
    assert db.get(Event, event_id) is not None


def test_marker_never_comes_from_the_client(db):
    """Generischer Block-PATCH: eine mitgeschickte Marke wird verworfen, die gespeicherte bleibt."""
    tenant, _template, protocol, _admin = _setup(db)
    begr = _elements(db, protocol.id)[0]
    user = _user(db, tenant)
    other = _user(db, tenant, email="faelscher@example.com")
    read = _create(db, begr, user)
    stored = dict(_block(db, read.id).configuration_snapshot_json)
    forged = {**stored, "created_event": {**stored["created_event"], "user_id": other.user_id}}
    element_routes.patch_protocol_element_block(
        read.id, ProtocolElementBlockUpdate(configuration_snapshot_json=forged), db=db, user=other,
    )
    db.expire_all()
    assert _block(db, read.id).configuration_snapshot_json["created_event"] == stored["created_event"]
    assert _code(lambda: element_routes.delete_protocol_element_block(read.id, with_created_event=True, db=db, user=other)) == (409, "undo_not_available")


def test_origin_shows_protocol_only_to_readers(db):
    tenant, _template, protocol, _admin = _setup(db)
    begr = _elements(db, protocol.id)[0]
    user = _user(db, tenant)
    read = _create(db, begr, user)
    event_public_id = read.created_event.id

    origin = event_routes.get_event_origin(event_public_id, db=db, user=user)
    assert origin.from_protocol and origin.protocol_id == protocol.public_id and origin.title

    # Leser ohne Zugriff auf das (offene) Protokoll: nur «in einem Protokoll»
    reader = _user(db, tenant, role="reader", email="leser@example.com")
    restricted = make_current_user(tenant.id, "reader", user_id=reader.user_id, permissions=frozenset({"meetings.read"}))
    origin = event_routes.get_event_origin(event_public_id, db=db, user=restricted)
    assert origin.from_protocol and origin.protocol_id is None and origin.title is None

    # Fremder Mandant: 404
    stranger = _user(db, make_tenant(db), email="fremd2@example.com")
    assert _code(lambda: event_routes.get_event_origin(event_public_id, db=db, user=stranger))[0] == 404
    # Termin aus dem Kalender: keine Herkunft
    plain = make_event(db, tenant.id, title="Kalender")
    assert not event_routes.get_event_origin(plain.public_id, db=db, user=user).from_protocol


def test_deleting_protocol_keeps_event_without_origin(db):
    tenant, _template, protocol, _admin = _setup(db)
    begr = _elements(db, protocol.id)[0]
    read = _create(db, begr, _user(db, tenant))
    event = _event(db, read.created_event.id)
    # FK ON DELETE SET NULL (Migration 1410)
    fk = db.scalar(text(
        "SELECT confdeltype FROM pg_constraint WHERE conname = 'fk_event_origin_protocol'"
    ))
    assert fk == "n" and event.origin_protocol_id == protocol.id


def test_marker_helpers():
    assert protocol_block_event.strip_internal_config({"a": 1, "created_event": {}}) == {"a": 1}
    assert protocol_block_event.keep_stored_marker({"a": 1, "created_event": {"x": 1}}, {}) == {"a": 1}
    assert protocol_block_event.keep_stored_marker({"a": 1}, {"created_event": {"y": 2}}) == {"a": 1, "created_event": {"y": 2}}
