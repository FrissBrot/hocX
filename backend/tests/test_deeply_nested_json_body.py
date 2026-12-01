"""Tief verschachteltes JSON im Request-Body (Bug-Bounty 2026-12-01, pendenzen-bussen/eingaben).

FastAPIs 422-Antwort enthält die fehlerhafte Eingabe (``input``). Bei rund 1000 Ebenen
(``{"email": [[[…]]]}``, ein Body von 2 KB) lief ``jsonable_encoder`` beim Aufbereiten in einen
RecursionError: 500 plus Eintrag im Fehlerprotokoll - auf jeder JSON-Route, auch ohne Anmeldung
(Login) und vor dem Rate-Limit der Route."""
from __future__ import annotations

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import func, select

from app.core.db import get_db
from app.main import app
from app.models import SystemErrorLog


@pytest.fixture
def client(db):
    app.dependency_overrides[get_db] = lambda: db
    try:
        yield TestClient(app, base_url="https://testserver", raise_server_exceptions=False)
    finally:
        app.dependency_overrides.pop(get_db, None)


def _nested(depth: int) -> bytes:
    return b'{"email":' + b"[" * depth + b"]" * depth + b', "password": "x"}'


def _post(client, body: bytes):
    return client.post("/api/auth/login", content=body, headers={"Content-Type": "application/json", "Origin": "https://testserver"})


def _login_errors(db) -> int:
    return db.scalar(select(func.count()).select_from(SystemErrorLog).where(SystemErrorLog.request_path == "/api/auth/login"))


@pytest.mark.parametrize("depth", [1100, 2000])
def test_deeply_nested_body_is_a_validation_error_not_a_server_error(client, db, depth):
    before = _login_errors(db)

    response = _post(client, _nested(depth))

    assert response.status_code == 422
    # Seit 1.9.1 ohne Eingabe in der Antwort: der Wert wird gar nicht mehr aufbereitet
    assert response.json()["detail"][0]["type"] in ("json_too_deep", "string_type")
    assert "input" not in response.json()["detail"][0]
    assert _login_errors(db) == before


def test_normal_validation_errors_keep_their_shape(client):
    response = _post(client, _nested(3))

    assert response.status_code == 422
    detail = response.json()["detail"]
    assert detail[0]["loc"] == ["body", "email"] and detail[0]["type"] == "string_type"


def test_validation_errors_never_echo_the_input(client):
    # 1.9.1 (Entscheid): 422 gibt weder «input» noch «ctx» zurück - ein Passwort mit falschem Typ
    # stand sonst im Klartext in der Antwort.
    secret = "geheim-" + "x" * 12
    body = ('{"email": "a@example.com", "password": ["' + secret + '"]}').encode()
    response = _post(client, body)

    assert response.status_code == 422
    assert secret not in response.text
    for error in response.json()["detail"]:
        assert set(error) == {"type", "loc", "msg"}
    assert any(error["loc"] == ["body", "password"] for error in response.json()["detail"])

