"""Nachgebaute eCamp3-API für Tests und den E2E-Stack (CONNECTIONS_FAKE_PROVIDERS, nur Test-Stacks).

Bildet die belegten Eigenschaften der echten API nach (siehe providers/ecamp3.py): Anmeldung nur
über Cookies (geteiltes JWT ``…jwt_hp``/``…jwt_s`` + Einmal-Refresh-Token), HAL-Antworten mit
``_embedded``/``_links``, Zeiten als ``+00:00`` mit gemeinter Wanduhrzeit, 401 ohne gültige Sitzung.

Konten (keine echten Zugangsdaten; jedes nicht leere Passwort gilt, ausser bei den Fehlerkonten):

- ``leitung@ecamp.test``: Mitwirkende im Lager ``a1b2c3d4e5f6`` («SoLa 2026 Test»).
- ``falsch@ecamp.test``: Anmeldung schlägt immer fehl (geändertes Passwort).
- ``midata@ecamp.test``: Konto ohne Passwort (Anmeldung über MiData) - schlägt ebenfalls fehl.

Tests können eine eigene Instanz mit anderen Daten bauen (``FakeECamp(camps=…)``).
"""

from __future__ import annotations

import base64
import hashlib
import hmac
import json
import secrets
import threading
import time
from dataclasses import dataclass, field
from http.cookies import SimpleCookie

from app.services.cloud_import.fake_http import FakeRequest, FakeResponse, FakeTransport

PREFIX = "app_ecamp3_ch_"
FAKE_CAMP_ID = "a1b2c3d4e5f6"
FAILING_IDENTIFIERS = frozenset({"falsch@ecamp.test", "midata@ecamp.test"})
_SIGNING_KEY = b"hocx-fake-ecamp3-not-a-secret"


def _b64(data: bytes) -> str:
    return base64.urlsafe_b64encode(data).rstrip(b"=").decode("ascii")


@dataclass
class FakeCamp:
    id: str
    title: str
    short_title: str
    periods: list[dict]  # {id, description, start, end}
    categories: list[dict]  # {id, short, name}
    activities: list[dict]  # {id, title, location, category, entries: [{id, start, end, number, period}]}


def default_camps() -> list[FakeCamp]:
    period = "b1b2b3b4b5b6"
    return [
        FakeCamp(
            id=FAKE_CAMP_ID, title="SoLa 2026 Test", short_title="SoLa26",
            periods=[{"id": period, "description": "Hauptlager", "start": "2026-07-11", "end": "2026-07-18"}],
            categories=[{"id": "c1c2c3c4c5c6", "short": "LS", "name": "Lagersport"}, {"id": "c0c0c0c0c0c0", "short": "LA", "name": "Lageraktivität"}],
            activities=[
                {"id": "a00000000001", "title": "Geländespiel", "location": "Waldlichtung", "category": "c1c2c3c4c5c6",
                 "entries": [{"id": "e00000000001", "start": "2026-07-12T14:00:00+00:00", "end": "2026-07-12T16:30:00+00:00", "number": "2.a", "period": period}]},
                {"id": "a00000000002", "title": "Workshop Seiltechnik", "location": "Lagerplatz", "category": "c0c0c0c0c0c0",
                 "entries": [{"id": "e00000000002", "start": "2026-07-12T15:00:00+00:00", "end": "2026-07-12T17:00:00+00:00", "number": "2.b", "period": period}]},
                {"id": "a00000000003", "title": "Nachtwache", "location": "", "category": "c0c0c0c0c0c0",
                 "entries": [{"id": "e00000000003", "start": "2026-07-13T22:00:00+00:00", "end": "2026-07-14T02:00:00+00:00", "number": "3.c", "period": period}]},
                {"id": "a00000000004", "title": "Lagerfeuer", "location": "Feuerstelle", "category": "c0c0c0c0c0c0",
                 "entries": [
                     {"id": "e00000000004", "start": "2026-07-14T20:00:00+00:00", "end": "2026-07-14T21:30:00+00:00", "number": "4.d", "period": period},
                     {"id": "e00000000005", "start": "2026-07-16T20:00:00+00:00", "end": "2026-07-16T21:30:00+00:00", "number": "6.d", "period": period},
                 ]},
            ],
        )
    ]


@dataclass
class FakeECamp:
    camps: list[FakeCamp] = field(default_factory=default_camps)
    token_ttl: int = 43200
    failing: frozenset[str] = FAILING_IDENTIFIERS
    # Zähler für Tests
    logins: int = 0
    refreshes: int = 0
    used_refresh: set[str] = field(default_factory=set)
    _lock: threading.Lock = field(default_factory=threading.Lock)

    # --- Token -------------------------------------------------------------------------------

    def _issue(self, identifier: str) -> list[str]:
        header = _b64(json.dumps({"alg": "HS256", "typ": "JWT"}).encode())
        payload = _b64(json.dumps({"username": identifier, "exp": int(time.time()) + self.token_ttl}).encode())
        signature = _b64(hmac.new(_SIGNING_KEY, f"{header}.{payload}".encode(), hashlib.sha256).digest())
        refresh_body = _b64(json.dumps({"u": identifier, "n": secrets.token_hex(8)}).encode())
        refresh = f"{refresh_body}.{_b64(hmac.new(_SIGNING_KEY, refresh_body.encode(), hashlib.sha256).digest())}"
        return [
            f"{PREFIX}jwt_hp={header}.{payload}; path=/; samesite=strict; secure",
            f"{PREFIX}jwt_s={signature}; path=/; samesite=strict; secure; httponly",
            f"{PREFIX}refresh_token={refresh}; path=/; samesite=strict; secure; httponly",
        ]

    @staticmethod
    def _cookies(request: FakeRequest) -> dict[str, str]:
        jar = SimpleCookie()
        jar.load(request.headers.get("Cookie", ""))
        return {name: morsel.value for name, morsel in jar.items()}

    def _authenticated(self, request: FakeRequest) -> str | None:
        cookies = self._cookies(request)
        header_payload, signature = cookies.get(f"{PREFIX}jwt_hp"), cookies.get(f"{PREFIX}jwt_s")
        if not header_payload or not signature:
            return None
        expected = _b64(hmac.new(_SIGNING_KEY, header_payload.encode(), hashlib.sha256).digest())
        if not hmac.compare_digest(expected, signature):
            return None
        payload = header_payload.split(".", 1)[1]
        data = json.loads(base64.urlsafe_b64decode(payload + "=" * (-len(payload) % 4)))
        return data["username"] if data["exp"] > time.time() else None

    # --- HAL ---------------------------------------------------------------------------------

    @staticmethod
    def _json(data: dict, status: int = 200) -> FakeResponse:
        return FakeResponse(status, {"Content-Type": "application/hal+json"}, json.dumps(data).encode())

    def _camp(self, camp_id: str) -> FakeCamp | None:
        return next((camp for camp in self.camps if camp.id == camp_id), None)

    @staticmethod
    def camp_hal(camp: FakeCamp) -> dict:
        return {
            "id": camp.id, "title": camp.title, "shortTitle": camp.short_title, "isPrototype": False,
            "_embedded": {
                "periods": [
                    {"id": p["id"], "description": p["description"], "start": p["start"], "end": p["end"],
                     "_links": {"self": {"href": f"/api/periods/{p['id']}"}, "camp": {"href": f"/api/camps/{camp.id}"}}}
                    for p in camp.periods
                ],
            },
            "_links": {
                "self": {"href": f"/api/camps/{camp.id}"},
                "activities": {"href": f"/api/camps/{camp.id}/activities"},
                "categories": {"href": f"/api/camps/{camp.id}/categories"},
            },
        }

    @staticmethod
    def activities_hal(camp: FakeCamp) -> dict:
        items = []
        for activity in camp.activities:
            items.append({
                "id": activity["id"], "title": activity["title"], "location": activity["location"],
                "_embedded": {"scheduleEntries": [
                    {"id": e["id"], "start": e["start"], "end": e["end"], "number": e["number"], "dayNumber": 1,
                     "_links": {"self": {"href": f"/api/schedule_entries/{e['id']}"}, "period": {"href": f"/api/periods/{e['period']}"},
                                "activity": {"href": f"/api/activities/{activity['id']}"}}}
                    for e in activity["entries"]
                ]},
                "_links": {"self": {"href": f"/api/activities/{activity['id']}"}, "camp": {"href": f"/api/camps/{camp.id}"},
                           "category": {"href": f"/api/categories/{activity['category']}"},
                           # Personendaten gibt es in der echten API; hocX liest sie nie
                           "activityResponsibles": {"href": f"/api/activity_responsibles?activity=/api/activities/{activity['id']}"}},
            })
        return {"_embedded": {"items": items}, "totalItems": len(items), "_links": {"self": {"href": f"/api/camps/{camp.id}/activities"}}}

    @staticmethod
    def categories_hal(camp: FakeCamp) -> dict:
        return {"_embedded": {"items": [
            {"id": c["id"], "short": c["short"], "name": c["name"], "_links": {"self": {"href": f"/api/categories/{c['id']}"}}}
            for c in camp.categories
        ]}, "_links": {"self": {"href": f"/api/camps/{camp.id}/categories"}}}

    # --- Handler -----------------------------------------------------------------------------

    def handle(self, request: FakeRequest) -> FakeResponse:
        path = request.path
        if request.method == "POST" and path == "/api/authentication_token":
            try:
                body = json.loads((request.body or b"{}").decode())
            except ValueError:
                return self._json({"code": 400, "message": "Bad Request"}, 400)
            identifier, password = str(body.get("identifier") or ""), str(body.get("password") or "")
            with self._lock:
                self.logins += 1
            if not identifier or not password or identifier in self.failing:
                return self._json({"code": 401, "message": "Invalid credentials."}, 401)
            return FakeResponse(204, {}, b"", self._issue(identifier))
        if request.method == "POST" and path == "/api/token/refresh":
            token = self._cookies(request).get(f"{PREFIX}refresh_token") or ""
            body, _, signature = token.partition(".")
            expected = _b64(hmac.new(_SIGNING_KEY, body.encode(), hashlib.sha256).digest()) if body else ""
            with self._lock:
                if not body or not hmac.compare_digest(expected, signature) or token in self.used_refresh:
                    return self._json({"code": 401, "message": "Missing JWT Refresh Token"}, 401)
                self.used_refresh.add(token)
                self.refreshes += 1
            identifier = json.loads(base64.urlsafe_b64decode(body + "=" * (-len(body) % 4)))["u"]
            return FakeResponse(204, {}, b"", self._issue(identifier))
        if request.method != "GET":
            return self._json({"code": 405}, 405)
        user = self._authenticated(request)
        if user is None:
            return self._json({"code": 401, "message": "JWT Token not found"}, 401)
        if path == "/api/camps":
            return self._json({"_embedded": {"items": [self.camp_hal(camp) for camp in self.camps]}})
        parts = path.strip("/").split("/")
        if len(parts) >= 3 and parts[:2] == ["api", "camps"]:
            camp = self._camp(parts[2])
            if camp is None:
                return self._json({"code": 404, "message": "Not Found"}, 404)
            if len(parts) == 3:
                return self._json(self.camp_hal(camp))
            if parts[3:] == ["activities"]:
                return self._json(self.activities_hal(camp))
            if parts[3:] == ["categories"]:
                return self._json(self.categories_hal(camp))
        return self._json({"code": 404, "message": "Not Found"}, 404)


_SHARED = FakeECamp()


def transport(fake: FakeECamp | None = None) -> FakeTransport:
    return FakeTransport((fake or _SHARED).handle)
