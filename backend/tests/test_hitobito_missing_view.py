"""«Fehlen im letzten Abruf» (1.13): Verknüpfte Personen, die im letzten Abruf fehlten, mit
«zuletzt gesehen» und wann der Austritt übernommen wird. Rechte und Mandantentrennung wie die
übrigen Verknüpfungs-Routen."""

from __future__ import annotations

import uuid
from datetime import timedelta

import pytest
from fastapi import HTTPException

from app.api.routes import hitobito_sources as hitobito_routes
from app.core.permissions import P
from app.models.connection_entities import IntegrationConnection
from app.schemas.hitobito import HitobitoDecisionIn
from tests.factories import make_app_user, make_current_user, make_tenant
from tests.test_connections_hitobito import TODAY, _admin, _create, _setup, _sync, server  # noqa: F401 - Fixture


def _missing(db, user, connection_id):
    return hitobito_routes.list_hitobito_people(connection_id, state="missing", offset=0, limit=50, db=db, user=user)


def test_missing_lists_absent_person_until_exit_is_taken_over(db, server):
    tenant, user, connection_id = _setup(db, server)
    assert _missing(db, user, connection_id).total == 0
    # Ohne Austritt-Rolle sieht der Token die Person nicht mehr: Rückfall nach zwei Läufen
    server.delete_role(4, alumni=False)
    server.advance(1)
    _sync(db, user, connection_id)
    page = _missing(db, user, connection_id)
    assert page.total == 1
    item = page.items[0]
    assert item.person is not None and item.person.display_name == "Kai Frei"
    assert item.last_seen_on == TODAY and item.missing_runs == 1 and item.exit_status == "next_sync"
    db.expire_all()
    assert item.exit_expected_at == db.get(IntegrationConnection, connection_id).next_sync_at
    # keine Werte aus der Mitgliederdatenbank (nur Anzeigename aus hocX, Nummer, Link)
    assert set(item.model_dump()) == {
        "id", "state", "external_id", "person", "url", "updated_at", "last_seen_on", "missing_runs", "exit_status", "exit_expected_at",
    }
    server.advance(1)
    _sync(db, user, connection_id)
    assert _missing(db, user, connection_id).total == 0


def test_missing_admin_waits_for_confirmation(db, server):
    tenant = make_tenant(db, f"Fehlen {uuid.uuid4().hex[:6]}")
    user = _admin(db, tenant)
    pia = make_app_user(db, "pia.keller@example.org", first_name="Pia", last_name="Keller", tenant_id=tenant.id, role_code="admin")
    connection_id = _create(db, user, decisions=[HitobitoDecisionIn(external_id="3", action="link", participant_id=pia.public_id)]).connection.id
    server.delete_role(3)
    server.advance(1)
    _sync(db, user, connection_id)
    item = _missing(db, user, connection_id).items[0]
    assert item.exit_status == "confirmation" and item.exit_expected_at is None
    assert item.last_seen_on == TODAY


def test_missing_shows_paused_when_sync_is_paused(db, server):
    tenant, user, connection_id = _setup(db, server)
    server.delete_role(4, alumni=False)
    server.advance(1)
    _sync(db, user, connection_id)
    connection = db.get(IntegrationConnection, connection_id)
    connection.status, connection.next_sync_at = "paused", None
    db.commit()
    assert _missing(db, user, connection_id).items[0].exit_status == "paused"


def test_missing_requires_permissions_and_own_tenant(db, server):
    tenant, user, connection_id = _setup(db, server)
    reader = make_current_user(tenant.id, user_id=user.user_id, permissions=frozenset({str(P.INTEGRATIONS_MANAGE)}))
    with pytest.raises(HTTPException) as error:
        _missing(db, reader, connection_id)
    assert error.value.status_code == 403
    other = make_tenant(db, f"Fremd {uuid.uuid4().hex[:6]}")
    with pytest.raises(HTTPException) as error:
        _missing(db, _admin(db, other), connection_id)
    assert error.value.status_code == 404


def test_exit_later_than_today_is_not_missing(db, server):
    """Künftiges Austrittsdatum: Person ist im Abruf, fehlt also nicht."""
    tenant, user, connection_id = _setup(db, server)
    server.end_roles(2, TODAY + timedelta(days=30), alumni=False)
    _sync(db, user, connection_id)
    assert _missing(db, user, connection_id).total == 0
