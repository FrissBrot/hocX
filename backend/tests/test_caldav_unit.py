"""CalDAV ohne Datenbank: XML sicher lesen, VTODO schreiben/lesen, Anmeldung, Sync-Historie, Profil.

Die Protokoll-Abläufe mit echten Pendenzen und Mandanten stehen in test_caldav.py."""
from __future__ import annotations

import base64
import plistlib
import uuid
from datetime import UTC, date, datetime, timedelta
from types import SimpleNamespace

import pytest

from app.schemas.protocol import TodoListItem
from app.services.caldav import connections, ical, profile, xmlio
from app.services.caldav.xmlio import CALDAV, DAV, qname


# --- XML -------------------------------------------------------------------------------------


def test_parse_rejects_external_entities_and_dtd():
    xxe = b"""<?xml version="1.0"?>
<!DOCTYPE d [<!ENTITY x SYSTEM "file:///etc/passwd">]>
<d:propfind xmlns:d="DAV:"><d:prop><d:displayname>&x;</d:displayname></d:prop></d:propfind>"""
    with pytest.raises(xmlio.XmlRequestError):
        xmlio.parse(xxe)


def test_parse_rejects_billion_laughs():
    bomb = b"""<?xml version="1.0"?>
<!DOCTYPE lolz [<!ENTITY lol "lol"><!ENTITY lol2 "&lol;&lol;&lol;&lol;&lol;&lol;&lol;&lol;&lol;&lol;">]>
<d:propfind xmlns:d="DAV:"><d:prop>&lol2;</d:prop></d:propfind>"""
    with pytest.raises(xmlio.XmlRequestError):
        xmlio.parse(bomb)


def test_parse_limits_size_and_depth():
    with pytest.raises(xmlio.XmlRequestError):
        xmlio.parse(b"<a>" + b"x" * (xmlio.MAX_XML_BYTES + 1) + b"</a>")
    deep = b"<a>" * (xmlio.MAX_DEPTH + 2) + b"</a>" * (xmlio.MAX_DEPTH + 2)
    with pytest.raises(xmlio.XmlRequestError):
        xmlio.parse(deep)
    with pytest.raises(xmlio.XmlRequestError):
        xmlio.parse(b"<a><b></a>")


def test_prop_request_from_ios_propfind():
    body = b"""<?xml version="1.0" encoding="UTF-8"?>
<A:propfind xmlns:A="DAV:"><A:prop><A:current-user-principal/><A:principal-URL/><A:resourcetype/></A:prop></A:propfind>"""
    request = xmlio.prop_request(xmlio.parse(body))
    assert request.names == (qname(DAV, "current-user-principal"), qname(DAV, "principal-URL"), qname(DAV, "resourcetype"))
    assert xmlio.prop_request(None).allprop


def test_response_escapes_values_and_uses_fixed_prefixes():
    root = xmlio.multistatus()
    xmlio.add_response(root, "/api/caldav/x/", {qname(DAV, "displayname"): "<script>&</script>"}, [qname(CALDAV, "nope")])
    out = xmlio.serialize(root).decode()
    assert "&lt;script&gt;&amp;&lt;/script&gt;" in out
    assert "<d:multistatus" in out and 'xmlns:cal="urn:ietf:params:xml:ns:caldav"' in out
    assert "HTTP/1.1 404 Not Found" in out
    # Antwort ist wieder lesbares XML
    assert xmlio.parse(out.encode()) is not None


# --- VTODO -----------------------------------------------------------------------------------


def _item(**overrides) -> TodoListItem:
    now = datetime(2026, 11, 20, 8, 0, tzinfo=UTC)
    values = dict(
        id=uuid.uuid4(), sort_index=0, task="Hütte reservieren, Schlüssel; holen", todo_status_id=1, todo_status_code="open",
        created_at=now, updated_at=now, resolved_due_date=date(2026, 12, 1), tags=["Lager"],
    )
    values.update(overrides)
    return TodoListItem(**values)


def test_render_vtodo_is_stable_and_escaped():
    todo = _item()
    first = ical.render(todo, url="https://app.example/todos")
    assert first == ical.render(todo, url="https://app.example/todos")
    assert "BEGIN:VTODO" in first and "STATUS:NEEDS-ACTION" in first
    assert "SUMMARY:Hütte reservieren\\, Schlüssel\\; holen" in first
    assert "DUE;VALUE=DATE:20261201" in first
    assert "URL;VALUE=URI:https://app.example/todos" in first
    assert all(len(line.encode()) <= 75 for line in first.split("\r\n"))


def test_render_done_has_completed():
    todo = _item(todo_status_code="done", completed_at=datetime(2026, 11, 21, 9, 0, tzinfo=UTC))
    body = ical.render(todo, url=None)
    assert "STATUS:COMPLETED" in body and "COMPLETED:20261121T090000Z" in body


IOS_PUT = (
    "BEGIN:VCALENDAR\r\nVERSION:2.0\r\nPRODID:-//Apple Inc.//iOS 18.1//EN\r\nBEGIN:VTODO\r\n"
    "COMPLETED:20261122T101500Z\r\nCREATED:20261120T080000Z\r\nDTSTAMP:20261122T101500Z\r\n"
    "DUE;VALUE=DATE:20261201\r\nLAST-MODIFIED:20261122T101500Z\r\nPERCENT-COMPLETE:100\r\nSTATUS:COMPLETED\r\n"
    "SUMMARY:Hütte reservieren\\, Schlüssel\\; holen\r\nUID:{uid}\r\nX-APPLE-SORT-ORDER:12345\r\n"
    "BEGIN:VALARM\r\nACTION:DISPLAY\r\nTRIGGER:-PT15M\r\nUID:alarm-1\r\nEND:VALARM\r\nEND:VTODO\r\nEND:VCALENDAR\r\n"
)


def test_parse_ios_put():
    uid = ical.uid_for(uuid.uuid4())
    incoming = ical.parse_put(IOS_PUT.format(uid=uid).encode())
    assert incoming.uid == uid  # nicht die UID des VALARM
    assert incoming.status == "COMPLETED"
    assert incoming.summary == "Hütte reservieren, Schlüssel; holen"
    assert incoming.due == date(2026, 12, 1)


def test_parse_put_utc_due_counts_as_local_day_and_folding():
    body = (
        "BEGIN:VCALENDAR\r\nBEGIN:VTODO\r\nUID:todo-x@hocx\r\nDUE:20261130T230000Z\r\nSUMMARY:Lan\r\n g\r\nEND:VTODO\r\nEND:VCALENDAR\r\n"
    ).encode()
    incoming = ical.parse_put(body)
    assert incoming.due == date(2026, 12, 1)
    assert incoming.summary == "Lang"
    assert incoming.status == "NEEDS-ACTION"


def test_parse_put_rejects_garbage_and_multiple_todos():
    with pytest.raises(ical.IcsRequestError):
        ical.parse_put(b"\xff\xfe")
    with pytest.raises(ical.IcsRequestError):
        ical.parse_put(b"BEGIN:VCALENDAR\r\nBEGIN:VTODO\r\nUID:a\r\nEND:VTODO\r\nBEGIN:VTODO\r\nUID:b\r\nEND:VTODO\r\nEND:VCALENDAR\r\n")
    with pytest.raises(ical.IcsRequestError):
        ical.parse_put(b"x" * (ical.MAX_ICS_BYTES + 1))


# --- Anmeldung ---------------------------------------------------------------------------------


def _basic(user: str, password: str) -> str:
    return "Basic " + base64.b64encode(f"{user}:{password}".encode()).decode()


def test_password_and_username_format():
    password = connections.generate_password()
    assert len(password) == 29 and password.count("-") == 4
    assert set(password.replace("-", "")) <= set(connections._ALPHABET)
    assert connections.generate_password() != password
    username = connections.generate_username()
    assert username.startswith("hocx-") and len(username) == 15


def test_parse_basic():
    assert connections.parse_basic(_basic("HOCX-abc", "p:w")) == ("hocx-abc", "p:w")
    assert connections.parse_basic(None) is None
    assert connections.parse_basic("Bearer abc") is None
    assert connections.parse_basic("Basic !!!") is None
    assert connections.parse_basic(_basic("u", "")) is None
    assert connections.parse_basic(_basic("u" * 50, "pw")) is None
    assert connections.parse_basic("Basic " + "A" * 600) is None


@pytest.mark.parametrize(
    ("agent", "family"),
    [
        ("iOS/18.1 (22B83) dataaccessd/1.0", "apple"),
        ("macOS/15.1 (24B83) CalendarAgent/1000", "apple"),
        ("DAVx5/4.4.3-ose (2024/09/01; dav4jvm; okhttp/4.12.0) Android/14", "davx5"),
        ("Mozilla/5.0 (X11; Linux x86_64; rv:128.0) Gecko/20100101 Thunderbird/128.4.0", "thunderbird"),
        (None, "other"),
    ],
)
def test_client_family(agent, family):
    assert connections.client_family(agent) == family


# --- Sync-Historie -----------------------------------------------------------------------------


class _Db:
    def commit(self):
        pass


def _member(name: str, etag: str):
    return connections.Member(name=name, todo=None, ics="", etag=f'"{etag}"')


def test_sync_history_diff_and_unknown_token():
    connection = SimpleNamespace(list_name="Liste", sync_snapshot=None)
    first = [_member("a.ics", "1" * 32), _member("b.ics", "2" * 32)]
    token1 = connections.sync_token(first, connection)
    connections.remember(_Db(), connection, token1, first)
    second = [_member("a.ics", "3" * 32), _member("c.ics", "4" * 32)]
    token2 = connections.sync_token(second, connection)
    assert token2 != token1
    changed, removed = connections.changes_since(connection, token1, second)
    assert [m.name for m in changed] == ["a.ics", "c.ics"]
    assert removed == ["b.ics"]
    assert connections.changes_since(connection, "urn:hocx:sync:unknown", second) is None
    # Historie bleibt begrenzt
    for i in range(connections.SYNC_HISTORY + 3):
        items = [_member("a.ics", f"{i:032d}")]
        connections.remember(_Db(), connection, connections.sync_token(items, connection), items)
    assert len(connection.sync_snapshot["history"]) == connections.SYNC_HISTORY


def test_completed_todos_drop_out_after_window():
    now = datetime(2026, 11, 29, tzinfo=UTC)
    assert connections._included(_item(todo_status_code="open"), now=now)
    assert connections._included(_item(todo_status_code="done", completed_at=now - timedelta(days=5)), now=now)
    assert not connections._included(_item(todo_status_code="done", completed_at=now - timedelta(days=40)), now=now)
    assert not connections._included(_item(todo_status_code="cancelled"), now=now)
    assert not connections._included(_item(pending_delete=True), now=now)


# --- Profil ------------------------------------------------------------------------------------


def test_mobileconfig_payload():
    connection_id = uuid.uuid4()
    data = profile.build(
        host="app.verein.example", port=443, use_ssl=True,
        principal_url=f"https://app.verein.example/api/caldav/principals/{connection_id}/",
        username="hocx-abcdefghij", password="aaaaa-bbbbb-ccccc-ddddd-eeeee",
        account_description="hocX – Pendenzen (Verein & Co <x>)", profile_name="hocX", organization="Verein & Co",
        connection_id=connection_id,
    )
    parsed = plistlib.loads(data)
    payload = parsed["PayloadContent"][0]
    assert parsed["PayloadType"] == "Configuration"
    assert payload["PayloadType"] == "com.apple.caldav.account"
    assert payload["CalDAVHostName"] == "app.verein.example" and payload["CalDAVPort"] == 443 and payload["CalDAVUseSSL"] is True
    assert payload["CalDAVPassword"] == "aaaaa-bbbbb-ccccc-ddddd-eeeee"
    assert payload["PayloadIdentifier"].startswith("example.verein.app.hocx.caldav.")
    assert payload["CalDAVAccountDescription"] == "hocX – Pendenzen (Verein & Co <x>)"
    # Gleiche Verbindung -> gleiche UUIDs (Neuinstallation ersetzt)
    assert plistlib.loads(profile.build(
        host="app.verein.example", port=443, use_ssl=True, principal_url="x", username="u", password="p",
        account_description="a", profile_name="b", organization="c", connection_id=connection_id,
    ))["PayloadUUID"] == parsed["PayloadUUID"]


def test_too_many_requested_properties_are_rejected():
    props = "".join(f"<x:p{i}/>" for i in range(xmlio.MAX_PROPS + 1))
    body = f'<d:propfind xmlns:d="DAV:" xmlns:x="urn:x"><d:prop>{props}</d:prop></d:propfind>'.encode()
    with pytest.raises(xmlio.XmlRequestError):
        xmlio.prop_request(xmlio.parse(body))


def test_control_characters_never_break_the_xml_answer():
    root = xmlio.multistatus()
    xmlio.add_response(root, "/api/caldav/x\x01/", {qname(DAV, "displayname"): "Ti\x0btel￾ ok\tja"}, [])
    out = xmlio.serialize(root)
    assert xmlio.parse(out) is not None
    assert b"Titel ok\tja" in out


# --- Termine (1.10) ----------------------------------------------------------------------------


def _entry(**overrides):
    from app.services.calendar_feed_service import EventEntry

    values = dict(
        uid="event-0192aaaa-bbbb-7ccc-8ddd-eeeeeeeeeeee@hocx", start=date(2026, 12, 5), end_inclusive=date(2026, 12, 5),
        summary="Chlausabend; mit, Sonderzeichen", updated_at=datetime(2026, 11, 1, 10, 0, tzinfo=UTC), location="Hütte",
    )
    values.update(overrides)
    return EventEntry(**values)


def test_render_event_is_stable_and_escaped():
    entry = _entry()
    body = ical.render_event(entry, url="https://app.example/events")
    assert body == ical.render_event(entry, url="https://app.example/events")
    assert body.startswith("BEGIN:VCALENDAR\r\n") and body.count("BEGIN:VEVENT") == 1
    assert r"SUMMARY:Chlausabend\; mit\, Sonderzeichen" in body and "DTSTART;VALUE=DATE:20261205" in body
    assert "DTEND;VALUE=DATE:20261206" in body and "URL;VALUE=URI:https://app.example/events" in body
    assert ical.event_resource_name(entry) == "event-0192aaaa-bbbb-7ccc-8ddd-eeeeeeeeeeee.ics"


def test_event_span_all_day_and_timed():
    from datetime import time

    start, end = ical.event_span(_entry())
    # Ganztägig in Schweizer Zeit (Winter: UTC+1)
    assert start == datetime(2026, 12, 4, 23, 0, tzinfo=UTC) and end == datetime(2026, 12, 5, 23, 0, tzinfo=UTC)
    start, end = ical.event_span(_entry(start_time=time(19, 30), end_time=None))
    assert start == datetime(2026, 12, 5, 18, 30, tzinfo=UTC) and end - start == timedelta(hours=1)
    assert ical.parse_utc("20261201T000000Z") == datetime(2026, 12, 1, tzinfo=UTC)
    assert ical.parse_utc("gestern") is None


def test_settings_need_at_least_one_collection():
    with pytest.raises(connections.CalDavError):
        connections.validate(connections.ConnectionSettings(name="iPhone", list_name="L", include_events=False, include_todos=False))
    both = connections.validate(connections.ConnectionSettings(name="iPhone", list_name="L", include_events=True, event_filter_tags=(" Lager ", "lager")))
    assert both.event_list_name == connections.DEFAULT_EVENT_LIST_NAME and both.event_filter_tags == ("Lager",)
    legacy = connections.validate(connections.ConnectionSettings(name="iPhone", list_name="L"))
    assert legacy.event_list_name is None and not legacy.include_events
    assert connections.account_name("  Turn  verein ") == "hocX (Turn verein)"


def test_sync_tokens_are_separate_per_collection():
    connection = SimpleNamespace(list_name="Liste", event_list_name="Termine", sync_snapshot=None, event_sync_snapshot=None)
    items = [_member("a.ics", "1" * 32)]
    todo_token = connections.sync_token(items, connection)
    event_token = connections.sync_token(items, connection, connections.COLLECTION_EVENTS)
    assert todo_token != event_token
    connections.remember(_Db(), connection, event_token, items, connections.COLLECTION_EVENTS)
    assert connection.sync_snapshot is None and connection.event_sync_snapshot["history"][0]["token"] == event_token
    assert connections.changes_since(connection, event_token, items) is None
    assert connections.changes_since(connection, event_token, items, connections.COLLECTION_EVENTS) == ([], [])


def test_too_many_events_keep_upcoming_first(monkeypatch):
    from app.services import calendar_feed_service

    today = date(2026, 11, 30)
    entries = [_entry(uid=f"event-{i}@hocx", start=today + timedelta(days=i - 5), end_inclusive=today + timedelta(days=i - 5)) for i in range(12)]
    monkeypatch.setattr(calendar_feed_service, "event_entries", lambda *args, **kwargs: entries)
    monkeypatch.setattr(calendar_feed_service, "local_today", lambda now=None: today)
    monkeypatch.setattr(connections, "MAX_ITEMS", 8)
    kept = connections.visible_events(None, None, filter_tags=(), include_holidays=False)
    starts = [entry.start for entry in kept]
    assert len(kept) == 8 and starts == sorted(starts)
    # alle 7 kommenden (heute bis +6) und der jüngste vergangene Tag
    assert min(starts) == today - timedelta(days=1) and max(starts) == today + timedelta(days=6)
