"""Anlässe und Lager aus hitobito (hocX 1.12) gegen die nachgebaute Instanz (fake.py, fake_events.py).

Schwerpunkte: Abruf mit Paginierung, Bereich «Anlässe» fehlt (klare Meldung), Meldung in der
Glocke, Entscheide (neu/verknüpfen/ignorieren/wieder aufnehmen), Zuordnung inkl. Anzahlen (alle
Teilnahmen, auch Gäste und nicht verknüpfte), Personenlisten nur mit verknüpften Mitgliedern,
keine Personendaten aus hitobito im Speicher, Sperre «Verwaltet über hitobito», laufender Abgleich,
abgesagt/gelöscht nie still löschen, Aufheben/Wieder verknüpfen, Regel fürs Folgejahr (inkl.
automatisch), Termin in hocX gelöscht, Fremd-Mandant, Rechte, RLS.
"""

from __future__ import annotations

import json
import uuid
from datetime import date, time

import pytest
from fastapi import HTTPException
from pydantic import SecretStr
from sqlalchemy import select

from app.api.routes import events as event_routes
from app.api.routes import external_sources as routes
from app.api.routes import hitobito_events as event_link_routes
from app.api.routes import hitobito_sources as hitobito_routes
from app.core.config import settings
from app.core.permissions import P
from app.models import InboxItem
from app.models.entities import AppUser, Event
from app.models.hitobito_event_entities import HitobitoEventLink, HitobitoEventRule
from app.schemas.event import EventUpdate
from app.schemas.hitobito import HitobitoConnectionCreate, HitobitoSelectionIn
from app.services.cloud_import.fake_http import FakeTransport
from app.services.cloud_import.http import HostPolicy, SafeHttpClient
from app.services.connections import sync as base_sync
from app.services.connections.hitobito import api as hitobito_api
from app.services.connections.hitobito import events as hitobito_events
from app.services.connections.hitobito import fake as hitobito_fake
from app.services.connections.hitobito import fake_events, instances
from tests.factories import make_app_user, make_current_user, make_tenant

TODAY = date(2026, 6, 1)
TOKEN = hitobito_fake.FAKE_TOKEN
LEADERS = [
    "Group::ChildGroup::GroupAdmin", "Group::ChildGroup::Leader", "Group::Flock::CampLeader", "Group::Flock::GroupAdmin",
    "Group::Flock::Guide", "Group::Flock::Leader", "Group::Flock::President", "Group::Flock::Treasurer",
]
CAMP_ROLES = {
    "kind:leader": event_link_routes.RoleTargetIn(people="leadership_ids"),
    "kind:participant": event_link_routes.RoleTargetIn(people="participant_ids", count="spezial_count1"),
    "kind:helper": event_link_routes.RoleTargetIn(count="spezial_count2"),
}


@pytest.fixture
def server(monkeypatch):
    fake = hitobito_fake.jubla_schar(today=TODAY)
    fake_events.seed(fake)
    monkeypatch.setattr(settings, "hitobito_enabled", True)
    monkeypatch.setattr(settings, "hitobito_extra_hosts", "")
    monkeypatch.setattr(settings, "connections_secret_key", "test-connections-secret-key-0123456789abcdef")
    monkeypatch.setattr(settings, "connections_secret_key_previous", "")

    def client_for(host):
        if not instances.is_allowed(host):
            raise hitobito_api.InvalidSourceData("instance_not_allowed")
        return SafeHttpClient(HostPolicy(api_hosts=frozenset({host})), transport=FakeTransport(fake.handle))

    monkeypatch.setattr(hitobito_api, "client_for", client_for)
    monkeypatch.setattr(hitobito_api, "today", lambda: fake.today)
    for module in (routes, hitobito_routes, event_link_routes):
        monkeypatch.setattr(module, "enforce_rate_limit", lambda *a, **k: None)
    hitobito_api.clear_cache()
    return fake


def _admin(db, tenant):
    account = make_app_user(db, f"{uuid.uuid4().hex[:12]}@example.com", tenant_id=tenant.id, role_code="admin")
    return make_current_user(tenant.id, role="admin", user_id=account.id)


def _connect(db, user):
    result = hitobito_routes.create_hitobito_connection(
        HitobitoConnectionCreate(
            host="db.jubla.ch", token=SecretStr(TOKEN),
            selection=HitobitoSelectionIn(layer_group_id="100", group_ids=["100", "101", "102"], role_types=LEADERS),
            consent=True, decisions=[],
        ),
        db=db, user=user,
    )
    return uuid.UUID(str(result.connection.id))


def _enable(db, user, connection_id):
    event_link_routes.update_hitobito_event_settings(connection_id, event_link_routes.EventSettingsIn(enabled=True), db=db, user=user)
    return event_link_routes.sync_hitobito_events(connection_id, db=db, user=user)


def _pending(db, user, connection_id, state="pending"):
    return event_link_routes.list_hitobito_events(connection_id, state=state, db=db, user=user)


def _camp(page):
    return next(item for item in page.items if item.external_id == "500")


def _decide(db, user, connection_id, link_id, action="create", **kwargs):
    payload = event_link_routes.DecisionIn(action=action, **kwargs)
    return event_link_routes.decide_hitobito_event(connection_id, link_id, payload, db=db, user=user)


def _user_ids(db, tenant_id, *names):
    rows = db.scalars(select(AppUser).where(AppUser.tenant_id == tenant_id)).all()
    return sorted(row.id for row in rows if row.first_name in names)


@pytest.fixture
def setup(db, server):
    tenant = make_tenant(db)
    user = _admin(db, tenant)
    connection_id = _connect(db, user)
    status = _enable(db, user, connection_id)
    return tenant, user, connection_id, status


def test_fetch_reports_new_events_with_counts_and_bell(db, server, setup):
    tenant, user, connection_id, status = setup
    assert status.enabled and status.last_error_code is None and status.counts["pending"] == 2
    page = _pending(db, user, connection_id)
    camp = _camp(page)
    assert camp.title.startswith("Sommerlager") and camp.type == "Event::Camp"
    assert camp.start_time == "14:00" and camp.end_time == "11:00" and camp.ends_on is not None
    roles = camp.stats["roles"]
    # Alle aktiven Teilnahmen zählen (10 Kinder; eine abgemeldete nicht), nicht verknüpft
    assert roles["Event::Role::Participant"]["total"] == 10 and roles["Event::Role::Participant"]["linked"] == 0
    assert roles["Event::Role::AssistantLeader"] == {"total": 2, "linked": 2, "kind": "leader", "key": "assistant_leader"}
    assert camp.stats["guests"] == 1
    # Lager → Kategorie «Lager» als Voreinstellung, Leitung → leadership_ids
    assert camp.field_map["category_id"] == 1 and camp.role_map["kind:leader"]["people"] == "leadership_ids"
    items = db.scalars(select(InboxItem).where(InboxItem.tenant_id == tenant.id, InboxItem.kind == "hitobito.events_new")).all()
    assert len(items) == 1 and items[0].subject_type == "hitobito_events" and items[0].params["new"] == 2
    # Glocke: «Neue Anlässe aus jubla.db» (Name der Datenbank, nie «hitobito»)
    assert items[0].params["source"] == "jubla.db"


def test_no_person_data_from_hitobito_is_stored_or_requested(db, server, setup):
    tenant, user, connection_id, _ = setup
    stored = json.dumps([link.snapshot for link in db.scalars(select(HitobitoEventLink).where(HitobitoEventLink.tenant_id == tenant.id))])
    for leak in ("Lia", "Meier", "Allergie", "eltern.", "birthday", "application_contact"):
        assert leak not in stored
    participation_requests = [request for request in server.requests if request.path == "/api/event_participations"]
    assert participation_requests
    for request in participation_requests:
        assert "person" not in (request.query.get("include") or "")
        assert request.query["fields[event_participations]"] == "event_id,participant_id,participant_type"
        assert "token" not in request.query and request.headers.get("X-Token") == TOKEN


def test_create_maps_fields_people_only_linked_and_counts_all(db, server, setup):
    tenant, user, connection_id, _ = setup
    camp = _camp(_pending(db, user, connection_id))
    result = _decide(db, user, connection_id, camp.id, role_map=CAMP_ROLES)
    assert result.result == "created" and result.link.state == "linked"
    event = db.scalar(select(Event).where(Event.tenant_id == tenant.id, Event.title.like("Sommerlager%")))
    assert event.location == "Lagerhaus Waldegg" and event.start_time == time(14, 0) and event.event_category_id == 1
    assert event.event_end_date is not None and event.event_end_date > event.event_date
    assert sorted(event.leadership_ids) == _user_ids(db, tenant.id, "Tim", "Noah", "Mia")
    assert event.participant_ids == []  # Kinder sind nicht mit hocX verknüpft
    assert event.spezial_count1 == 10
    assert event.spezial_count2 == 2  # Küche (nicht verknüpft) + Gast-Helfer zählen
    read = event_routes.list_events(skip=0, limit=100, db=db, user=user)
    source = next(item for item in read if item.title.startswith("Sommerlager")).integration_source
    assert source["provider"] == "hitobito" and source["managed"] and "title" in source["locked_fields"]
    assert "spezial_count1" in source["locked_fields"] and source["counts"]["spezial_count1"] == 10
    assert source["unlinked_people"] == 10
    rule = db.scalar(select(HitobitoEventRule).where(HitobitoEventRule.tenant_id == tenant.id))
    assert rule is not None and rule.role_map["kind:participant"]["count"] == "spezial_count1"


def test_locked_fields_reject_changes_but_allow_free_fields(db, server, setup):
    tenant, user, connection_id, _ = setup
    camp = _camp(_pending(db, user, connection_id))
    _decide(db, user, connection_id, camp.id, role_map=CAMP_ROLES)
    event = db.scalar(select(Event).where(Event.tenant_id == tenant.id, Event.title.like("Sommerlager%")))
    with pytest.raises(HTTPException) as error:
        event_routes.patch_event(event.public_id, EventUpdate(title="Anders"), db=db, user=user)
    assert error.value.status_code == 409 and error.value.detail == {"code": "managed_by_hitobito", "fields": ["title"]}
    with pytest.raises(HTTPException):
        event_routes.patch_event(event.public_id, EventUpdate(spezial_count1=3), db=db, user=user)
    # Gleicher Wert (Dialog sendet alle Felder) und freie Felder gehen
    updated = event_routes.patch_event(event.public_id, EventUpdate(title=event.title, program="Tag 1: Aufbau", tag="sola"), db=db, user=user)
    assert updated.program == "Tag 1: Aufbau" and updated.tag == "sola"


def test_ongoing_sync_updates_cancels_and_never_deletes(db, server, setup):
    tenant, user, connection_id, _ = setup
    camp = _camp(_pending(db, user, connection_id))
    _decide(db, user, connection_id, camp.id, role_map=CAMP_ROLES)
    server.events[0].location = "Zeltplatz Seeblick"
    server.participations.append(fake_events.FakeParticipation(99, 500, None, ["Event::Role::Participant"]))
    db.expire_all()
    _sync_events(db, user, connection_id)
    event = db.scalar(select(Event).where(Event.tenant_id == tenant.id, Event.title.like("Sommerlager%")))
    assert event.location == "Zeltplatz Seeblick" and event.spezial_count1 == 11
    # Absage (nur Kurse liefern den Zustand) und Löschen in hitobito
    server.events[0].type, server.events[0].state = "Event::Course", "canceled"
    _sync_events(db, user, connection_id)
    db.expire_all()
    assert db.get(Event, event.id).is_cancelled is True
    server.events = [entry for entry in server.events if entry.id != 500]
    _sync_events(db, user, connection_id)
    db.expire_all()
    link = db.scalar(select(HitobitoEventLink).where(HitobitoEventLink.event_id == event.id))
    assert link.remote_state == "deleted" and link.state == "linked"
    assert db.get(Event, event.id) is not None



def test_camp_cancelled_is_free_in_hocx_course_cancelled_follows_hitobito(db, server, setup):
    """Nutzer-Entscheid 03.12.2026: Lager (Event::Camp) liefern in JSON:API keinen ``state`` -
    «abgesagt» ist dort in hocX frei setzbar und wird beim Abgleich nie überschrieben. Bei Kursen
    (mit ``state``) bleibt «abgesagt» übernommen und gesperrt."""
    tenant, user, connection_id, _ = setup
    camp = _camp(_pending(db, user, connection_id))
    _decide(db, user, connection_id, camp.id, role_map=CAMP_ROLES)
    event = db.scalar(select(Event).where(Event.tenant_id == tenant.id, Event.title.like("Sommerlager%")))
    source = next(item for item in event_routes.list_events(skip=0, limit=100, db=db, user=user) if item.title.startswith("Sommerlager")).integration_source
    assert "is_cancelled" not in source["locked_fields"] and "title" in source["locked_fields"]
    updated = event_routes.patch_event(event.public_id, EventUpdate(is_cancelled=True), db=db, user=user)
    assert updated.is_cancelled is True
    _sync_events(db, user, connection_id)
    db.expire_all()
    assert db.get(Event, event.id).is_cancelled is True
    # Wird daraus ein Kurs mit Zustand, gilt wieder hitobito (nicht abgesagt) und das Feld ist gesperrt
    server.events[0].type, server.events[0].state = "Event::Course", "application_open"
    _sync_events(db, user, connection_id)
    db.expire_all()
    assert db.get(Event, event.id).is_cancelled is False
    with pytest.raises(HTTPException) as error:
        event_routes.patch_event(event.public_id, EventUpdate(is_cancelled=True), db=db, user=user)
    assert error.value.detail == {"code": "managed_by_hitobito", "fields": ["is_cancelled"]}


def test_provides_state_falls_back_to_the_event_type_for_older_snapshots():
    assert hitobito_events.provides_state({"type": "Event::Course"}) is True
    assert hitobito_events.provides_state({"type": "Event::Camp"}) is False
    assert hitobito_events.provides_state({"type": "Event::Course", "has_state": False}) is False
    assert "is_cancelled" in hitobito_events.locked_fields({"cancelled": True}, {})
    assert "is_cancelled" not in hitobito_events.locked_fields({"cancelled": True}, {}, {"type": "Event::Camp"})


def _sync_events(db, user, connection_id):
    return event_link_routes.sync_hitobito_events(connection_id, db=db, user=user)


def test_pagination_counts_all_pages(db, server):
    server.page_size_cap = 3
    tenant = make_tenant(db)
    user = _admin(db, tenant)
    connection_id = _connect(db, user)
    _enable(db, user, connection_id)
    camp = _camp(_pending(db, user, connection_id))
    assert camp.stats["roles"]["Event::Role::Participant"]["total"] == 10
    pages = [request for request in server.requests if request.path == "/api/event_participations"]
    assert len(pages) > 3 and all(request.host == "db.jubla.ch" for request in pages)


def test_missing_events_scope_is_reported(db, server):
    server.scopes = {"people", "groups"}
    tenant = make_tenant(db)
    user = _admin(db, tenant)
    connection_id = _connect(db, user)
    event_link_routes.update_hitobito_event_settings(connection_id, event_link_routes.EventSettingsIn(enabled=True), db=db, user=user)
    with pytest.raises(HTTPException) as error:
        _sync_events(db, user, connection_id)
    assert error.value.status_code == 409 and error.value.detail["code"] == "events_scope_missing"
    assert _pending(db, user, connection_id).status.last_error_code == "events_scope_missing"
    server.scopes = {"people", "groups", "events"}
    with pytest.raises(HTTPException) as error:
        _sync_events(db, user, connection_id)
    assert error.value.detail["code"] == "participations_scope_missing"


def test_link_to_existing_event_with_suggestion(db, server, setup):
    tenant, user, connection_id, _ = setup
    camp = _camp(_pending(db, user, connection_id))
    existing = Event(tenant_id=tenant.id, event_date=date.fromisoformat(camp.starts_on), event_category_id=4, title="Sommerlager (Planung)",
                     participant_count=0, program="Eigenes Programm")
    db.add(existing)
    db.commit()
    camp = _camp(_pending(db, user, connection_id))
    assert camp.suggestions and camp.suggestions[0]["id"] == str(existing.public_id) and camp.suggestions[0]["same_day"]
    result = _decide(db, user, connection_id, camp.id, action="link", event_id=existing.public_id, role_map=CAMP_ROLES)
    assert result.result == "linked"
    db.expire_all()
    linked = db.get(Event, existing.id)
    assert linked.title == camp.title and linked.program == "Eigenes Programm" and linked.event_category_id == 4
    # Kein zweiter Anlass auf denselben Termin
    other = next(item for item in _pending(db, user, connection_id).items if item.external_id == "501")
    with pytest.raises(HTTPException) as error:
        _decide(db, user, connection_id, other.id, action="link", event_id=existing.public_id)
    assert error.value.status_code == 409


def test_ignore_reopen_unlink_relink(db, server, setup):
    tenant, user, connection_id, _ = setup
    page = _pending(db, user, connection_id)
    chlaus = next(item for item in page.items if item.external_id == "501")
    _decide(db, user, connection_id, chlaus.id, action="ignore")
    assert _pending(db, user, connection_id, "ignored").items[0].external_id == "501"
    event_link_routes.reopen_hitobito_event(connection_id, chlaus.id, db=db, user=user)
    camp = _camp(_pending(db, user, connection_id))
    _decide(db, user, connection_id, camp.id, role_map=CAMP_ROLES)
    event = db.scalar(select(Event).where(Event.tenant_id == tenant.id, Event.title.like("Sommerlager%")))
    event_link_routes.unlink_hitobito_event(event.public_id, db=db, user=user)
    updated = event_routes.patch_event(event.public_id, EventUpdate(title="Eigener Titel"), db=db, user=user)
    assert updated.title == "Eigener Titel" and updated.integration_source["link_state"] == "unlinked"
    _sync_events(db, user, connection_id)
    db.expire_all()
    assert db.get(Event, event.id).title == "Eigener Titel"  # aufgehoben: nicht mehr überschrieben
    event_link_routes.relink_hitobito_event(event.public_id, db=db, user=user)
    db.expire_all()
    assert db.get(Event, event.id).title.startswith("Sommerlager")


def test_rule_prefills_next_year_and_auto_apply(db, server, setup):
    tenant, user, connection_id, _ = setup
    camp = _camp(_pending(db, user, connection_id))
    _decide(db, user, connection_id, camp.id, role_map=CAMP_ROLES, auto_apply=False)
    next_year = int(camp.starts_on[:4]) + 1
    server.events.append(fake_events.FakeEvent(
        600, f"Sommerlager {next_year}", "Event::Camp", [100], [(f"{next_year}-07-11T14:00:00+02:00", f"{next_year}-07-19T11:00:00+02:00")],
    ))
    _sync_events(db, user, connection_id)
    following = next(item for item in _pending(db, user, connection_id).items if item.external_id == "600")
    assert following.from_rule and following.role_map["kind:participant"]["count"] == "spezial_count1"
    # Künftig automatisch übernehmen
    rule = db.scalar(select(HitobitoEventRule).where(HitobitoEventRule.tenant_id == tenant.id))
    rule.auto_apply = True
    db.commit()
    server.events.append(fake_events.FakeEvent(
        601, f"Sommerlager {next_year + 1}", "Event::Camp", [100], [(f"{next_year + 1}-07-10T14:00:00+02:00", f"{next_year + 1}-07-18T11:00:00+02:00")],
    ))
    _sync_events(db, user, connection_id)
    db.expire_all()
    auto = db.scalar(select(HitobitoEventLink).where(HitobitoEventLink.tenant_id == tenant.id, HitobitoEventLink.external_id == "601"))
    assert auto.state == "linked" and db.get(Event, auto.event_id).title == f"Sommerlager {next_year + 1}"


def test_event_deleted_in_hocx_ignores_link(db, server, setup):
    tenant, user, connection_id, _ = setup
    camp = _camp(_pending(db, user, connection_id))
    _decide(db, user, connection_id, camp.id, role_map=CAMP_ROLES)
    event = db.scalar(select(Event).where(Event.tenant_id == tenant.id, Event.title.like("Sommerlager%")))
    event_routes.delete_event(event.public_id, db=db, user=user)
    db.expire_all()
    link = db.scalar(select(HitobitoEventLink).where(HitobitoEventLink.tenant_id == tenant.id, HitobitoEventLink.external_id == "500"))
    assert link.state == "ignored" and link.event_id is None
    _sync_events(db, user, connection_id)
    assert db.scalar(select(Event).where(Event.tenant_id == tenant.id, Event.title.like("Sommerlager%"))) is None


def test_foreign_tenant_and_permissions(db, server, setup):
    tenant, user, connection_id, _ = setup
    other = make_tenant(db)
    stranger = _admin(db, other)
    with pytest.raises(HTTPException) as error:
        _pending(db, stranger, connection_id)
    assert error.value.status_code == 404
    foreign_event = Event(tenant_id=other.id, event_date=TODAY, event_category_id=4, title="Fremd", participant_count=0)
    db.add(foreign_event)
    db.commit()
    camp = _camp(_pending(db, user, connection_id))
    with pytest.raises(HTTPException) as error:
        _decide(db, user, connection_id, camp.id, action="link", event_id=foreign_event.public_id)
    assert error.value.status_code == 404
    limited = make_current_user(tenant.id, user_id=user.user_id, permissions=frozenset({P.INTEGRATIONS_MANAGE, P.PARTICIPANTS_MANAGE}))
    with pytest.raises(HTTPException) as error:
        _decide(db, limited, connection_id, camp.id)
    assert error.value.status_code == 403
    reader = make_current_user(tenant.id, role="reader", user_id=user.user_id)
    with pytest.raises(HTTPException) as error:
        _pending(db, reader, connection_id)
    assert error.value.status_code == 403


def test_invalid_mapping_rejected(db, server, setup):
    _, user, connection_id, _ = setup
    camp = _camp(_pending(db, user, connection_id))
    bad = {"kind:leader": event_link_routes.RoleTargetIn(people="title")}
    with pytest.raises(HTTPException) as error:
        _decide(db, user, connection_id, camp.id, role_map=bad)
    assert error.value.detail["code"] == "invalid_mapping"


def test_rls_hides_links_of_other_tenants(db, server, setup):
    from tests.test_tenant_rls import as_app

    tenant, user, connection_id, _ = setup
    other = make_tenant(db)
    with as_app(db, other.id):
        assert db.scalars(select(HitobitoEventLink)).all() == []
        assert db.scalars(select(HitobitoEventRule)).all() == []
    with as_app(db, tenant.id):
        assert len(db.scalars(select(HitobitoEventLink)).all()) == 2


def test_role_kind_and_key():
    assert hitobito_events.role_kind("Event::Role::Cook") == "helper"
    assert hitobito_events.role_kind("Event::Camp::Role::Coach") == "other"
    assert hitobito_events.role_kind("Event::Camp::Role::LeaderSnowSecurity") == "leader"
    assert hitobito_events.role_key("Event::Role::AssistantLeader") == "assistant_leader"
    assert hitobito_events.match_key({"type": "Event::Camp", "group_ids": ["100"], "title": "Sommerlager 2027 – Nr. 2"}) == "Event::Camp|100|sommerlager nr"


def test_failure_codes_are_kept(db, server, setup):
    _, user, connection_id, _ = setup
    server.fail_status = 503
    with pytest.raises(HTTPException) as error:
        _sync_events(db, user, connection_id)
    assert error.value.status_code == 502
    assert isinstance(base_sync.SyncFailure("x"), Exception)


def test_session_marker_and_holiday_not_linkable(db, server, setup):
    tenant, user, connection_id, _ = setup
    camp = _camp(_pending(db, user, connection_id))
    marker = Event(tenant_id=tenant.id, event_date=date.fromisoformat(camp.starts_on), event_category_id=4, title="Sitzung",
                   participant_count=0, is_session_marker=True)
    holiday = Event(tenant_id=tenant.id, event_date=date.fromisoformat(camp.starts_on), event_category_id=5, title="Ferien", participant_count=0)
    db.add_all([marker, holiday])
    db.commit()
    assert all(entry["id"] not in (str(marker.public_id), str(holiday.public_id)) for entry in _camp(_pending(db, user, connection_id)).suggestions)
    assert not hitobito_events.linkable(db, marker) and not hitobito_events.linkable(db, holiday)
    with pytest.raises(HTTPException) as error:
        _decide(db, user, connection_id, camp.id, action="link", event_id=marker.public_id)
    assert error.value.detail["code"] == "event_not_linkable"


def test_inactive_connection_moves_due_time(db, server, setup):
    tenant, user, connection_id, _ = setup
    from app.models.connection_entities import IntegrationConnection

    connection = db.get(IntegrationConnection, connection_id)
    connection.status = "paused"
    db.commit()
    with pytest.raises(base_sync.SyncFailure):
        hitobito_events.run(db, connection)
    row = hitobito_events.get_sync(db, connection)
    assert row.last_error_code == "connection_inactive" and row.next_sync_at is not None


def test_link_and_unlink_respect_the_event_clearance_of_the_caller(db, server, setup):
    """K6: ein vertraulicher Termin, den die Person nicht sieht, lässt sich weder verknüpfen
    (überschreibt Titel/Daten aus hitobito) noch trennen - 404 wie unbekannt."""
    tenant, user, connection_id, _ = setup
    camp = _camp(_pending(db, user, connection_id))
    secret = Event(tenant_id=tenant.id, event_date=date.fromisoformat(camp.starts_on), event_category_id=4, title="Personalgespräch",
                   participant_count=0, classification=2)
    db.add(secret)
    db.commit()
    low = make_current_user(tenant.id, role="admin", user_id=user.user_id, max_classification=1)
    with pytest.raises(HTTPException) as error:
        _decide(db, low, connection_id, camp.id, action="link", event_id=secret.public_id, role_map=CAMP_ROLES)
    assert error.value.status_code == 404
    db.expire_all()
    assert db.get(Event, secret.id).title == "Personalgespräch"
    # Mit Clearance geht es, danach darf die Person ohne Clearance nicht trennen
    _decide(db, user, connection_id, camp.id, action="link", event_id=secret.public_id, role_map=CAMP_ROLES)
    with pytest.raises(HTTPException) as error:
        event_link_routes.unlink_hitobito_event(secret.public_id, db=db, user=low)
    assert error.value.status_code == 404
    # Zuordnung ändern (remap) eines verknüpften vertraulichen Termins: ebenso 404
    with pytest.raises(HTTPException) as error:
        _decide(db, low, connection_id, camp.id, action="remap", role_map=CAMP_ROLES)
    assert error.value.status_code == 404
