"""Pendenzen in Kalender-Apps (CalDAV) mit Datenbank: Protokoll-Abläufe wie von iOS/macOS
Erinnerungen und DAVx⁵ (nachgestellte Requests), Anmeldung, Widerruf, Mandantentrennung,
Schreibsperren und Profil-Download. Dazu der Tag-Filter des Kalender-Abos.

Die Requests laufen über die echte App (TestClient, get_db auf die Testsession umgebogen) - so
werden Methoden wie PROPFIND/REPORT, Header und Statuscodes genau wie im Betrieb geprüft."""
from __future__ import annotations

import base64
import uuid
from datetime import UTC, date, datetime, timedelta
from types import SimpleNamespace

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import select, text

from app.api.routes import caldav_connections as routes
from app.api.routes import calendar_feeds as feed_routes
from app.core.db import get_db
from app.core.error_log import redact_path
from app.core.redis_client import get_redis_sync
from app.core.tenant_scope import bind_tenant_scope
from app.main import app
from app.models import CalDavConnection, CalDavProfileTicket
from app.models.entities import AppUser, Event, ProtocolTodo, Tenant, TodoStatus
from app.schemas.caldav import CalDavConnectionWrite, CalDavPreview, CalDavTenantSettings
from app.schemas.calendar_feed import CalendarFeedPreview, CalendarFeedUpsert
from app.services.caldav import connections, profile_download, xmlio
from app.services.caldav.xmlio import CALDAV, CS, DAV
from tests.factories import make_app_user, make_current_user, make_tenant
from app.core.swiss_date import swiss_today

IOS_AGENT = "iOS/18.1 (22B83) dataaccessd/1.0"
DAVX5_AGENT = "DAVx5/4.4.3-ose (2024/09/01; dav4jvm; okhttp/4.12.0) Android/14"


@pytest.fixture
def client(db):
    app.dependency_overrides[get_db] = lambda: db
    try:
        yield TestClient(app, base_url="https://testserver", raise_server_exceptions=False)
    finally:
        app.dependency_overrides.pop(get_db, None)
        bind_tenant_scope(db, None)


def _request(host: str = "testserver"):
    return SimpleNamespace(headers={"host": host}, url=SimpleNamespace(scheme="https"))


def _user(db, tenant_id: int, role: str = "writer"):
    app_user = make_app_user(db, email=f"{uuid.uuid4().hex[:8]}@example.com", tenant_id=tenant_id, role_code=role)
    if role == "admin":
        # Admins melden sich seit 1.15 nur mit Passkey an; ohne Passkey liefern Abo und CalDAV nichts (F-348)
        from app.models import UserMfaFactor

        db.add(UserMfaFactor(user_id=app_user.id, factor_type="webauthn", webauthn_credential_id="c" + uuid.uuid4().hex,
                             webauthn_public_key_pem="pem", webauthn_rp_id="localhost", webauthn_sign_count=0))
        db.flush()
    return app_user, make_current_user(tenant_id, role=role, user_id=app_user.id)


def _status_id(db, code: str) -> int:
    return db.scalar(select(TodoStatus.id).where(TodoStatus.code == code))


def _todo(db, tenant_id: int, task: str, *, assigned_user_id: int | None = None, due: date | None = None, tags=None, status="open") -> ProtocolTodo:
    todo = ProtocolTodo(
        tenant_id=tenant_id, task=task, todo_status_id=_status_id(db, status), due_date=due,
        assigned_user_id=assigned_user_id, sort_index=0, tags=list(tags or []),
    )
    db.add(todo)
    db.flush()
    return todo


def _connect(db, user, **options):
    payload = CalDavConnectionWrite(name=options.pop("name", "iPhone"), list_name=options.pop("list_name", "hocX – Pendenzen"), **options)
    credentials = routes.create_caldav_connection(payload, _request(), db, user)
    return credentials


def _auth(credentials) -> dict[str, str]:
    raw = f"{credentials.connection.username}:{credentials.password}".encode()
    return {"Authorization": "Basic " + base64.b64encode(raw).decode()}


def _dav(client, db, method: str, path: str, credentials=None, *, body: str | bytes = b"", depth: str | None = None, agent=IOS_AGENT, headers=None):
    merged = {"User-Agent": agent, "Content-Type": "application/xml; charset=utf-8"}
    if credentials is not None:
        merged.update(_auth(credentials))
    if depth is not None:
        merged["Depth"] = depth
    merged.update(headers or {})
    response = client.request(method, path, content=body.encode() if isinstance(body, str) else body, headers=merged)
    # Die Testsession ist nach einem Abruf an den Mandanten gebunden - für weitere Vorbereitungen lösen
    bind_tenant_scope(db, None)
    return response


def _xml(response):
    assert response.headers["content-type"].startswith("application/xml"), response.text
    return xmlio.parse(response.content)


def _q(ns: str, name: str) -> str:
    return xmlio.qname(ns, name)


PROPFIND_PRINCIPAL = """<?xml version="1.0" encoding="UTF-8"?>
<A:propfind xmlns:A="DAV:"><A:prop><A:current-user-principal/><A:principal-URL/><A:resourcetype/></A:prop></A:propfind>"""

PROPFIND_HOME = """<?xml version="1.0" encoding="UTF-8"?>
<A:propfind xmlns:A="DAV:" xmlns:B="urn:ietf:params:xml:ns:caldav"><A:prop>
<B:calendar-home-set/><B:calendar-user-address-set/><A:displayname/><A:current-user-privilege-set/></A:prop></A:propfind>"""

# iOS Erinnerungen fragt beim Auflisten der Listen u. a. diese Eigenschaften ab
PROPFIND_LISTS = """<?xml version="1.0" encoding="UTF-8"?>
<A:propfind xmlns:A="DAV:" xmlns:B="urn:ietf:params:xml:ns:caldav" xmlns:C="http://calendarserver.org/ns/" xmlns:D="http://apple.com/ns/ical/">
<A:prop><A:resourcetype/><A:displayname/><B:supported-calendar-component-set/><C:getctag/><A:sync-token/>
<A:current-user-privilege-set/><A:supported-report-set/><D:calendar-color/><D:calendar-order/></A:prop></A:propfind>"""

PROPFIND_ETAGS = """<?xml version="1.0" encoding="UTF-8"?>
<A:propfind xmlns:A="DAV:"><A:prop><A:getetag/><A:getcontenttype/></A:prop></A:propfind>"""


def _multiget(hrefs: list[str]) -> str:
    inner = "".join(f"<A:href>{href}</A:href>" for href in hrefs)
    return f"""<?xml version="1.0" encoding="UTF-8"?>
<B:calendar-multiget xmlns:A="DAV:" xmlns:B="urn:ietf:params:xml:ns:caldav"><A:prop><A:getetag/><B:calendar-data/></A:prop>{inner}</B:calendar-multiget>"""


def _sync(token: str = "") -> str:
    return f"""<?xml version="1.0" encoding="utf-8"?>
<d:sync-collection xmlns:d="DAV:" xmlns:c="urn:ietf:params:xml:ns:caldav"><d:sync-token>{token}</d:sync-token><d:sync-level>1</d:sync-level>
<d:prop><d:getetag/><c:calendar-data/></d:prop></d:sync-collection>"""


def _responses(root) -> dict[str, object]:
    return {resp.findtext(_q(DAV, "href")): resp for resp in root.findall(_q(DAV, "response"))}


def _list_path(credentials) -> str:
    return f"/api/caldav/calendars/{credentials.connection.id}/todos/"


def _hrefs_and_etags(client, db, credentials) -> dict[str, str]:
    response = _dav(client, db, "PROPFIND", _list_path(credentials), credentials, body=PROPFIND_ETAGS, depth="1")
    assert response.status_code == 207
    out = {}
    for href, resp in _responses(_xml(response)).items():
        etag = resp.findtext(f"{_q(DAV, 'propstat')}/{_q(DAV, 'prop')}/{_q(DAV, 'getetag')}")
        if etag:
            out[href] = etag
    return out


# --- iOS/macOS: Einrichtung und Abruf -------------------------------------------------------------


def test_ios_discovery_and_fetch(client, db):
    tenant = make_tenant(db)
    app_user, user = _user(db, tenant.id)
    _todo(db, tenant.id, "Hütte reservieren", assigned_user_id=app_user.id, due=date(2026, 12, 1), tags=["Lager"])
    _todo(db, tenant.id, "Nicht meine", due=date(2026, 12, 2))
    credentials = _connect(db, user)

    # 1. Ohne Anmeldung: 401 mit Basic-Aufforderung
    unauthenticated = _dav(client, db, "PROPFIND", "/api/caldav/", body=PROPFIND_PRINCIPAL, depth="0")
    assert unauthenticated.status_code == 401
    assert unauthenticated.headers["www-authenticate"].startswith("Basic")

    # 2. Kontext-Pfad -> Principal
    root = _xml(_dav(client, db, "PROPFIND", "/api/caldav/", credentials, body=PROPFIND_PRINCIPAL, depth="0"))
    principal = root.findtext(f".//{_q(DAV, 'current-user-principal')}/{_q(DAV, 'href')}")
    assert principal == f"/api/caldav/principals/{credentials.connection.id}/"

    # 3. Principal -> calendar-home-set
    root = _xml(_dav(client, db, "PROPFIND", principal, credentials, body=PROPFIND_HOME, depth="0"))
    home = root.findtext(f".//{_q(CALDAV, 'calendar-home-set')}/{_q(DAV, 'href')}")
    assert home == f"/api/caldav/calendars/{credentials.connection.id}/"

    # 4. Listen im Home: genau eine, nur VTODO, nur lesend (Standard)
    response = _dav(client, db, "PROPFIND", home, credentials, body=PROPFIND_LISTS, depth="1")
    assert response.status_code == 207
    responses = _responses(_xml(response))
    listing = responses[_list_path(credentials)]
    comps = [comp.get("name") for comp in listing.iter(_q(CALDAV, "comp"))]
    assert comps == ["VTODO"]
    assert listing.find(f".//{_q(DAV, 'resourcetype')}/{_q(CALDAV, 'calendar')}") is not None
    assert listing.findtext(f".//{_q(DAV, 'displayname')}") == "hocX – Pendenzen"
    ctag = listing.findtext(f".//{_q(CS, 'getctag')}")
    assert ctag and ctag == listing.findtext(f".//{_q(DAV, 'sync-token')}")
    privileges = [p.tag for p in listing.iter() if p.tag in (_q(DAV, "read"), _q(DAV, "write-content"), _q(DAV, "bind"))]
    assert privileges == [_q(DAV, "read")]
    # calendar-color kennen wir nicht -> 404-propstat statt Fehler
    assert "HTTP/1.1 404 Not Found" in response.text

    # 5. ETags -> multiget: nur die eigene Pendenz (Umfang «meine»)
    etags = _hrefs_and_etags(client, db, credentials)
    assert len(etags) == 1
    response = _dav(client, db, "REPORT", _list_path(credentials), credentials, body=_multiget(list(etags) + [_list_path(credentials) + "fremd.ics"]), depth="1")
    assert response.status_code == 207
    responses = _responses(_xml(response))
    data = next(iter(responses.values())).findtext(f".//{_q(CALDAV, 'calendar-data')}")
    assert "SUMMARY:Hütte reservieren" in data and "DUE;VALUE=DATE:20261201" in data
    assert "Nicht meine" not in response.text
    assert "HTTP/1.1 404 Not Found" in response.text

    # 6. GET einzeln mit ETag, If-None-Match -> 304
    href = next(iter(etags))
    get = _dav(client, db, "GET", href, credentials)
    assert get.status_code == 200 and get.headers["etag"] == etags[href]
    assert get.headers["content-type"].startswith("text/calendar")
    assert _dav(client, db, "GET", href, credentials, headers={"If-None-Match": etags[href]}).status_code == 304

    # «Verbindung erkannt»: letzter Abruf und Client-Familie
    row = db.scalar(select(CalDavConnection).where(CalDavConnection.public_id == credentials.connection.id))
    assert row.last_accessed_at is not None and row.last_client == "apple"


def test_options_needs_no_login_and_advertises_calendar_access(client, db):
    response = client.options("/api/caldav/")
    assert response.status_code == 200
    assert "calendar-access" in response.headers["dav"]
    assert "PROPFIND" in response.headers["allow"] and "REPORT" in response.headers["allow"]


def test_calendar_query_filters(client, db):
    tenant = make_tenant(db)
    app_user, user = _user(db, tenant.id)
    _todo(db, tenant.id, "Offen", assigned_user_id=app_user.id)
    done = _todo(db, tenant.id, "Erledigt", assigned_user_id=app_user.id, status="done")
    done.completed_at = datetime.now(UTC)
    db.flush()
    credentials = _connect(db, user)
    events = """<?xml version="1.0"?><c:calendar-query xmlns:d="DAV:" xmlns:c="urn:ietf:params:xml:ns:caldav">
<d:prop><d:getetag/></d:prop><c:filter><c:comp-filter name="VCALENDAR"><c:comp-filter name="VEVENT"/></c:comp-filter></c:filter></c:calendar-query>"""
    response = _dav(client, db, "REPORT", _list_path(credentials), credentials, body=events, depth="1")
    assert response.status_code == 207 and not _responses(_xml(response))
    # DAVx⁵/Thunderbird: nur unerledigte
    open_only = """<?xml version="1.0"?><c:calendar-query xmlns:d="DAV:" xmlns:c="urn:ietf:params:xml:ns:caldav">
<d:prop><d:getetag/><c:calendar-data/></d:prop><c:filter><c:comp-filter name="VCALENDAR"><c:comp-filter name="VTODO">
<c:prop-filter name="COMPLETED"><c:is-not-defined/></c:prop-filter></c:comp-filter></c:comp-filter></c:filter></c:calendar-query>"""
    response = _dav(client, db, "REPORT", _list_path(credentials), credentials, body=open_only, depth="1", agent=DAVX5_AGENT)
    assert "SUMMARY:Offen" in response.text and "SUMMARY:Erledigt" not in response.text
    everything = """<?xml version="1.0"?><c:calendar-query xmlns:d="DAV:" xmlns:c="urn:ietf:params:xml:ns:caldav">
<d:prop><c:calendar-data/></d:prop><c:filter><c:comp-filter name="VCALENDAR"><c:comp-filter name="VTODO"/></c:comp-filter></c:filter></c:calendar-query>"""
    response = _dav(client, db, "REPORT", _list_path(credentials), credentials, body=everything, depth="1")
    assert "SUMMARY:Offen" in response.text and "STATUS:COMPLETED" in response.text


def test_davx5_sync_collection(client, db):
    tenant = make_tenant(db)
    app_user, user = _user(db, tenant.id)
    first = _todo(db, tenant.id, "Erste", assigned_user_id=app_user.id)
    second = _todo(db, tenant.id, "Zweite", assigned_user_id=app_user.id)
    credentials = _connect(db, user)

    initial = _dav(client, db, "REPORT", _list_path(credentials), credentials, body=_sync(), agent=DAVX5_AGENT)
    assert initial.status_code == 207
    root = _xml(initial)
    token = root.findtext(_q(DAV, "sync-token"))
    assert token and len(_responses(root)) == 2

    # Unverändert: leere Antwort, gleicher Token
    again = _xml(_dav(client, db, "REPORT", _list_path(credentials), credentials, body=_sync(token), agent=DAVX5_AGENT))
    assert not _responses(again) and again.findtext(_q(DAV, "sync-token")) == token

    # Eine geändert, eine weg (abgebrochen) -> 200 bzw. 404
    first.task = "Erste (neu)"
    first.updated_at = datetime.now(UTC) + timedelta(seconds=5)
    second.todo_status_id = _status_id(db, "cancelled")
    db.flush()
    diff = _dav(client, db, "REPORT", _list_path(credentials), credentials, body=_sync(token), agent=DAVX5_AGENT)
    responses = _responses(_xml(diff))
    assert len(responses) == 2
    assert "SUMMARY:Erste (neu)" in diff.text
    removed = [href for href, resp in responses.items() if resp.findtext(_q(DAV, "status")) == "HTTP/1.1 404 Not Found"]
    assert removed == [f"{_list_path(credentials)}{second.public_id}.ics"]

    # Unbekannter Token -> valid-sync-token (Client synchronisiert neu)
    bad = _dav(client, db, "REPORT", _list_path(credentials), credentials, body=_sync("urn:hocx:sync:0000"), agent=DAVX5_AGENT)
    assert bad.status_code == 403 and "valid-sync-token" in bad.text


# --- Anmeldung, Widerruf, Mandanten ---------------------------------------------------------------


def test_wrong_password_revoke_and_session_revoke(client, db):
    tenant = make_tenant(db)
    app_user, user = _user(db, tenant.id)
    credentials = _connect(db, user)
    assert _dav(client, db, "PROPFIND", "/api/caldav/", credentials, body=PROPFIND_PRINCIPAL).status_code == 207

    wrong = SimpleNamespace(connection=credentials.connection, password="aaaaa-bbbbb-ccccc-ddddd-eeeee")
    assert _dav(client, db, "PROPFIND", "/api/caldav/", wrong, body=PROPFIND_PRINCIPAL).status_code == 401

    # «Überall abmelden» nach dem Ausstellen -> ungültig (wie Kalender-Abo), Anzeige «invalid»
    account = db.get(AppUser, app_user.id)
    account.session_revoke_at = datetime.now(UTC) + timedelta(seconds=1)
    db.flush()
    assert _dav(client, db, "PROPFIND", "/api/caldav/", credentials, body=PROPFIND_PRINCIPAL).status_code == 401
    assert routes.list_caldav_connections(_request(), db, user)[0].status == "invalid"

    # Neues Passwort -> wieder gültig, altes nicht
    account.session_revoke_at = datetime.now(UTC) - timedelta(minutes=1)
    db.flush()
    fresh = routes.reset_caldav_password(credentials.connection.id, _request(), db, user)
    assert _dav(client, db, "PROPFIND", "/api/caldav/", credentials, body=PROPFIND_PRINCIPAL).status_code == 401
    assert _dav(client, db, "PROPFIND", "/api/caldav/", fresh, body=PROPFIND_PRINCIPAL).status_code == 207

    # Widerruf -> 401, Löschjournal-Eintrag
    routes.revoke_caldav_connection(credentials.connection.id, db, user)
    assert _dav(client, db, "PROPFIND", "/api/caldav/", fresh, body=PROPFIND_PRINCIPAL).status_code == 401
    assert db.scalar(text("SELECT count(*) FROM erasure_journal WHERE kind = 'caldav_connection' AND subject_public_id = :id"),
                     {"id": credentials.connection.id}) == 1


def test_login_disabled_user_is_rejected(client, db):
    tenant = make_tenant(db)
    app_user, user = _user(db, tenant.id)
    credentials = _connect(db, user)
    db.get(AppUser, app_user.id).login_enabled = False
    db.flush()
    assert _dav(client, db, "PROPFIND", "/api/caldav/", credentials, body=PROPFIND_PRINCIPAL).status_code == 401


def test_password_is_only_stored_as_hash(db):
    tenant = make_tenant(db)
    _, user = _user(db, tenant.id)
    credentials = _connect(db, user)
    row = db.scalar(select(CalDavConnection).where(CalDavConnection.public_id == credentials.connection.id))
    assert row.secret_hash == connections.hash_secret(credentials.password)
    assert credentials.password not in str(row.sync_snapshot) and credentials.password not in row.username
    ticket = db.scalar(select(CalDavProfileTicket).where(CalDavProfileTicket.connection_id == row.id))
    assert credentials.password not in ticket.secret_encrypted and credentials.profile_token not in ticket.token_hash


def test_foreign_tenant_and_other_connection_are_404(client, db):
    tenant_a, tenant_b = make_tenant(db, name="A"), make_tenant(db, name="B")
    user_a_row, user_a = _user(db, tenant_a.id)
    user_b_row, user_b = _user(db, tenant_b.id)
    _todo(db, tenant_a.id, "A-Pendenz", assigned_user_id=user_a_row.id)
    foreign = _todo(db, tenant_b.id, "B-Geheim", assigned_user_id=user_b_row.id)
    cred_a = _connect(db, user_a, todo_scope="all")
    cred_b = _connect(db, user_b)

    # Pfad einer fremden Verbindung (anderer Mandant) mit eigenem Passwort -> 404, kein Inhalt
    other = f"/api/caldav/calendars/{cred_b.connection.id}/todos/"
    assert _dav(client, db, "PROPFIND", other, cred_a, body=PROPFIND_ETAGS, depth="1").status_code == 404
    # Fremde Pendenz unter dem eigenen Pfad -> 404 wie Unbekanntes
    foreign_href = f"{_list_path(cred_a)}{foreign.public_id}.ics"
    unknown_href = f"{_list_path(cred_a)}{uuid.uuid4()}.ics"
    foreign_get = _dav(client, db, "GET", foreign_href, cred_a)
    unknown_get = _dav(client, db, "GET", unknown_href, cred_a)
    assert foreign_get.status_code == unknown_get.status_code == 404
    assert foreign_get.content == unknown_get.content
    # Umfang «alle» zeigt nur den eigenen Mandanten
    listing = _dav(client, db, "PROPFIND", _list_path(cred_a), cred_a, body=PROPFIND_ETAGS, depth="1")
    assert str(foreign.public_id) not in listing.text and len(_responses(_xml(listing))) == 2
    # Verwaltung: fremde Verbindung -> 404
    with pytest.raises(Exception) as exc:
        routes.get_caldav_connection(cred_b.connection.id, _request(), db, user_a)
    assert getattr(exc.value, "status_code", None) == 404


def test_tag_filter_on_list(client, db):
    tenant = make_tenant(db)
    app_user, user = _user(db, tenant.id)
    _todo(db, tenant.id, "Lager-Sache", assigned_user_id=app_user.id, tags=["Lager"])
    _todo(db, tenant.id, "Vorstand-Sache", assigned_user_id=app_user.id, tags=["vorstand"])
    _todo(db, tenant.id, "Ohne Tag", assigned_user_id=app_user.id)
    credentials = _connect(db, user, filter_tags=["lager", "VORSTAND"])
    response = _dav(client, db, "REPORT", _list_path(credentials), credentials, body=_sync())
    assert "Lager-Sache" in response.text and "Vorstand-Sache" in response.text and "Ohne Tag" not in response.text
    assert routes.preview_caldav_connection(CalDavPreview(filter_tags=["Lager"]), db, user).count == 1
    assert routes.preview_caldav_connection(CalDavPreview(), db, user).count == 3


# --- Schreiben ---------------------------------------------------------------------------------


def _ics_for(client, db, credentials, href) -> str:
    return _dav(client, db, "GET", href, credentials).text


def _complete(ics: str) -> str:
    return ics.replace("STATUS:NEEDS-ACTION", "STATUS:COMPLETED\r\nCOMPLETED:20261122T101500Z\r\nPERCENT-COMPLETE:100")


def _put(client, db, credentials, href, body, etag=None):
    headers = {"Content-Type": "text/calendar; charset=utf-8"}
    if etag:
        headers["If-Match"] = etag
    return _dav(client, db, "PUT", href, credentials, body=body, headers=headers)


def _audit_actions(db, todo_id: int) -> list[str]:
    return list(db.scalars(text("SELECT action FROM audit_log WHERE entity_type = 'protocol_todo' AND entity_id = :id ORDER BY id"), {"id": todo_id}))


def test_read_only_by_default(client, db):
    tenant = make_tenant(db)
    app_user, user = _user(db, tenant.id)
    todo = _todo(db, tenant.id, "Abhaken?", assigned_user_id=app_user.id)
    credentials = _connect(db, user)
    assert credentials.connection.write_state == "off"
    href = f"{_list_path(credentials)}{todo.public_id}.ics"
    etag = _hrefs_and_etags(client, db, credentials)[href]
    response = _put(client, db, credentials, href, _complete(_ics_for(client, db, credentials, href)), etag)
    assert response.status_code == 403 and "etag" not in response.headers
    db.refresh(todo)
    assert todo.todo_status_id == _status_id(db, "open")


def test_complete_and_reopen_when_enabled(client, db):
    tenant = make_tenant(db)
    app_user, user = _user(db, tenant.id, role="reader")  # reader: todos.complete_own
    todo = _todo(db, tenant.id, "Abhaken!", assigned_user_id=app_user.id, due=date(2026, 12, 3))
    credentials = _connect(db, user, allow_complete=True)
    assert credentials.connection.write_state == "on"
    href = f"{_list_path(credentials)}{todo.public_id}.ics"

    # Liste bietet nur «Inhalt ändern» an, nie bind (neu) / unbind (löschen)
    listing = _dav(client, db, "PROPFIND", _list_path(credentials), credentials, body=PROPFIND_LISTS, depth="0")
    assert "write-content" in listing.text and "<d:bind" not in listing.text and "unbind" not in listing.text

    etag = _hrefs_and_etags(client, db, credentials)[href]
    ics = _ics_for(client, db, credentials, href)
    done = _put(client, db, credentials, href, _complete(ics), etag)
    assert done.status_code == 204 and "etag" not in done.headers
    db.refresh(todo)
    assert todo.todo_status_id == _status_id(db, "done") and todo.completed_at is not None
    assert "todo.completed_via_caldav" in _audit_actions(db, todo.id)

    # Wieder öffnen (iOS: STATUS:NEEDS-ACTION ohne COMPLETED)
    new_etag = _hrefs_and_etags(client, db, credentials)[href]
    reopened = _put(client, db, credentials, href, ics, new_etag)
    assert reopened.status_code == 204
    db.refresh(todo)
    assert todo.todo_status_id == _status_id(db, "open") and todo.completed_at is None
    assert "todo.reopened_via_caldav" in _audit_actions(db, todo.id)


def test_only_status_changes_are_accepted(client, db):
    tenant = make_tenant(db)
    app_user, user = _user(db, tenant.id)
    todo = _todo(db, tenant.id, "Titel bleibt", assigned_user_id=app_user.id, due=date(2026, 12, 3))
    credentials = _connect(db, user, allow_complete=True)
    href = f"{_list_path(credentials)}{todo.public_id}.ics"
    ics = _ics_for(client, db, credentials, href)
    etag = _hrefs_and_etags(client, db, credentials)[href]

    assert _put(client, db, credentials, href, ics.replace("Titel bleibt", "Anderer Titel"), etag).status_code == 403
    assert _put(client, db, credentials, href, ics.replace("20261203", "20261224"), etag).status_code == 403
    # Veralteter Stand -> 412, Server gewinnt
    assert _put(client, db, credentials, href, _complete(ics), '"veraltet"').status_code == 412
    # Neu anlegen, löschen, Listen anlegen, verschieben: abgelehnt
    new_href = f"{_list_path(credentials)}{uuid.uuid4()}.ics"
    assert _put(client, db, credentials, new_href, ics, None).status_code == 403
    assert _dav(client, db, "DELETE", href, credentials).status_code == 403
    assert _dav(client, db, "MKCALENDAR", f"/api/caldav/calendars/{credentials.connection.id}/neu/", credentials).status_code == 403
    assert _dav(client, db, "MOVE", href, credentials).status_code == 403
    # PROPPATCH (Farbe/Reihenfolge): 207 mit 403 je Eigenschaft, keine Fehlerschleife
    proppatch = """<?xml version="1.0"?><A:propertyupdate xmlns:A="DAV:" xmlns:D="http://apple.com/ns/ical/">
<A:set><A:prop><D:calendar-color>#FF0000</D:calendar-color></A:prop></A:set></A:propertyupdate>"""
    response = _dav(client, db, "PROPPATCH", _list_path(credentials), credentials, body=proppatch)
    assert response.status_code == 207 and "HTTP/1.1 403 Forbidden" in response.text
    # Nichts Erlaubtes geändert (z. B. Erinnerungsalarm am Gerät) -> angenommen, ohne Wirkung
    unchanged = _put(client, db, credentials, href, ics.replace("END:VTODO", "BEGIN:VALARM\r\nTRIGGER:-PT15M\r\nACTION:DISPLAY\r\nEND:VALARM\r\nEND:VTODO"), etag)
    assert unchanged.status_code == 204
    db.refresh(todo)
    assert todo.task == "Titel bleibt" and todo.todo_status_id == _status_id(db, "open")


def test_tenant_block_overrides_connection(client, db):
    tenant = make_tenant(db)
    app_user, user = _user(db, tenant.id, role="admin")
    admin = make_current_user(tenant.id, role="admin", user_id=app_user.id)
    todo = _todo(db, tenant.id, "Gesperrt", assigned_user_id=app_user.id)
    credentials = _connect(db, user, allow_complete=True)
    assert routes.get_caldav_settings(db, admin).write_allowed is True
    routes.update_caldav_settings(CalDavTenantSettings(write_allowed=False), db, admin)
    assert routes.get_caldav_connection(credentials.connection.id, _request(), db, user).write_state == "blocked"
    href = f"{_list_path(credentials)}{todo.public_id}.ics"
    listing = _dav(client, db, "PROPFIND", _list_path(credentials), credentials, body=PROPFIND_LISTS, depth="0")
    assert "write-content" not in listing.text
    etag = _hrefs_and_etags(client, db, credentials)[href]
    assert _put(client, db, credentials, href, _complete(_ics_for(client, db, credentials, href)), etag).status_code == 403


def test_settings_need_settings_manage(db):
    tenant = make_tenant(db)
    _, reader = _user(db, tenant.id, role="reader")
    with pytest.raises(Exception) as exc:
        routes.update_caldav_settings(CalDavTenantSettings(write_allowed=False), db, reader)
    assert getattr(exc.value, "status_code", None) == 403
    assert db.get(Tenant, tenant.id).caldav_write_allowed is True


def test_reader_cannot_complete_todos_of_others(client, db):
    tenant = make_tenant(db)
    app_user, user = _user(db, tenant.id, role="reader")
    other = _todo(db, tenant.id, "Fremde Aufgabe")
    credentials = _connect(db, user, todo_scope="all", allow_complete=True)
    href = f"{_list_path(credentials)}{other.public_id}.ics"
    # Seit 1.14 sieht die Leserin eine fremde Pendenz ohne Protokoll gar nicht (todo_visibility) -
    # sie fehlt in der Liste, und ein PUT auf die erratene Adresse ändert nichts
    assert href not in _hrefs_and_etags(client, db, credentials)
    assert _put(client, db, credentials, href, "BEGIN:VCALENDAR\r\nEND:VCALENDAR\r\n", '"x"').status_code in (403, 404, 412)
    db.refresh(other)
    assert other.todo_status_id == _status_id(db, "open")


def test_xml_attacks_are_rejected(client, db):
    tenant = make_tenant(db)
    _, user = _user(db, tenant.id)
    credentials = _connect(db, user)
    xxe = """<?xml version="1.0"?><!DOCTYPE d [<!ENTITY x SYSTEM "file:///etc/passwd">]>
<d:propfind xmlns:d="DAV:"><d:prop><d:displayname>&x;</d:displayname></d:prop></d:propfind>"""
    response = _dav(client, db, "PROPFIND", "/api/caldav/", credentials, body=xxe)
    assert response.status_code == 400 and "root:" not in response.text
    big = "<d:propfind xmlns:d=\"DAV:\">" + "<d:prop/>" * 40000 + "</d:propfind>"
    assert _dav(client, db, "PROPFIND", "/api/caldav/", credentials, body=big).status_code in (400, 413)
    # Viele unbekannte Eigenschaften mit Depth 1 vervielfachten sonst die Antwort (Review M1)
    many = '<d:propfind xmlns:d="DAV:" xmlns:x="urn:x"><d:prop>' + "".join(f"<x:p{i}/>" for i in range(5000)) + "</d:prop></d:propfind>"
    assert _dav(client, db, "PROPFIND", _list_path(credentials), credentials, body=many, depth="1").status_code == 400
    # Ohne Anmeldung wird der Body gar nicht gelesen, zu grosse Bodies sofort abgewiesen
    assert _dav(client, db, "PROPFIND", "/api/caldav", body="x" * 200_000).status_code == 401
    assert _dav(client, db, "PROPFIND", "/api/caldav", credentials, body="x" * 300_000).status_code == 413


def test_control_characters_in_titles_keep_the_list_readable(client, db):
    tenant = make_tenant(db)
    app_user, user = _user(db, tenant.id)
    _todo(db, tenant.id, "Kaputt\x0bter Titel", assigned_user_id=app_user.id)
    credentials = _connect(db, user)
    response = _dav(client, db, "PROPFIND", _list_path(credentials), credentials, body=PROPFIND_LISTS.replace("<A:resourcetype/>", "<A:resourcetype/><A:displayname/>"), depth="1")
    assert response.status_code == 207 and _xml(response) is not None


def test_failed_logins_are_rate_limited(client, db):
    wrong = SimpleNamespace(connection=SimpleNamespace(username="hocx-niemandxx"), password="aaaaa-bbbbb-ccccc-ddddd-eeeee")
    codes = [_dav(client, db, "PROPFIND", "/api/caldav/", wrong).status_code for _ in range(12)]
    assert codes[0] == 401 and 429 in codes


# --- Apple-Profil --------------------------------------------------------------------------------


PROFILE_DL_PREFIX = "/api/public/caldav-profile/d/"


def _post_profile(client, db, token: str):
    response = client.post("/api/public/caldav-profile", data={"token": token}, follow_redirects=False)
    bind_tenant_scope(db, None)
    return response


def test_profile_download_is_single_use(client, db):
    tenant = make_tenant(db)
    _, user = _user(db, tenant.id)
    credentials = _connect(db, user)
    # POST löst das Ticket ein und leitet auf den kurzlebigen GET-Download um (Post/Redirect/Get:
    # Safari auf iOS lädt Dateien aus POST-Antworten per GET nach -> früher 405)
    response = _post_profile(client, db, credentials.profile_token)
    assert response.status_code == 303
    location = response.headers["location"]
    assert location.startswith(PROFILE_DL_PREFIX) and location.endswith("/hocx-pendenzen.mobileconfig")
    assert credentials.profile_token not in location
    assert response.headers["cache-control"] == "no-store"
    download = client.get(location)
    assert download.status_code == 200
    assert download.headers["content-type"].startswith("application/x-apple-aspen-config")
    assert download.headers["cache-control"] == "no-store"
    assert download.headers["referrer-policy"] == "no-referrer"
    assert "noindex" in download.headers["x-robots-tag"]
    assert download.headers["content-disposition"] == 'attachment; filename="hocx-pendenzen.mobileconfig"'
    assert credentials.password.encode() in download.content
    assert f"/api/caldav/principals/{credentials.connection.id}/".encode() in download.content
    # iOS fragt evtl. doppelt an: zweiter Abruf innerhalb der TTL klappt
    assert client.get(location).content == download.content
    # Ticket nur einmal
    again = _post_profile(client, db, credentials.profile_token)
    assert again.status_code == 303 and again.headers["location"] == "/connections/apple-profile#expired"
    assert db.scalar(select(CalDavProfileTicket).where(CalDavProfileTicket.token_hash == connections.hash_secret(credentials.profile_token))) is None


def test_profile_download_fetch_limit_and_unknown_id(client, db):
    tenant = make_tenant(db)
    _, user = _user(db, tenant.id)
    credentials = _connect(db, user)
    location = _post_profile(client, db, credentials.profile_token).headers["location"]
    codes = [client.get(location, follow_redirects=False).status_code for _ in range(profile_download.MAX_FETCHES + 1)]
    assert codes == [200] * profile_download.MAX_FETCHES + [303]
    exhausted = client.get(location, follow_redirects=False)
    unknown = client.get(PROFILE_DL_PREFIX + "x" * 43 + "/hocx-pendenzen.mobileconfig", follow_redirects=False)
    # Gleiche Antwort für ausgeschöpft und unbekannt
    for response in (exhausted, unknown):
        assert response.status_code == 303 and response.headers["location"] == "/connections/apple-profile#expired"


def test_profile_download_expires_after_ttl(client, db):
    tenant = make_tenant(db)
    _, user = _user(db, tenant.id)
    credentials = _connect(db, user)
    location = _post_profile(client, db, credentials.profile_token).headers["location"]
    download_id = location[len(PROFILE_DL_PREFIX):].split("/")[0]
    key = profile_download._key(download_id)
    redis = get_redis_sync()
    assert 0 < redis.ttl(key) <= profile_download.TTL_SECONDS
    # Weder ID noch Klartext in Redis, nur der verschlüsselte Inhalt
    stored = redis.hget(key, "p")
    assert credentials.password not in stored and download_id not in key
    redis.delete(key)  # wie nach Ablauf der TTL
    expired = client.get(location, follow_redirects=False)
    assert expired.status_code == 303 and expired.headers["location"] == "/connections/apple-profile#expired"


def test_get_on_profile_post_route_redirects_to_page(client):
    response = client.get("/api/public/caldav-profile", follow_redirects=False)
    assert response.status_code == 303 and response.headers["location"] == "/connections/apple-profile"


def test_profile_download_falls_back_to_direct_response_without_redis(client, db, monkeypatch):
    tenant = make_tenant(db)
    _, user = _user(db, tenant.id)
    credentials = _connect(db, user)

    def broken(_data):
        raise ConnectionError("redis weg")

    monkeypatch.setattr(profile_download, "store", broken)
    response = _post_profile(client, db, credentials.profile_token)
    assert response.status_code == 200
    assert response.headers["content-type"].startswith("application/x-apple-aspen-config")


def test_profile_download_get_without_redis_leads_to_page(client, monkeypatch):
    def broken(_download_id):
        raise ConnectionError("redis weg")

    monkeypatch.setattr(profile_download, "fetch", broken)
    response = client.get(PROFILE_DL_PREFIX + "x" * 43 + "/hocx-pendenzen.mobileconfig", follow_redirects=False)
    assert response.status_code == 303 and response.headers["location"] == "/connections/apple-profile#expired"


def test_profile_download_rejects_undecryptable_content():
    redis = get_redis_sync()
    key = profile_download._key("kaputt")
    redis.hset(key, mapping={"p": "kein-fernet-token", "n": 0})
    redis.expire(key, 30)
    assert profile_download.fetch("kaputt") is None


def test_profile_download_path_is_redacted_in_error_log():
    assert redact_path(PROFILE_DL_PREFIX + "geheim/hocx-pendenzen.mobileconfig") == PROFILE_DL_PREFIX + "<id>/hocx-pendenzen.mobileconfig"


def test_expired_profile_ticket(client, db):
    tenant = make_tenant(db)
    _, user = _user(db, tenant.id)
    credentials = _connect(db, user)
    ticket = db.scalar(select(CalDavProfileTicket).where(CalDavProfileTicket.token_hash == connections.hash_secret(credentials.profile_token)))
    ticket.expires_at = datetime.now(UTC) - timedelta(seconds=1)
    db.flush()
    response = _post_profile(client, db, credentials.profile_token)
    assert response.status_code == 303 and response.headers["location"] == "/connections/apple-profile#expired"


# --- Kalender-Abo: Tag-Filter ---------------------------------------------------------------------


def test_feed_tag_filter_events_and_todos(db):
    tenant = make_tenant(db)
    app_user, user = _user(db, tenant.id)
    today = swiss_today()
    db.add_all([
        Event(tenant_id=tenant.id, title="Lagerwoche", event_date=today + timedelta(days=3), tag="Lager", event_category_id=1),
        Event(tenant_id=tenant.id, title="Sitzung", event_date=today + timedelta(days=4), tag="Vorstand", event_category_id=1),
        Event(tenant_id=tenant.id, title="Ohne", event_date=today + timedelta(days=5), event_category_id=1),
    ])
    _todo(db, tenant.id, "Zelte", assigned_user_id=app_user.id, due=today + timedelta(days=2), tags=["Lager", "Material"])
    _todo(db, tenant.id, "Protokoll", assigned_user_id=app_user.id, due=today + timedelta(days=2), tags=["Vorstand"])
    db.flush()

    options = feed_routes.calendar_feed_tag_options(db, user)
    assert options.events == ["Lager", "Vorstand"] and options.todos == ["Lager", "Material", "Vorstand"]

    assert feed_routes.preview_calendar_feed("events", CalendarFeedPreview(filter_tags=["lager"]), db, user).count == 1
    assert feed_routes.preview_calendar_feed("events", CalendarFeedPreview(), db, user).count == 3
    assert feed_routes.preview_calendar_feed("todos", CalendarFeedPreview(filter_tags=["material", "vorstand"]), db, user).count == 2

    from fastapi import Response

    read = feed_routes.upsert_calendar_feed("events", CalendarFeedUpsert(calendar_name="T", filter_tags=["Lager", " lager "]), Response(), db, user)
    assert read.filter_tags == ["Lager"]
    token = read.path.removeprefix("/api/public/calendar/").removesuffix(".ics")
    body = feed_routes.get_calendar_feed(token, SimpleNamespace(headers={}, client=SimpleNamespace(host="198.51.100.7")), db).body.decode()
    bind_tenant_scope(db, None)
    assert "Lagerwoche" in body and "Sitzung" not in body and "Ohne" not in body

    # Filter nachträglich ändern: gleiche URL
    changed = feed_routes.upsert_calendar_feed("events", CalendarFeedUpsert(calendar_name="T", filter_tags=[]), Response(), db, user)
    assert changed.path == read.path and changed.filter_tags == []


def test_feed_tag_filter_validation(db):
    tenant = make_tenant(db)
    _, user = _user(db, tenant.id)
    with pytest.raises(Exception) as exc:
        feed_routes.preview_calendar_feed("todos", CalendarFeedPreview(filter_tags=["x" * 200]), db, user)
    assert getattr(exc.value, "status_code", None) == 422


# --- 1.9-Review: Restore bringt kein altes CalDAV-Passwort bzw. keine alte Abo-URL zurück --------


def _journal(db, kind: str, public_id) -> list:
    from app.services import erasure_journal

    since = datetime.now(UTC) - timedelta(hours=1)
    return [entry for entry in erasure_journal.entries_since(db, since) if entry.kind == kind and entry.subject_public_id == public_id]


def test_restore_replays_caldav_password_reset(client, db):
    from app.services import erasure_journal

    tenant = make_tenant(db)
    _, user = _user(db, tenant.id)
    old = _connect(db, user)
    row = db.scalar(select(CalDavConnection).where(CalDavConnection.public_id == old.connection.id))
    old_hash = row.secret_hash
    fresh = routes.reset_caldav_password(old.connection.id, _request(), db, user)
    entries = _journal(db, "caldav_secret", old.connection.id)
    assert len(entries) == 1

    # Restore eines Stands von vor dem Reset: das alte Passwort wäre wieder gültig ...
    row.secret_hash = old_hash
    db.flush()
    assert _dav(client, db, "PROPFIND", "/api/caldav/", old, body=PROPFIND_PRINCIPAL).status_code == 207
    # ... bis das Löschjournal nachgespielt ist: dann gilt weder das alte noch ein bekanntes Passwort
    result = erasure_journal.apply(db, entries)
    assert result["applied"] == 1
    assert _dav(client, db, "PROPFIND", "/api/caldav/", old, body=PROPFIND_PRINCIPAL).status_code == 401
    assert _dav(client, db, "PROPFIND", "/api/caldav/", fresh, body=PROPFIND_PRINCIPAL).status_code == 401
    # Die Verbindung bleibt, ein neues Passwort lässt sich setzen
    again = routes.reset_caldav_password(old.connection.id, _request(), db, user)
    assert _dav(client, db, "PROPFIND", "/api/caldav/", again, body=PROPFIND_PRINCIPAL).status_code == 207


def test_restore_replays_calendar_feed_token_and_delete(db):
    from fastapi import Response

    from app.models.entities import CalendarFeed
    from app.services import calendar_feed_service, erasure_journal

    tenant = make_tenant(db)
    _, user = _user(db, tenant.id)
    feed_routes.upsert_calendar_feed("events", CalendarFeedUpsert(calendar_name="T"), Response(), db, user)
    feed = db.scalar(select(CalendarFeed).where(CalendarFeed.user_id == user.user_id, CalendarFeed.kind == "events"))
    old_hash = feed.token_hash
    calendar_feed_service.regenerate_token(db, feed)
    entries = _journal(db, "calendar_feed_token", feed.public_id)
    assert len(entries) == 1
    feed.token_hash = old_hash  # Stand von vor der neuen URL
    db.flush()
    assert erasure_journal.apply(db, entries)["applied"] == 1
    db.refresh(feed)
    assert feed.token_hash != old_hash

    public_id = feed.public_id
    calendar_feed_service.delete(db, feed)
    entries = _journal(db, "calendar_feed", public_id)
    assert len(entries) == 1
    # Ein wiederhergestelltes Abo mit derselben ID verschwindet beim Nachspielen
    feed_routes.upsert_calendar_feed("events", CalendarFeedUpsert(calendar_name="T"), Response(), db, user)
    restored = db.scalar(select(CalendarFeed).where(CalendarFeed.user_id == user.user_id, CalendarFeed.kind == "events"))
    restored.public_id = public_id
    db.flush()
    assert erasure_journal.apply(db, entries)["applied"] == 1
    assert db.scalar(select(CalendarFeed).where(CalendarFeed.public_id == public_id)) is None


def test_write_policy_for_wizard(db):
    """Assistent «Optionen»: Abhaken erlaubt, vom Verein gesperrt oder ohne eigene Berechtigung (1.11)."""
    tenant = make_tenant(db)
    app_user, user = _user(db, tenant.id, role="admin")
    admin = make_current_user(tenant.id, role="admin", user_id=app_user.id)
    assert routes.get_caldav_write_policy(db, user).write_policy == "allowed"
    viewer = make_current_user(tenant.id, role="reader", user_id=app_user.id, permissions=frozenset({"meetings.read"}))
    assert routes.get_caldav_write_policy(db, viewer).write_policy == "no_permission"
    routes.update_caldav_settings(CalDavTenantSettings(write_allowed=False), db, admin)
    # Vereinssperre geht vor: auch wer abhaken dürfte, sieht «gesperrt»
    assert routes.get_caldav_write_policy(db, user).write_policy == "blocked"
    assert routes.get_caldav_write_policy(db, viewer).write_policy == "blocked"
    nobody = make_current_user(tenant.id, role="reader", user_id=app_user.id, permissions=frozenset())
    with pytest.raises(Exception) as exc:
        routes.get_caldav_write_policy(db, nobody)
    assert getattr(exc.value, "status_code", None) == 403
