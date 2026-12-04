"""Austritte aus hitobito (Fix 1.12.2): Szenarien nach dem öffentlichen hitobito-/hitobito_jubla-Code.

Meldung: In jubla.db ist eine Person ausgetreten («Mitglieder (21)»), hocX zeigte nach einem
erfolgreichen Abgleich weiter 22 verknüpfte Personen und keinen Austritt. Ursachen und Belege:

- ``Role#destroy`` (hitobito ``app/models/role.rb``) beendet eine Rolle rückwirkend auf **gestern**.
  Löscht die Schar die Rolle am Tag des letzten Abgleichs *nach* dem Lauf, liegt ``end_on`` vor
  ``last_seen_on``; die Nachfrage ``filter[active][eq]=last_seen_on`` fand nichts und der Austritt
  wartete zwei weitere Läufe (bei täglichem Abgleich: ein bis zwei Tage ohne Hinweis).
- Jubla legt danach ``Group::Flock::Alumnus`` in derselben Gruppe an (``alumnus_manager.rb``);
  zählt eine (alte/gespeicherte) Auswahl diesen Typ, bliebe die Person für immer «aktiv».
- Der Default-Scope liefert nur heute aktive Rollen; künftige/beendete Rollen zählen auch dann
  nicht, wenn ein Server sie trotzdem schickt.
- «Verknüpfte Personen» zählte Ausgetretene mit; neu: ``exited`` und ``missing``.
"""

from __future__ import annotations

from datetime import timedelta

from sqlalchemy import select

from app.models.connection_entities import IntegrationConnection, IntegrationPersonLink
from app.services.connections.hitobito import fake as hitobito_fake
from app.services.connections.hitobito import people as hitobito
from tests.test_connections_hitobito import LEADERS, TODAY, _person, _setup, _sync, server  # noqa: F401 - Fixture


def _link(db, tenant_id, person):
    db.expire_all()
    return db.scalar(select(IntegrationPersonLink).where(
        IntegrationPersonLink.tenant_id == tenant_id, IntegrationPersonLink.app_user_id == person.id,
    ))


def _counts(db, connection_id):
    db.expire_all()
    return hitobito.counts(db, db.get(IntegrationConnection, connection_id))


def test_role_deleted_after_sync_on_same_day_exits_on_next_run(db, server):
    """Hauptursache: end_on = gestern liegt vor dem letzten Sichttag."""
    tenant, user, connection_id = _setup(db, server)
    # Abgleich am Morgen (last_seen_on = TODAY), am Nachmittag «Rolle löschen» in jubla.db
    server.delete_role(2)
    tim_role = next(role for role in server.roles if role.person_id == 2 and role.type == "Group::Flock::CampLeader")
    assert tim_role.end_on == TODAY - timedelta(days=1)
    assert any(role.person_id == 2 and role.type == "Group::Flock::Alumnus" for role in server.roles)
    server.advance(1)
    result = _sync(db, user, connection_id)
    tim = _person(db, tenant.id, "Tim", "Berger")
    assert tim.left_at == TODAY - timedelta(days=1)
    assert result.deleted == 1
    counts = _counts(db, connection_id)
    # Verknüpfung bleibt (Wiedereintritt), Anzeige «davon ausgetreten»
    assert counts["exited"] == 1 and counts["missing"] == 0 and counts["linked"] >= 1


def test_role_deleted_days_after_last_sync_exits_with_hitobito_date(db, server):
    tenant, user, connection_id = _setup(db, server)
    server.advance(3)
    server.delete_role(2)
    server.advance(1)
    _sync(db, user, connection_id)
    assert _person(db, tenant.id, "Tim", "Berger").left_at == TODAY + timedelta(days=2)


def test_stored_selection_with_alumnus_types_never_keeps_leavers(db, server):
    """Auswahl mit Austritt-Rolle/Ehemaligenverein (Altbestand, von Hand) zählt diese nie."""
    tenant, user, connection_id = _setup(db, server)
    connection = db.get(IntegrationConnection, connection_id)
    config = dict(connection.config)
    config["role_types"] = [*config["role_types"], "Group::Flock::Alumnus", "Group::FlockAlumnusGroup::Member", "Group::Flock::DispatchAddress"]
    config["group_ids"] = [*config["group_ids"], "104"]
    connection.config = config
    db.commit()
    server.advance(2)
    server.delete_role(2)
    server.advance(1)
    _sync(db, user, connection_id)
    assert _person(db, tenant.id, "Tim", "Berger").left_at == TODAY + timedelta(days=1)
    # Udo (nur Austritt-Rolle) und die Versandadresse werden nie übernommen
    assert _person(db, tenant.id, "Udo", "Ausgetreten") is None
    assert _person(db, tenant.id, "Familie", "Post") is None
    queries = [request.query.get("filter[type][eq]") or "" for request in server.requests if request.path == "/api/roles"]
    assert queries and not any("Alumnus" in query or "DispatchAddress" in query for query in queries[-3:])


def test_inactive_roles_sent_by_server_never_count(db, server, monkeypatch):
    """Server liefert (abweichend vom Default-Scope) auch beendete und künftige Rollen."""
    tenant, user, connection_id = _setup(db, server)
    server.people[40] = hitobito_fake.FakePerson(40, "Fritz", "Zukunft", "fritz.zukunft@example.org")
    server.add_role(40, 100, "Group::Flock::Leader", start_on=TODAY + timedelta(days=30))
    server.end_roles(2, TODAY + timedelta(days=1))
    server.advance(4)
    monkeypatch.setattr(hitobito_fake.FakeHitobito, "_active", lambda self, role, on: True)
    _sync(db, user, connection_id)
    assert _person(db, tenant.id, "Fritz", "Zukunft") is None
    assert _person(db, tenant.id, "Tim", "Berger").left_at == TODAY + timedelta(days=1)


def test_other_counted_role_keeps_person_active(db, server):
    """Ursache (b) ist kein Fehler: bleibt eine gezählte Rolle (z. B. Leitung einer Kindergruppe),
    bleibt die Person aktiv - auch wenn sie in der Schar unter «Mitglieder» fehlt."""
    tenant, user, connection_id = _setup(db, server)
    server.add_role(2, 101, "Group::ChildGroup::Leader", start_on=TODAY - timedelta(days=60))
    _sync(db, user, connection_id)
    server.advance(1)
    server.delete_role(2, group_id=100)
    server.advance(1)
    _sync(db, user, connection_id)
    tim = _person(db, tenant.id, "Tim", "Berger")
    assert tim.left_at is None
    assert [role["type"] for role in _link(db, tenant.id, tim).roles_json] == ["Group::ChildGroup::Leader"]


def test_end_on_today_is_exit_today_and_still_member(db, server):
    tenant, user, connection_id = _setup(db, server)
    server.end_roles(2, TODAY + timedelta(days=1))
    server.advance(1)
    _sync(db, user, connection_id)
    tim = _person(db, tenant.id, "Tim", "Berger")
    # am Austrittstag selbst noch Mitglied (has_left vergleicht mit dem echten Datum, daher über counts)
    assert tim.left_at == TODAY + timedelta(days=1)
    assert _counts(db, connection_id)["exited"] == 0


def test_future_termination_is_taken_over_in_advance(db, server):
    tenant, user, connection_id = _setup(db, server)
    server.end_roles(2, TODAY + timedelta(days=30), alumni=False)
    _sync(db, user, connection_id)
    assert _person(db, tenant.id, "Tim", "Berger").left_at == TODAY + timedelta(days=30)


def test_invisible_leaver_falls_back_after_two_runs_and_counts_missing(db, server):
    """Ohne Austritt-Rolle (z. B. Rolle jünger als 7 Tage, andere Verbände) sieht der Token die
    Person nicht mehr: Rückfall nach zwei Läufen, dazwischen «fehlt im letzten Abruf»."""
    tenant, user, connection_id = _setup(db, server)
    server.delete_role(4, alumni=False)
    server.advance(1)
    _sync(db, user, connection_id)
    kai = _person(db, tenant.id, "Kai", "Frei")
    assert kai.left_at is None
    link = _link(db, tenant.id, kai)
    assert link.missing_count == 1 and link.last_seen_on == TODAY
    assert _counts(db, connection_id)["missing"] == 1
    server.advance(1)
    _sync(db, user, connection_id)
    assert _person(db, tenant.id, "Kai", "Frei").left_at == TODAY
    assert _counts(db, connection_id)["missing"] == 0


def test_exit_of_admin_after_deletion_waits_for_confirmation(db, server):
    """(d) Konflikt wird nicht verworfen: er zählt bei «Offene Entscheidungen»."""
    from app.models.connection_entities import IntegrationConflict
    from app.schemas.hitobito import HitobitoDecisionIn
    from tests.factories import make_app_user
    from tests.test_connections_hitobito import _admin, _create
    from tests.factories import make_tenant

    tenant = make_tenant(db, "Bestätigung")
    user = _admin(db, tenant)
    pia = make_app_user(db, "pia.keller@example.org", first_name="Pia", last_name="Keller", tenant_id=tenant.id, role_code="admin")
    connection_id = _create(db, user, decisions=[HitobitoDecisionIn(external_id="3", action="link", participant_id=pia.public_id)]).connection.id
    server.delete_role(3)
    server.advance(1)
    _sync(db, user, connection_id)
    assert _person(db, tenant.id, "Pia", "Keller").left_at is None
    conflict = db.scalar(select(IntegrationConflict).where(IntegrationConflict.connection_id == connection_id, IntegrationConflict.kind == "exit"))
    assert conflict is not None and conflict.external_value == (TODAY - timedelta(days=1)).isoformat()
    assert _counts(db, connection_id)["conflicts"] == 1
    # weitere Läufe behalten den Konflikt (kein stilles Verwerfen)
    server.advance(1)
    _sync(db, user, connection_id)
    assert _counts(db, connection_id)["conflicts"] == 1


def test_lookup_asks_last_seen_day_and_day_before(db, server):
    tenant, user, connection_id = _setup(db, server)
    server.delete_role(2)
    server.advance(1)
    server.requests.clear()
    _sync(db, user, connection_id)
    days = sorted({request.query.get("filter[active][eq]") for request in server.requests
                   if request.path == "/api/roles" and request.query.get("filter[active][eq]")})
    assert days == [(TODAY - timedelta(days=1)).isoformat(), TODAY.isoformat()]
    assert LEADERS  # Auswahl unverändert


def test_exit_lookups_are_capped(db, server, monkeypatch):
    """Security-Review: höchstens MAX_EXIT_REQUESTS Nachfragen je Abgleich, der Rest wartet auf den Rückfall."""
    tenant, user, connection_id = _setup(db, server)
    monkeypatch.setattr(hitobito, "MAX_EXIT_REQUESTS", 1)
    server.delete_role(2)
    server.advance(1)
    server.requests.clear()
    _sync(db, user, connection_id)
    lookups = [request for request in server.requests if request.path == "/api/roles" and request.query.get("filter[active][eq]")]
    assert len(lookups) == 1
    # Neuester Tag (letzter Sichttag) zuerst: end_on liegt davor → hier noch kein Austritt
    assert _person(db, tenant.id, "Tim", "Berger").left_at is None
