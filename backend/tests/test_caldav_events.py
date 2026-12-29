"""Sammlung «Termine» der CalDAV-Verbindung (1.10: ein Gerät = ein Konto mit Termine + Pendenzen).

Wie test_caldav.py über die echte App (TestClient): Discovery mit beiden Sammlungen, PROPFIND/
REPORT (multiget, calendar-query mit time-range, sync-collection) auf «Termine», Filter (Tags,
Ferien & Feiertage, Zeitfenster wie beim Abo), nur lesend (PUT/DELETE -> 403 need-privileges),
Rechte (meetings.read, Login entzogen, ausgetreten), Fremd-Mandant und Bestandsgeräte."""
from __future__ import annotations

import plistlib
from datetime import UTC, date, datetime, timedelta

import pytest
from sqlalchemy import select, text

from app.models import CalDavConnection
from app.models.entities import AppUser, Event
from app.schemas.caldav import CalDavConnectionWrite, CalDavPreview
from app.services.caldav import connections
from app.services.caldav.xmlio import CALDAV, CS, DAV
from app.services.event_categories import HOLIDAY_CATEGORY_ID
from app.core.tenant_scope import bind_tenant_scope
from tests.factories import make_tenant
from tests.test_caldav import (  # noqa: F401 - Fixture client
    DAVX5_AGENT,
    PROPFIND_ETAGS,
    PROPFIND_HOME,
    PROPFIND_LISTS,
    PROPFIND_PRINCIPAL,
    _dav,
    _multiget,
    _q,
    _request,
    _responses,
    _sync,
    _todo,
    _user,
    _xml,
    client,
    routes,
)
from app.core.swiss_date import swiss_today

EVENTS_NAME = "hocX – Termine (Test)"
TODOS_NAME = "hocX – Pendenzen (Test)"


def _connect(db, user, **options):
    payload = CalDavConnectionWrite(
        name=options.pop("name", "iPhone"), list_name=options.pop("list_name", TODOS_NAME),
        include_events=options.pop("include_events", True), event_list_name=options.pop("event_list_name", EVENTS_NAME), **options,
    )
    return routes.create_caldav_connection(payload, _request(), db, user)


def _events_path(credentials) -> str:
    return f"/api/caldav/calendars/{credentials.connection.id}/events/"


def _todos_path(credentials) -> str:
    return f"/api/caldav/calendars/{credentials.connection.id}/todos/"


def _event(db, tenant_id: int, title: str, day: date, **fields) -> Event:
    event = Event(tenant_id=tenant_id, title=title, event_date=day, event_category_id=fields.pop("event_category_id", 1), **fields)
    db.add(event)
    db.flush()
    return event


def _today() -> date:
    return swiss_today()


def test_discovery_lists_both_collections_events_read_only(client, db):
    tenant = make_tenant(db)
    app_user, user = _user(db, tenant.id)
    _event(db, tenant.id, "Hauptversammlung", _today() + timedelta(days=10), location="Saal", description="Traktanden folgen")
    _todo(db, tenant.id, "Einladung verschicken", assigned_user_id=app_user.id)
    credentials = _connect(db, user)
    assert credentials.connection.include_events and credentials.connection.include_todos
    assert credentials.connection.events_url.endswith(_events_path(credentials))

    root = _xml(_dav(client, db, "PROPFIND", "/api/caldav/", credentials, body=PROPFIND_PRINCIPAL, depth="0"))
    principal = root.findtext(f".//{_q(DAV, 'current-user-principal')}/{_q(DAV, 'href')}")
    root = _xml(_dav(client, db, "PROPFIND", principal, credentials, body=PROPFIND_HOME, depth="0"))
    home = root.findtext(f".//{_q(CALDAV, 'calendar-home-set')}/{_q(DAV, 'href')}")

    response = _dav(client, db, "PROPFIND", home, credentials, body=PROPFIND_LISTS, depth="1")
    assert response.status_code == 207
    responses = _responses(_xml(response))
    events = responses[_events_path(credentials)]
    todos = responses[_todos_path(credentials)]
    assert [comp.get("name") for comp in events.iter(_q(CALDAV, "comp"))] == ["VEVENT"]
    assert [comp.get("name") for comp in todos.iter(_q(CALDAV, "comp"))] == ["VTODO"]
    assert events.findtext(f".//{_q(DAV, 'displayname')}") == EVENTS_NAME
    assert todos.findtext(f".//{_q(DAV, 'displayname')}") == TODOS_NAME
    # Apple: nur read + read-current-user-privilege-set -> schreibgeschützter Kalender
    privileges = [p.tag for p in events.iter() if p.tag in (_q(DAV, "read"), _q(DAV, "write-content"), _q(DAV, "write"), _q(DAV, "bind"), _q(DAV, "unbind"))]
    assert privileges == [_q(DAV, "read")]
    assert events.find(f".//{_q(DAV, 'read-current-user-privilege-set')}") is not None
    ctag = events.findtext(f".//{_q(CS, 'getctag')}")
    assert ctag and ctag == events.findtext(f".//{_q(DAV, 'sync-token')}")
    assert ctag != todos.findtext(f".//{_q(CS, 'getctag')}")

    # ETags -> multiget -> VEVENT mit Details (das Gerät hat ein eigenes Passwort)
    listing = _dav(client, db, "PROPFIND", _events_path(credentials), credentials, body=PROPFIND_ETAGS, depth="1")
    items = {href: resp for href, resp in _responses(_xml(listing)).items() if href != _events_path(credentials)}
    assert len(items) == 1
    href = next(iter(items))
    assert href.startswith(_events_path(credentials) + "event-") and href.endswith(".ics")
    assert "component=VEVENT" in listing.text
    multiget = _dav(client, db, "REPORT", _events_path(credentials), credentials, body=_multiget([href]), depth="1")
    data = next(iter(_responses(_xml(multiget)).values())).findtext(f".//{_q(CALDAV, 'calendar-data')}")
    assert "BEGIN:VEVENT" in data and "SUMMARY:Hauptversammlung" in data and "LOCATION:Saal" in data
    assert "Einladung" not in data

    # GET + ETag/304
    get = _dav(client, db, "GET", href, credentials)
    assert get.status_code == 200 and get.headers["content-type"].startswith("text/calendar")
    assert _dav(client, db, "GET", href, credentials, headers={"If-None-Match": get.headers["etag"]}).status_code == 304


def test_events_are_read_only(client, db):
    tenant = make_tenant(db)
    _, user = _user(db, tenant.id, role="admin")
    event = _event(db, tenant.id, "Übung", _today() + timedelta(days=2))
    credentials = _connect(db, user, allow_complete=True)
    href = f"{_events_path(credentials)}event-{event.public_id}.ics"
    body = _dav(client, db, "GET", href, credentials).text
    changed = body.replace("SUMMARY:Übung", "SUMMARY:Geändert")

    put = _dav(client, db, "PUT", href, credentials, body=changed, headers={"Content-Type": "text/calendar"})
    assert put.status_code == 403 and "need-privileges" in put.text and "etag" not in put.headers
    new = _dav(client, db, "PUT", f"{_events_path(credentials)}neu.ics", credentials, body=changed,
               headers={"Content-Type": "text/calendar", "If-None-Match": "*"})
    assert new.status_code == 403 and "need-privileges" in new.text
    delete = _dav(client, db, "DELETE", href, credentials)
    assert delete.status_code == 403 and "need-privileges" in delete.text
    proppatch = _dav(client, db, "PROPPATCH", _events_path(credentials), credentials, body="""<?xml version="1.0"?>
<d:propertyupdate xmlns:d="DAV:"><d:set><d:prop><d:displayname>x</d:displayname></d:prop></d:set></d:propertyupdate>""")
    assert proppatch.status_code == 207 and "403 Forbidden" in proppatch.text
    db.expire_all()
    assert db.get(Event, event.id).title == "Übung"
    # Pendenzen derselben Verbindung bleiben abhakbar (write-content nur dort)
    response = _dav(client, db, "PROPFIND", _todos_path(credentials), credentials, body=PROPFIND_LISTS, depth="0")
    assert "write-content" in response.text


def test_filters_tags_holidays_and_window(client, db):
    tenant = make_tenant(db)
    _, user = _user(db, tenant.id)
    today = _today()
    _event(db, tenant.id, "Lagerwoche", today + timedelta(days=3), tag="Lager")
    _event(db, tenant.id, "Vorstandssitzung", today + timedelta(days=4), tag="Vorstand")
    _event(db, tenant.id, "Ohne Tag", today + timedelta(days=5))
    _event(db, tenant.id, "Weihnachten", today + timedelta(days=6), event_category_id=HOLIDAY_CATEGORY_ID)
    _event(db, tenant.id, "Uralt", today - timedelta(days=400))
    _event(db, tenant.id, "Weit weg", today + timedelta(days=900))

    plain = _connect(db, user)
    text_plain = _dav(client, db, "REPORT", _events_path(plain), plain, body=_sync()).text
    assert all(title in text_plain for title in ("Lagerwoche", "Vorstandssitzung", "Ohne Tag"))
    assert "Weihnachten" not in text_plain and "Uralt" not in text_plain and "Weit weg" not in text_plain

    filtered = _connect(db, user, name="Mac", event_filter_tags=["lager"], include_holidays=True)
    text_filtered = _dav(client, db, "REPORT", _events_path(filtered), filtered, body=_sync()).text
    assert "Lagerwoche" in text_filtered and "Weihnachten" in text_filtered
    assert "Vorstandssitzung" not in text_filtered and "Ohne Tag" not in text_filtered

    # Vorschau zählt dasselbe
    assert routes.preview_caldav_connection(CalDavPreview(kind="events"), db, user).count == 3
    assert routes.preview_caldav_connection(CalDavPreview(kind="events", filter_tags=["Lager"], include_holidays=True), db, user).count == 2


def test_calendar_query_time_range_and_vtodo(client, db):
    tenant = make_tenant(db)
    _, user = _user(db, tenant.id)
    today = _today()
    _event(db, tenant.id, "Bald", today + timedelta(days=2))
    _event(db, tenant.id, "Später", today + timedelta(days=60))
    credentials = _connect(db, user)
    start = (today + timedelta(days=1)).strftime("%Y%m%dT000000Z")
    end = (today + timedelta(days=30)).strftime("%Y%m%dT000000Z")
    query = f"""<?xml version="1.0"?><c:calendar-query xmlns:d="DAV:" xmlns:c="urn:ietf:params:xml:ns:caldav">
<d:prop><d:getetag/><c:calendar-data/></d:prop><c:filter><c:comp-filter name="VCALENDAR"><c:comp-filter name="VEVENT">
<c:time-range start="{start}" end="{end}"/></c:comp-filter></c:comp-filter></c:filter></c:calendar-query>"""
    response = _dav(client, db, "REPORT", _events_path(credentials), credentials, body=query, depth="1")
    assert response.status_code == 207 and "SUMMARY:Bald" in response.text and "Später" not in response.text
    todos_query = """<?xml version="1.0"?><c:calendar-query xmlns:d="DAV:" xmlns:c="urn:ietf:params:xml:ns:caldav">
<d:prop><d:getetag/></d:prop><c:filter><c:comp-filter name="VCALENDAR"><c:comp-filter name="VTODO"/></c:comp-filter></c:filter></c:calendar-query>"""
    response = _dav(client, db, "REPORT", _events_path(credentials), credentials, body=todos_query, depth="1")
    assert response.status_code == 207 and not _responses(_xml(response))


def test_sync_collection_on_events(client, db):
    tenant = make_tenant(db)
    _, user = _user(db, tenant.id)
    first = _event(db, tenant.id, "Erster", _today() + timedelta(days=1))
    second = _event(db, tenant.id, "Zweiter", _today() + timedelta(days=2))
    credentials = _connect(db, user)
    root = _xml(_dav(client, db, "REPORT", _events_path(credentials), credentials, body=_sync(), agent=DAVX5_AGENT))
    token = root.findtext(_q(DAV, "sync-token"))
    assert token and len(_responses(root)) == 2
    again = _xml(_dav(client, db, "REPORT", _events_path(credentials), credentials, body=_sync(token), agent=DAVX5_AGENT))
    assert not _responses(again)

    first.title = "Erster (verschoben)"
    first.updated_at = datetime.now(UTC) + timedelta(seconds=5)
    db.delete(second)
    db.flush()
    diff = _dav(client, db, "REPORT", _events_path(credentials), credentials, body=_sync(token), agent=DAVX5_AGENT)
    responses = _responses(_xml(diff))
    assert "Erster (verschoben)" in diff.text
    removed = [href for href, resp in responses.items() if resp.findtext(_q(DAV, "status")) == "HTTP/1.1 404 Not Found"]
    assert removed == [f"{_events_path(credentials)}event-{second.public_id}.ics"]
    # Sync-Historie je Sammlung getrennt: ein Pendenzen-Token gilt nicht für Termine
    todo_token = _xml(_dav(client, db, "REPORT", _todos_path(credentials), credentials, body=_sync())).findtext(_q(DAV, "sync-token"))
    bad = _dav(client, db, "REPORT", _events_path(credentials), credentials, body=_sync(todo_token))
    assert bad.status_code == 403 and "valid-sync-token" in bad.text


def test_existing_device_only_todos_and_switching(client, db):
    """Bestandsgerät (Migration: include_events false) sieht keine Termine; Einschalten erweitert
    dasselbe Konto (gleiche Adresse, gleiches Passwort), Ausschalten beider wird abgelehnt."""
    tenant = make_tenant(db)
    _, user = _user(db, tenant.id)
    _event(db, tenant.id, "Termin", _today() + timedelta(days=1))
    legacy = routes.create_caldav_connection(CalDavConnectionWrite(name="Alt", list_name=TODOS_NAME), _request(), db, user)
    assert not legacy.connection.include_events and legacy.connection.events_url is None
    assert _dav(client, db, "PROPFIND", _events_path(legacy), legacy, body=PROPFIND_ETAGS, depth="1").status_code == 404
    home = _dav(client, db, "PROPFIND", f"/api/caldav/calendars/{legacy.connection.id}/", legacy, body=PROPFIND_LISTS, depth="1")
    assert _events_path(legacy) not in home.text and _todos_path(legacy) in home.text

    payload = CalDavConnectionWrite(name="Alt", list_name=TODOS_NAME, include_events=True, event_list_name=EVENTS_NAME)
    updated = routes.update_caldav_connection(legacy.connection.id, payload, _request(), db, user)
    assert updated.include_events and updated.event_list_name == EVENTS_NAME
    assert "Termin" in _dav(client, db, "REPORT", _events_path(legacy), legacy, body=_sync()).text
    assert db.scalar(text("SELECT count(*) FROM audit_log WHERE action = 'caldav_connection.collections_changed'")) >= 1

    # Nur Termine: Pendenzen verschwinden aus dem Konto
    only_events = CalDavConnectionWrite(name="Alt", list_name=TODOS_NAME, include_events=True, include_todos=False, event_list_name=EVENTS_NAME)
    routes.update_caldav_connection(legacy.connection.id, only_events, _request(), db, user)
    assert _dav(client, db, "PROPFIND", _todos_path(legacy), legacy, body=PROPFIND_ETAGS, depth="1").status_code == 404

    with pytest.raises(Exception) as exc:
        routes.update_caldav_connection(legacy.connection.id, CalDavConnectionWrite(name="Alt", list_name=TODOS_NAME, include_todos=False), _request(), db, user)
    assert getattr(exc.value, "status_code", None) == 422


def test_rights_left_login_and_permission(client, db):
    tenant = make_tenant(db)
    app_user, user = _user(db, tenant.id, role="reader")
    _event(db, tenant.id, "Termin", _today() + timedelta(days=1))
    credentials = _connect(db, user)
    assert _dav(client, db, "REPORT", _events_path(credentials), credentials, body=_sync()).status_code == 207

    # meetings.read entzogen -> 401 wie falsches Passwort
    db.execute(text(
        "DELETE FROM tenant_role_permission WHERE permission_key = 'meetings.read' AND role_id IN "
        "(SELECT id FROM tenant_role WHERE tenant_id = :tenant AND system_key = 'reader')"
    ), {"tenant": tenant.id})
    db.flush()
    assert _dav(client, db, "REPORT", _events_path(credentials), credentials, body=_sync()).status_code == 401
    db.execute(text(
        "INSERT INTO tenant_role_permission (role_id, permission_key) SELECT id, 'meetings.read' FROM tenant_role "
        "WHERE tenant_id = :tenant AND system_key = 'reader'"
    ), {"tenant": tenant.id})
    db.flush()
    assert _dav(client, db, "REPORT", _events_path(credentials), credentials, body=_sync()).status_code == 207

    # Ausgetreten -> ungültig
    account = db.get(AppUser, app_user.id)
    account.left_at = _today() - timedelta(days=1)
    db.flush()
    assert _dav(client, db, "REPORT", _events_path(credentials), credentials, body=_sync()).status_code == 401
    account.left_at = None
    account.login_enabled = False
    db.flush()
    assert _dav(client, db, "REPORT", _events_path(credentials), credentials, body=_sync()).status_code == 401


def test_foreign_tenant_events_never_visible(client, db):
    tenant_a, tenant_b = make_tenant(db, name="A"), make_tenant(db, name="B")
    _, user_a = _user(db, tenant_a.id)
    _, user_b = _user(db, tenant_b.id)
    _event(db, tenant_a.id, "A-Termin", _today() + timedelta(days=1))
    foreign = _event(db, tenant_b.id, "B-Geheim", _today() + timedelta(days=1), tag="Lager")
    cred_a = _connect(db, user_a)
    cred_b = _connect(db, user_b)

    listing = _dav(client, db, "REPORT", _events_path(cred_a), cred_a, body=_sync())
    assert "A-Termin" in listing.text and "B-Geheim" not in listing.text
    # Fremde Verbindung im Pfad -> 404; fremder Termin unter eigenem Pfad -> 404 wie Unbekanntes
    assert _dav(client, db, "PROPFIND", _events_path(cred_b), cred_a, body=PROPFIND_ETAGS, depth="1").status_code == 404
    foreign_get = _dav(client, db, "GET", f"{_events_path(cred_a)}event-{foreign.public_id}.ics", cred_a)
    unknown_get = _dav(client, db, "GET", f"{_events_path(cred_a)}event-00000000-0000-0000-0000-000000000000.ics", cred_a)
    assert foreign_get.status_code == unknown_get.status_code == 404 and foreign_get.content == unknown_get.content
    multiget = _dav(client, db, "REPORT", _events_path(cred_a), cred_a, body=_multiget([f"{_events_path(cred_a)}event-{foreign.public_id}.ics"]))
    assert "B-Geheim" not in multiget.text and "404 Not Found" in multiget.text


def test_profile_contains_one_account_for_both_collections(client, db):
    tenant = make_tenant(db, name="Turnverein")
    _, user = _user(db, tenant.id)
    credentials = _connect(db, user)
    response = client.post("/api/public/caldav-profile", data={"token": credentials.profile_token}, follow_redirects=True)
    bind_tenant_scope(db, None)
    assert response.status_code == 200
    parsed = plistlib.loads(response.content)
    payloads = parsed["PayloadContent"]
    # Ein Konto: das Gerät findet beide Sammlungen über das calendar-home-set
    assert [payload["PayloadType"] for payload in payloads] == ["com.apple.caldav.account"]
    assert payloads[0]["CalDAVPrincipalURL"].endswith(f"/api/caldav/principals/{credentials.connection.id}/")
    assert payloads[0]["CalDAVAccountDescription"] == "hocX (Turnverein)"
    assert payloads[0]["CalDAVPassword"] == credentials.password

    # Neues Passwort -> neues Profil mit denselben Kennungen: ersetzt das alte auf dem Gerät
    fresh = routes.reset_caldav_password(credentials.connection.id, _request(), db, user)
    again = plistlib.loads(client.post("/api/public/caldav-profile", data={"token": fresh.profile_token}, follow_redirects=True).content)
    bind_tenant_scope(db, None)
    assert again["PayloadIdentifier"] == parsed["PayloadIdentifier"] and again["PayloadUUID"] == parsed["PayloadUUID"]
    assert again["PayloadContent"][0]["PayloadIdentifier"] == payloads[0]["PayloadIdentifier"]
    assert again["PayloadContent"][0]["CalDAVPassword"] == fresh.password != credentials.password
    row = db.scalar(select(CalDavConnection).where(CalDavConnection.public_id == credentials.connection.id))
    assert row.event_sync_snapshot is None


def test_access_links_show_collections(db):
    """Vereins-Admins sehen unter Zugangslinks, ob ein Gerät Termine und/oder Pendenzen abruft."""
    from app.public_links.providers import _caldav_connections

    tenant = make_tenant(db)
    _, user = _user(db, tenant.id)
    both = _connect(db, user)
    legacy = routes.create_caldav_connection(CalDavConnectionWrite(name="Alt", list_name=TODOS_NAME), _request(), db, user)
    params = {link.id: link.params for link in _caldav_connections(db, tenant.id)}
    assert params[str(both.connection.id)]["events"] == 1 and params[str(both.connection.id)]["todos"] == 1
    assert params[str(legacy.connection.id)]["events"] == 0 and params[str(legacy.connection.id)]["todos"] == 1
