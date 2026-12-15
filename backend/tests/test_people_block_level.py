"""Kontaktdaten im Block «Personen anzeigen» stufen das offene Protokoll sofort (hocX 1.17, P4-Folge).

Nutzer-Entscheid 15.12.2026 «Sofort vertraulich, mit Hinweis»: ``classification_min`` wird beim
Speichern nachgeführt (Session-Hook ``services/protocol_contact_level.py`` →
``protocol_classification.sync_contact_level``). Alle Lesewege lesen ``GREATEST(classification,
classification_min)``: Einzelabfrage, Liste/Suche (``ProtocolReadScope``, auch als SQL), PDF
(``level_missing``), Connector/Assistent (gekürzter Benutzer, Suchindex-Policy) und Postfach.
"""
from __future__ import annotations

import dataclasses

from sqlalchemy import select, text

from app.api.routes import protocol_elements as element_routes
from app.core.permissions import P
from app.documents.permissions import level_missing
from app.models import Protocol, ProtocolElementBlock
from app.services import content_access, people_block_service, protocol_classification
from app.services.access_service import AccessService
from tests.test_people_block import _create, _settings, _user, org  # noqa: F401 - Fixture

access = AccessService()
# Liest auch Entwürfe, Rolle bis «intern»
READER = frozenset({P.MEETINGS_READ, P.MEETINGS_READ_DRAFTS})


def _level(db, protocol_id: int) -> int:
    row = db.execute(select(Protocol.classification, Protocol.classification_min).where(Protocol.id == protocol_id)).one()
    return content_access.effective_level(row.classification, row.classification_min)


def _reader_sees(db, user, protocol_id: int) -> dict[str, bool]:
    scope = access.protocol_read_scope(db, user)
    in_sql = protocol_id in set(db.scalars(select(Protocol.id).where(Protocol.id == protocol_id, scope.condition(Protocol))))
    fragment, params = scope.sql_fragment("p")
    in_fragment = protocol_id in set(db.execute(
        text("SELECT p.id FROM protocol p WHERE p.id = :id" + fragment), {"id": protocol_id, **params},  # sql-ok: Fragment aus ProtocolReadScope
    ).scalars())
    return {
        "single": access.can_read_protocol(db, user, protocol_id),
        "list": in_sql,
        "search": in_fragment,
        "pdf": level_missing(user, _level(db, protocol_id)) is None,
    }


def test_open_protocol_with_contacts_hidden_from_reader_without_clearance(db, org):
    reader = dataclasses.replace(_user(org.tenant.id, READER), max_classification=content_access.INTERNAL)
    protocol_id = org.protocol.id
    assert org.protocol.status != protocol_classification.FINAL_PROTOCOL_STATUS
    assert all(_reader_sees(db, reader, protocol_id).values())

    block = _create(db, org, org.admin, {"columns": ["phone"]})
    db.commit()
    # Sofort, nicht erst beim Abschluss
    assert _level(db, protocol_id) == content_access.CONFIDENTIAL
    assert not any(_reader_sees(db, reader, protocol_id).values())
    # Connector/Assistent: gekürzter Benutzer ohne MFA-Nachweis liest höchstens «intern»; die
    # RESTRICTIVE-Policy des Suchindex prüft dieselbe Stufe in SQL
    assert access.protocol_read_scope(db, org.admin_no_mfa).max_level == content_access.INTERNAL
    assert not db.scalar(
        text("SELECT GREATEST(p.classification, p.classification_min) <= 1 FROM protocol p WHERE p.id = :id"), {"id": protocol_id},
    )
    # Wer «vertraulich» liest (MFA), sieht es weiter
    assert access.can_read_protocol(db, org.admin, protocol_id)
    info = protocol_classification.info(db, org.admin, db.get(Protocol, protocol_id))
    assert info.level == content_access.CONFIDENTIAL and "person_contacts" in info.reasons

    # Kontaktspalten entfernen: Stufe fällt zurück, das Protokoll ist wieder lesbar
    _settings(db, org, block, org.admin, columns=[])
    db.expire_all()
    assert _level(db, protocol_id) == content_access.INTERNAL
    assert all(_reader_sees(db, reader, protocol_id).values())


def test_manual_level_and_images_keep_level_up(db, org):
    protocol = org.protocol
    protocol.classification = content_access.CONFIDENTIAL
    db.commit()
    block = _create(db, org, org.admin, {"columns": ["address"]})
    db.commit()
    _settings(db, org, block, org.admin, columns=[])
    db.expire_all()
    row = db.get(Protocol, protocol.id)
    # Gewählte Stufe bleibt, Mindeststufe fällt zurück
    assert row.classification == content_access.CONFIDENTIAL and row.classification_min == content_access.PUBLIC


def test_level_from_earlier_close_holds(db, org):
    """Wieder geöffnetes Protokoll mit Mindeststufe aus einem früheren Abschluss - auch wenn der letzte
    Abschluss keinen Grund mehr festhielt (``classification_content`` = 0, «senkt nie»): Kontaktspalten
    hinzufügen und entfernen senkt die Mindeststufe nicht."""
    protocol = org.protocol
    protocol.classification_content = content_access.PUBLIC
    protocol.classification_min = content_access.CONFIDENTIAL
    db.commit()
    block = _create(db, org, org.admin, {"columns": ["phone"]})
    db.commit()
    _settings(db, org, block, org.admin, columns=[])
    db.expire_all()
    assert db.get(Protocol, protocol.id).classification_min == content_access.CONFIDENTIAL


def test_falls_back_to_level_before_raise_with_audit(db, org):
    protocol = org.protocol
    protocol.classification_min = content_access.INTERNAL
    db.commit()
    block = _create(db, org, org.admin, {"columns": ["phone"]})
    db.commit()
    assert db.get(Protocol, protocol.id).classification_min == content_access.CONFIDENTIAL
    _settings(db, org, block, org.admin, columns=[])
    db.expire_all()
    assert db.get(Protocol, protocol.id).classification_min == content_access.INTERNAL
    actions = db.execute(text(
        "SELECT action, details_json FROM audit_log WHERE entity_type = 'protocol' AND entity_id = :p "
        "AND action LIKE 'protocol.classification_min_%' ORDER BY id"
    ), {"p": protocol.id}).all()
    assert [(row.action, row.details_json["before"], row.details_json["level"]) for row in actions] == [
        (protocol_classification.RAISED_ACTION, 1, 2), (protocol_classification.RESTORED_ACTION, 2, 1),
    ]


def test_deleting_contact_block_lowers_and_names_never_raise(db, org):
    names = _create(db, org, org.editor, {"columns": ["nickname"]})
    db.commit()
    assert _level(db, org.protocol.id) == content_access.INTERNAL
    block = _create(db, org, org.admin, {"columns": ["birthdate"]})
    db.commit()
    assert db.get(Protocol, org.protocol.id).classification_min == content_access.CONFIDENTIAL
    element_routes.delete_protocol_element_block(block.public_id, db=db, user=org.admin)
    db.expire_all()
    assert db.get(Protocol, org.protocol.id).classification_min == content_access.PUBLIC
    assert db.get(ProtocolElementBlock, names.id) is not None


def test_removing_columns_drops_undo_with_contacts(db, org):
    """«Daten aktualisieren» legt einen Schritt «Rückgängig» an; enthält er Kontaktdaten, verschwindet er
    mit den Kontaktspalten - sonst hielte die frühere Momentaufnahme die Stufe oben."""
    block = _create(db, org, org.admin, {"columns": ["phone"]})
    db.commit()
    element_routes.refresh_block_list_snapshot(block.public_id, db=db, user=org.admin)
    db.refresh(block)
    assert block.configuration_snapshot_json["list_snapshot"].get("previous") is not None
    _settings(db, org, block, org.admin, columns=[])
    db.expire_all()
    block = db.get(ProtocolElementBlock, block.id)
    assert block.configuration_snapshot_json["list_snapshot"].get("previous") is None
    assert db.get(Protocol, org.protocol.id).classification_min == content_access.PUBLIC


def test_savepoint_rollback_keeps_pending_sync(db, org):
    """Ein zurückgerollter Savepoint verwirft die Vormerkung früherer Änderungen nicht: die
    Kontaktspalte bekommt ihre Stufe trotzdem beim Commit."""
    from app.services import protocol_contact_level

    block = _create(db, org, org.editor)
    db.commit()
    block.configuration_snapshot_json = {**block.configuration_snapshot_json, "people_columns": ["phone"]}
    db.flush()
    assert db.info.get(protocol_contact_level._KEY)
    savepoint = db.begin_nested()
    savepoint.rollback()
    assert db.info.get(protocol_contact_level._KEY)
    db.commit()
    db.expire_all()
    assert db.get(Protocol, org.protocol.id).classification_min == content_access.CONFIDENTIAL


def test_reader_counts_follow_the_reading_circle(db, org):
    """1.18: Hinweis «N von M im Lesekreis können es lesen» - nur Zahlen, ohne Lesekreis keine Angabe."""
    from app.models import Circle, CircleMember
    from tests.factories import make_app_user

    assert people_block_service.reader_counts(db, org.tenant.id, org.protocol.id) is None
    circle = Circle(tenant_id=org.tenant.id, name="Vorstand-Leser")
    db.add(circle)
    db.flush()
    member = make_app_user(db, "leser-1-18@example.com", tenant_id=org.tenant.id, first_name="Lea", last_name="Leser")
    db.add(CircleMember(tenant_id=org.tenant.id, circle_id=circle.id, kind="user", user_id=member.id))
    org.protocol.reading_circle_id = circle.id
    db.commit()
    # Standardrolle «reader»: höchstens «intern» und kein zweiter Faktor → Mitglied, aber nicht bereit
    assert people_block_service.reader_counts(db, org.tenant.id, org.protocol.id) == {"total": 1, "ready": 0, "circle": "Vorstand-Leser"}
