"""CalDAV-Anmeldung mit NUL-Zeichen (Bug-Bounty 2026-12-01, pendenzen-bussen/eingaben).

``Authorization: Basic`` wird Base64-dekodiert; U+0000 ist gültiges UTF-8 und kam bis zur Suche
nach dem Benutzernamen durch. PostgreSQL kann NUL nicht vergleichen (DataError): Antwort 500 und
ein Eintrag im Fehlerprotokoll - ohne Anmeldung, beliebig wiederholbar (NulGuard prüft nur
JSON-Bodys, nicht diesen Header)."""
from __future__ import annotations

import base64

import pytest

from app.services.caldav import connections
from tests.test_caldav import client  # noqa: F401 - Fixture


def _header(raw: bytes) -> str:
    return "Basic " + base64.b64encode(raw).decode()


@pytest.mark.parametrize("raw", [b"hocx-a\x00b:pw", b"\x00:pw", b"hocx-abc:p\x00w"])
def test_parse_basic_rejects_nul(raw):
    assert connections.parse_basic(_header(raw)) is None


def test_parse_basic_still_accepts_normal_credentials():
    assert connections.parse_basic(_header("HOCX-abc:p:w".encode())) == ("hocx-abc", "p:w")


@pytest.mark.parametrize("raw", [b"hocx-a\x00b:pw", b"\x00:pw"])
def test_nul_in_username_is_a_failed_login_not_a_server_error(client, db, raw):
    response = client.request("PROPFIND", "/api/caldav/", headers={"Authorization": _header(raw)})

    assert response.status_code == 401
    assert response.headers["www-authenticate"].lower().startswith("basic")
