"""CalDAV (Pendenzen in Kalender-Apps): kaputte Eingaben eines angemeldeten Geräts
(Bug-Bounty 2026-12-01, pendenzen-bussen/eingaben).

- PUT mit ``DUE:99991231T235959Z``: die Umrechnung in Schweizer Zeit liegt im Jahr 10000
  (OverflowError, kein ValueError) - 500 plus Eintrag im Fehlerprotokoll statt «Fälligkeit
  geändert» (403).
- calendar-multiget mit einer kaputten absoluten URL (``http://[``): ``urlsplit`` wirft
  ValueError - 500 plus Fehlerprotokoll statt 404 für diesen einen Eintrag.
"""
from __future__ import annotations

from datetime import date

import pytest

from app.api.routes.caldav import _normalize_href
from app.services.caldav import ical
from tests.factories import make_tenant
from tests.test_caldav import (  # noqa: F401 - client ist ein Fixture
    _connect,
    _dav,
    _hrefs_and_etags,
    _ics_for,
    _list_path,
    _multiget,
    _put,
    _responses,
    _status_id,
    _todo,
    _user,
    _xml,
    client,
)


@pytest.mark.parametrize("value", ["99991231T235959Z", "99991231T230000Z"])
def test_due_beyond_the_calendar_is_no_date(value):
    assert ical._parse_date(value) is None


def test_due_at_the_calendar_limits_still_parses():
    assert ical._parse_date("99991231") == date(9999, 12, 31)
    assert ical._parse_date("00010101T000000Z") == date(1, 1, 1)
    assert ical._parse_date("20261203T230000Z") == date(2026, 12, 4)


def test_put_with_due_beyond_the_calendar_is_refused_not_a_server_error(client, db):
    tenant = make_tenant(db)
    app_user, user = _user(db, tenant.id, role="reader")
    todo = _todo(db, tenant.id, "Abhaken!", assigned_user_id=app_user.id, due=date(2026, 12, 3))
    credentials = _connect(db, user, allow_complete=True)
    href = f"{_list_path(credentials)}{todo.public_id}.ics"
    etag = _hrefs_and_etags(client, db, credentials)[href]
    ics = _ics_for(client, db, credentials, href)
    assert "DUE;VALUE=DATE:20261203" in ics
    body = ics.replace("DUE;VALUE=DATE:20261203", "DUE:99991231T235959Z").replace("STATUS:NEEDS-ACTION", "STATUS:COMPLETED")

    response = _put(client, db, credentials, href, body, etag)

    # Wie jede andere geänderte Fälligkeit: abgelehnt, Pendenz unverändert
    assert response.status_code == 403
    db.refresh(todo)
    assert todo.todo_status_id == _status_id(db, "open") and todo.due_date == date(2026, 12, 3)


@pytest.mark.parametrize("raw", ["http://[", "https://[::1/x.ics", "http://[/api/caldav/x.ics"])
def test_broken_absolute_href_is_kept_as_is(raw):
    assert _normalize_href(raw) == raw


def test_normalize_href_still_maps_absolute_and_encoded_urls():
    assert _normalize_href("https://app.example/api/caldav/calendars/a%20b/todos/x.ics") == "/api/caldav/calendars/a b/todos/x.ics"
    assert _normalize_href("/api/caldav/x%2Eics") == "/api/caldav/x.ics"


def test_multiget_with_broken_url_answers_404_for_that_entry_only(client, db):
    tenant = make_tenant(db)
    app_user, user = _user(db, tenant.id, role="reader")
    todo = _todo(db, tenant.id, "Abhaken!", assigned_user_id=app_user.id)
    credentials = _connect(db, user)
    href = f"{_list_path(credentials)}{todo.public_id}.ics"

    response = _dav(client, db, "REPORT", _list_path(credentials), credentials, body=_multiget(["http://[/x.ics", href]), depth="1")

    assert response.status_code == 207
    responses = _responses(_xml(response))
    assert set(responses) == {"http://[/x.ics", href}
    assert "404" in responses["http://[/x.ics"].findtext("{DAV:}status")
    assert "BEGIN:VTODO" in response.text
