"""NUL-Zeichen zentral abfangen (Nachtlauf 2026-11-20: Muster in ca. 20 Routen) und skip/offset
überall begrenzen.

Ohne NulGuardMiddleware lief ein NUL in Pfad, Query oder JSON-Body bis in PostgreSQL (DataError:
500 bzw. 400 plus Fehlerprotokoll). Jetzt 422 vor jeder Route; Dateien in Multipart bleiben
unberührt."""
from __future__ import annotations

import pytest
from fastapi import FastAPI, Request
from fastapi.routing import APIRoute
from fastapi.testclient import TestClient

from app.nul_guard import NulGuardMiddleware, contains_json_nul, contains_json_non_finite


def _client() -> TestClient:
    app = FastAPI()
    app.add_middleware(NulGuardMiddleware)

    @app.post("/api/echo")
    async def echo(request: Request):
        return {"body": (await request.body()).decode("utf-8", "replace")}

    @app.get("/api/search")
    def search(q: str = ""):
        return {"q": q}

    @app.get("/api/items/{slug}")
    def item(slug: str):
        return {"slug": slug}

    @app.post("/api/upload")
    async def upload(request: Request):
        return {"size": len(await request.body())}

    @app.post("/other/echo")
    async def other(request: Request):
        return {"size": len(await request.body())}

    return TestClient(app)


@pytest.mark.parametrize(("body", "expected"), [
    (b'{"title": "a\\u0000b"}', True),
    (b'{"title": "a\\\\\\u0000b"}', True),  # escapter Backslash, dann echtes NUL
    (b'{"title": "a\\\\u0000b"}', False),  # escapter Backslash, «u0000» ist Text
    (b'{"title": "a\\u0001b"}', False),
    (b'{"title": "a\x00b"}', True),
    (b'{"title": "ok"}', False),
])
def test_contains_json_nul(body, expected):
    assert contains_json_nul(body) is expected


def test_json_body_with_nul_is_rejected_before_the_route():
    client = _client()
    response = client.post("/api/echo", content=b'{"title": "a\\u0000b"}', headers={"Content-Type": "application/json"})
    assert response.status_code == 422
    assert response.json()["detail"][0]["type"] == "string_nul"


def test_clean_json_body_reaches_the_route_unchanged():
    client = _client()
    body = '{"title": "a\\\\u0000b", "x": "ä"}'
    response = client.post("/api/echo", content=body.encode(), headers={"Content-Type": "application/json; charset=utf-8"})
    assert response.status_code == 200
    assert response.json()["body"] == body


def test_query_and_path_with_nul_are_rejected():
    client = _client()
    assert client.get("/api/search?q=a%00b").status_code == 422
    assert client.get("/api/items/a%00b").status_code == 422
    assert client.get("/api/search?q=ab").json() == {"q": "ab"}


def test_binary_uploads_and_other_paths_are_untouched():
    client = _client()
    assert client.post("/api/upload", content=b"\x00\x01\x00", headers={"Content-Type": "application/octet-stream"}).json() == {"size": 3}
    assert client.post("/other/echo", content=b'{"a": "\\u0000"}', headers={"Content-Type": "application/json"}).json() == {"size": 15}


@pytest.mark.parametrize(("body", "expected"), [
    (b'{"limit": Infinity}', True),
    (b'{"limit": -Infinity}', True),
    (b'{"limit": NaN}', True),
    (b'{"limit": 1e999}', True),
    (b'{"limit": -1E+400}', True),
    (b'{"limit": 2e308}', True),
    (b'[1, 2, {"a": [NaN]}]', True),
    (b'{"limit": ' + b"9" * 400 + b'.5}', True),
    # Gültiges JSON bleibt unberührt, auch wenn die Muster in Texten oder Schlüsseln stehen
    (b'{"limit": 1e308}', False),
    (b'{"limit": 1.5e-999}', False),
    (b'{"limit": ' + b"9" * 400 + b'}', False),
    (b'{"title": "Infinity War", "NaN": "1e999", "note": "a \\"NaN\\" b"}', False),
    (b'{"title": "x\\\\", "limit": Infinity}', True),
    (b'{"amount": 12.5, "count": 3, "id": "0195e999-1e30-7abc-8def-001122334455"}', False),
    # Kaputtes JSON (offene Zeichenkette): Sache der Route, hier kein Urteil
    (b'{"title": "offen, Infinity', False),
])
def test_contains_json_non_finite(body, expected):
    assert contains_json_non_finite(body) is expected


def test_json_body_with_non_finite_number_is_rejected_before_the_route():
    """Nachtlauf 2026-12-01: Pythons JSON-Parser nimmt NaN/Infinity/1e999 an. In frei geformten
    Feldern scheiterte das erst in jsonb (DataError, 500) oder in int() (OverflowError)."""
    client = _client()
    for raw in (b'{"draft": {"x": Infinity}}', b'{"params": {"limit": 1e999}}', b'{"size": NaN}'):
        response = client.post("/api/echo", content=raw, headers={"Content-Type": "application/json"})
        assert response.status_code == 422, raw
        assert response.json()["detail"][0]["type"] == "finite_number"
    allowed = client.post("/api/echo", content=b'{"title": "NaN und Infinity", "size": 1.5e10}', headers={"Content-Type": "application/json"})
    assert allowed.status_code == 200
    assert client.post("/api/upload", content=b"NaN Infinity 1e999", headers={"Content-Type": "application/octet-stream"}).json() == {"size": 18}


def test_non_finite_scan_stays_linear_on_broken_json():
    """Viele escapte Anführungszeichen ohne Ende: kein Backtracking, die Prüfung endet sofort."""
    import time

    escaped_quotes = b'{"b": "' + b'\\"' * 2_000_000 + b" NaN"
    lone_backslashes = b'"' + b"\\" * 2_000_001 + b" Infinity"
    started = time.perf_counter()
    assert contains_json_non_finite(escaped_quotes) is False
    assert contains_json_non_finite(lone_backslashes) is False
    assert time.perf_counter() - started < 2


def test_main_app_has_the_guard():
    from app.main import app

    assert any(middleware.cls is NulGuardMiddleware for middleware in app.user_middleware)


def test_main_app_rejects_non_finite_json_before_the_route():
    """Der Word-Import-Entwurf (frei geformtes Objekt, landet in jsonb) als Beispiel: die Prüfung
    greift vor der Route, also auch vor der Anmeldung."""
    from app.main import app

    response = TestClient(app).put(
        "/api/tools/word-import/documents/0195e999-1e30-7abc-8def-001122334455/draft",
        content=b'{"draft": {"note": Infinity}}',
        headers={"Content-Type": "application/json", "Origin": "http://testserver"},
    )

    assert response.status_code == 422
    assert response.json()["detail"][0]["type"] == "finite_number"


def test_every_skip_and_offset_query_has_an_upper_bound():
    """skip/offset gehen als OFFSET an PostgreSQL: ohne Obergrenze «bigint out of range» (500)."""
    from app.main import app

    missing = []
    for route in app.routes:
        if not isinstance(route, APIRoute):
            continue
        for param in route.dependant.query_params:
            if param.name not in {"skip", "offset"}:
                continue
            bounded = any(getattr(item, "le", None) is not None or getattr(item, "lt", None) is not None for item in param.field_info.metadata)
            if not bounded:
                missing.append(f"{','.join(route.methods)} {route.path} ({param.name})")
    assert missing == []


def test_non_finite_hint_stays_linear_on_long_digit_runs():
    """Security-Review P1: viele Ziffernläufe knapp unter 300 Stellen (gültiges JSON-Array) - die
    Vorprüfung setzt nur am Anfang eines Laufs an, nicht an jeder Ziffer (sonst quadratisch)."""
    import time

    body = b"[" + (b"1" * 299 + b",") * 30_000 + b"1]"
    started = time.perf_counter()
    assert contains_json_non_finite(body) is False
    assert time.perf_counter() - started < 1.5
