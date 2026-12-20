"""P6 (hocX 1.18): hitobito übernimmt Kontaktfelder und bildet Rollen auf Funktions-Einträge ab.

- Sparse Fieldsets: nur eingeschaltete Felder (der Parser verwirft Abgeschaltetes auch bei
  ``ignore_fieldsets``).
- Hoheit: ein eingeschaltetes Kontaktfeld ist in hocX gesperrt (409 ``hitobito_managed``), der
  Löschwunsch (``erase_field``) bleibt erlaubt; ein leerer Wert überschreibt nie.
- Rollen → Funktion: je Rollentyp ein gesperrter Eintrag, «Seit» aus ``start_on``, Ende → Journal
  ``valid_to``; Ausschalten gibt die Einträge frei (bleiben stehen). Kreisgebundene Funktions-Liste:
  grosse Zugänge werden zurückgehalten (kein ``circle_member`` ohne Kreis-Recht).
"""
from __future__ import annotations

import dataclasses
import uuid
from datetime import UTC, date, datetime, timedelta

import pytest
from fastapi import HTTPException
from sqlalchemy import func, select

from app.api.routes import hitobito_sources as hitobito_routes
from app.core.permissions import P
from app.models import Circle, CircleMember, ListAssignment, ListDefinition, ListEntry
from app.models.connection_entities import IntegrationConnection
from app.schemas.hitobito import HitobitoPersonFieldsUpdate, HitobitoRolesToFunctionUpdate
from app.services import circle_source_service, list_columns, list_profile_service, person_contact_service
from app.services.connections.hitobito import fake as hitobito_fake
from tests.factories import make_app_user, make_current_user, make_tenant
from tests.test_connections_hitobito import GROUPS, LEADERS, TODAY, _admin, _create, _person, _sync, server  # noqa: F401

CHILD = "Group::ChildGroup::Child"


def _conn(db, tenant_id) -> IntegrationConnection:
    return db.scalar(select(IntegrationConnection).where(IntegrationConnection.tenant_id == tenant_id))


def _enable_fields(db, user, connection_id, **flags):
    return hitobito_routes.update_hitobito_person_fields(
        connection_id, HitobitoPersonFieldsUpdate(**flags), db=db, user=user,
    )


def _enable_roles(db, user, connection_id, *, enabled=True, include=None, merge=None, confirm_circle=False):
    return hitobito_routes.update_hitobito_roles_to_function(
        connection_id, HitobitoRolesToFunctionUpdate(enabled=enabled, include=include or [], merge=merge or {}, confirm_circle=confirm_circle),
        db=db, user=user,
    )


def _proof(user):
    return dataclasses.replace(user, mfa_verified=True, auth_time=datetime.now(UTC))


# ── Kontaktfelder ─────────────────────────────────────────────────────────


def test_disabled_fields_are_discarded_even_when_instance_ignores_fieldsets(server, db):
    """person_fields aus → nichts übernommen, auch wenn die Instanz alle Attribute liefert."""
    server.ignore_fieldsets = True
    server.people[1].nickname = "Leni"
    tenant = make_tenant(db)
    user = _admin(db, tenant)
    _create(db, user)
    connection = _conn(db, tenant.id)
    _sync(db, user, connection.id)
    lena = _person(db, tenant.id, "Lena", "Sommer")
    contact = person_contact_service.get_contact(db, tenant.id, lena.id)
    assert contact.nickname is None
    assert contact.street is None and contact.birthdate is None


def test_enabled_fields_are_applied(server, db):
    server.people[1].nickname = "Leni"
    server.people[1].phone_numbers = [("+41 31 111 22 33", "Festnetz"), ("079 222 33 44", "Mobil")]
    tenant = make_tenant(db)
    user = _admin(db, tenant)
    _create(db, user)
    connection = _conn(db, tenant.id)
    _enable_fields(db, user, connection.id, nickname=True, address=True, phone=True, birthdate=True)
    _sync(db, user, connection.id)
    lena = _person(db, tenant.id, "Lena", "Sommer")
    contact = person_contact_service.get_contact(db, tenant.id, lena.id)
    assert contact.nickname == "Leni"
    assert contact.street == "Musterweg 3"
    assert contact.zip == "3000" and contact.town == "Bern" and contact.country == "CH"
    assert contact.phone_mobile == "+41792223344"  # Mobile → phone_mobile (P1-Normalisierung)
    assert contact.phone_other == "+41311112233"  # erste andere → phone_other
    assert contact.birthdate == date(2012, 4, 1)


def test_empty_value_never_overwrites(server, db):
    tenant = make_tenant(db)
    user = _admin(db, tenant)
    _create(db, user)
    connection = _conn(db, tenant.id)
    _enable_fields(db, user, connection.id, address=True)
    _sync(db, user, connection.id)
    lena = _person(db, tenant.id, "Lena", "Sommer")
    assert person_contact_service.get_contact(db, tenant.id, lena.id).street == "Musterweg 3"
    # hitobito liefert keine Adresse mehr → der hocX-Wert bleibt stehen
    for person in server.people.values():
        person.street = person.housenumber = person.zip_code = person.town = person.country = None
    _sync(db, user, connection.id)
    assert person_contact_service.get_contact(db, tenant.id, lena.id).street == "Musterweg 3"


@pytest.mark.parametrize("source", ["self", "manual", "import"])
def test_managed_contact_field_blocks_hocx_write(server, db, source):
    tenant = make_tenant(db)
    user = _admin(db, tenant)
    _create(db, user)
    connection = _conn(db, tenant.id)
    _enable_fields(db, user, connection.id, address=True)
    _sync(db, user, connection.id)
    lena = _person(db, tenant.id, "Lena", "Sommer")
    with pytest.raises(HTTPException) as exc:
        person_contact_service.update(db, tenant_id=tenant.id, user_id=lena.id, values={"street": "Andere 9"}, actor=user, source=source)
    assert exc.value.detail["code"] == "hitobito_managed"
    assert "street" in exc.value.detail["fields"]
    # ein nicht übernommenes Feld bleibt frei
    person_contact_service.update(db, tenant_id=tenant.id, user_id=lena.id, values={"phone_mobile": "079 000 00 00"}, actor=user, source=source)


def test_erase_field_stays_allowed_as_deletion_request(server, db):
    tenant = make_tenant(db)
    user = _admin(db, tenant)
    _create(db, user)
    connection = _conn(db, tenant.id)
    _enable_fields(db, user, connection.id, address=True)
    _sync(db, user, connection.id)
    lena = _person(db, tenant.id, "Lena", "Sommer")
    # Löschbegehren ist erlaubt (der nächste Abgleich übernimmt neu)
    person_contact_service.erase_field(db, tenant_id=tenant.id, user_id=lena.id, field="street", actor=user)
    assert person_contact_service.get_contact(db, tenant.id, lena.id).street is None


# ── Rollen → Funktion ──────────────────────────────────────────────────────


def _function_entries(db, tenant_id):
    definition = list_profile_service.function_list(db, tenant_id)
    assert definition is not None
    entries = db.scalars(select(ListEntry).where(ListEntry.list_definition_id == definition.id, ListEntry.source == "hitobito")).all()
    return definition, list(entries)


def test_roles_become_managed_function_entries_with_since(server, db):
    tenant = make_tenant(db)
    user = _admin(db, tenant)
    _create(db, user)
    connection = _conn(db, tenant.id)
    _enable_roles(db, user, connection.id, enabled=True)
    _sync(db, user, connection.id)
    definition, entries = _function_entries(db, tenant.id)
    assert entries, "je gezähltem Rollentyp ein Eintrag"
    leader = next(e for e in entries if e.source_key.endswith("Group::Flock::Leader"))
    assert leader.source == "hitobito" and leader.source_key.startswith(f"{connection.id}:")
    responsible = list_columns.responsible_column(definition)
    lena = _person(db, tenant.id, "Lena", "Sommer")
    assert lena.id in leader.values_json[responsible.key]["participant_ids"]
    row = db.scalar(select(ListAssignment).where(
        ListAssignment.list_entry_id == leader.id, ListAssignment.user_id == lena.id, ListAssignment.valid_to.is_(None)))
    assert row is not None and row.valid_from == date(2023, 8, 15)  # «Seit» aus start_on


def test_ending_role_closes_journal(server, db):
    tenant = make_tenant(db)
    user = _admin(db, tenant)
    _create(db, user)
    connection = _conn(db, tenant.id)
    _enable_roles(db, user, connection.id, enabled=True)
    _sync(db, user, connection.id)
    definition = list_profile_service.function_list(db, tenant.id)
    lena = _person(db, tenant.id, "Lena", "Sommer")
    # Rolle gestern beendet → heute nicht mehr aktiv → Eintrag verliert die Person, Journal schliesst
    server.delete_role(1, alumni=False)
    _sync(db, user, connection.id)
    row = db.scalar(select(ListAssignment).where(
        ListAssignment.list_definition_id == definition.id, ListAssignment.user_id == lena.id,
        ListAssignment.label_text.is_not(None)).order_by(ListAssignment.id.desc()))
    assert row is not None and row.valid_to is not None  # beendet, Verlauf bleibt


def test_disable_frees_entries_but_keeps_them(server, db):
    tenant = make_tenant(db)
    user = _admin(db, tenant)
    _create(db, user)
    connection = _conn(db, tenant.id)
    _enable_roles(db, user, connection.id, enabled=True)
    _sync(db, user, connection.id)
    _, entries = _function_entries(db, tenant.id)
    assert entries
    _enable_roles(db, user, connection.id, enabled=False)
    definition = list_profile_service.function_list(db, tenant.id)
    db.expire_all()
    remaining = db.scalars(select(ListEntry).where(ListEntry.list_definition_id == definition.id)).all()
    assert remaining, "Einträge bleiben stehen"
    assert all(entry.source is None and entry.source_key is None for entry in remaining), "Herkunft ist frei"


def test_excluded_and_merged_role_types(server, db):
    tenant = make_tenant(db)
    user = _admin(db, tenant)
    _create(db, user)
    connection = _conn(db, tenant.id)
    # nur zwei Typen zählen und auf ein Ziel zusammenlegen
    _enable_roles(db, user, connection.id, enabled=True, include=["Group::Flock::Leader", "Group::Flock::President"],
                  merge={"Group::Flock::President": "Group::Flock::Leader"})
    _sync(db, user, connection.id)
    _, entries = _function_entries(db, tenant.id)
    keys = {entry.source_key.split(":", 1)[1] for entry in entries}
    assert keys == {"Group::Flock::Leader"}  # President in Leader zusammengelegt, übrige ausgeschlossen
    definition = list_profile_service.function_list(db, tenant.id)
    responsible = list_columns.responsible_column(definition)
    people = entries[0].values_json[responsible.key]["participant_ids"]
    lena = _person(db, tenant.id, "Lena", "Sommer")
    pia = _person(db, tenant.id, "Pia", "Keller")
    assert lena.id in people and pia.id in people


def test_p10_endpoints_reject_managed_entry(server, db):
    """entry_is_managed sperrt die P10-Verlaufspflege (Regressionstest gegen P10-Endpunkte)."""
    tenant = make_tenant(db)
    user = _admin(db, tenant)
    _create(db, user)
    connection = _conn(db, tenant.id)
    _enable_roles(db, user, connection.id, enabled=True)
    _sync(db, user, connection.id)
    definition, entries = _function_entries(db, tenant.id)
    leader = next(e for e in entries if e.source_key.endswith("Group::Flock::Leader"))
    lena = _person(db, tenant.id, "Lena", "Sommer")
    with pytest.raises(HTTPException) as exc:
        list_profile_service.add_history(
            db, user, definition.public_id, person_id=lena.public_id, entry_id=leader.public_id, free_label=None,
            valid_from=date(2020, 1, 1), valid_to=date(2020, 6, 1), note=None,
        )
    assert exc.value.detail["code"] == "entry_managed"


# ── Kreise ──────────────────────────────────────────────────────────────────


def _many_children(server):
    """11 Kinder in Gruppe 101 (> MASS_LIMIT), damit ein Abgleich den Kreis überfüllt."""
    for extra in range(40, 46):
        server.people[extra] = hitobito_fake.FakePerson(extra, f"Kind{extra}", "Neu", f"kind{extra}@example.org")
        server.add_role(extra, 101, CHILD, start_on=date(2024, 8, 20))


def _bind_function_circle(db, user, tenant_id):
    definition = list_profile_service.ensure_function_list(db, tenant_id)
    responsible = list_columns.responsible_column(definition)
    circle = Circle(tenant_id=tenant_id, name="Kinder-Kreis")
    db.add(circle)
    db.flush()
    circle_source_service.bind_column(db, _proof(user), circle, list_id=definition.public_id,
                                      person_column=responsible.key, filter_column=None, filter_value=None)
    return definition, circle


def test_circle_bound_holds_mass_sync_and_manager_applies(server, db):
    from app.services.connections.hitobito import people as hitobito_people

    _many_children(server)
    tenant = make_tenant(db)
    user = _admin(db, tenant)
    _create(db, user, types=[CHILD])
    connection = _conn(db, tenant.id)
    _bind_function_circle(db, user, tenant.id)
    _enable_roles(db, user, connection.id, enabled=True, include=[CHILD], confirm_circle=True)
    # Unbeaufsichtigter Abgleich (actor=None): mehr als zehn neue Zugänge → zurückgehalten.
    hitobito_people.run(db, connection, actor=None)
    db.commit()
    members = db.scalar(select(func.count()).select_from(CircleMember).where(
        CircleMember.source_id.is_not(None), CircleMember.tenant_id == tenant.id)) or 0
    assert members == 0, "mehr als zehn Zugänge ohne Kreis-Recht werden zurückgehalten"
    # Eine kreisberechtigte Person gleicht selbst ab → Übernahme (Muster #438).
    hitobito_people.run(db, connection, actor=_proof(user))
    db.commit()
    members = db.scalar(select(func.count()).select_from(CircleMember).where(CircleMember.tenant_id == tenant.id)) or 0
    assert members >= 11


def test_enable_roles_on_circle_bound_requires_confirmation(server, db):
    tenant = make_tenant(db)
    user = _admin(db, tenant)
    _create(db, user, types=[CHILD])
    connection = _conn(db, tenant.id)
    _bind_function_circle(db, user, tenant.id)
    with pytest.raises(HTTPException) as exc:
        _enable_roles(db, user, connection.id, enabled=True, include=[CHILD], confirm_circle=False)
    assert exc.value.detail["code"] == "circle_confirmation_required"


def test_tenant_isolation(server, db):
    tenant_a = make_tenant(db)
    user_a = _admin(db, tenant_a)
    _create(db, user_a)
    _enable_roles(db, user_a, _conn(db, tenant_a.id).id, enabled=True)
    _sync(db, user_a, _conn(db, tenant_a.id).id)
    tenant_b = make_tenant(db)
    # Organisation B hat keine hitobito-Einträge
    fl_b = list_profile_service.ensure_function_list(db, tenant_b.id)
    db.flush()
    managed_b = db.scalars(select(ListEntry).where(ListEntry.list_definition_id == fl_b.id, ListEntry.source == "hitobito")).all()
    assert not managed_b
