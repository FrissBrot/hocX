"""Nachgebaute OpenHolidays API für Tests und den E2E-Stack (CONNECTIONS_FAKE_PROVIDERS, nur Test-Stacks).

Antwortet mit **aufgezeichneten echten Antworten** (``fixtures/``, abgerufen am 2026-11-29, gekürzt
auf landesweite Einträge und die Kantone ZH, BE, LU, SO; Regionen-Baum nur für ZH und BE mit
Bezirken/Gemeinden). Bildet nach: Pflichtparameter, Zeitraumgrenze 1095 Tage (400), unbekanntes
Land = leere Liste, JSON-Arrays.

Tests können Daten ersetzen (``FakeOpenHolidays(public={2026: [...]})``) oder Fehler auslösen
(``fail_status=503``).
"""

from __future__ import annotations

import json
from dataclasses import dataclass, field
from datetime import date
from functools import lru_cache
from pathlib import Path

from app.services.cloud_import.fake_http import FakeRequest, FakeResponse, FakeTransport

FIXTURES = Path(__file__).resolve().parent / "fixtures"
MAX_RANGE_DAYS = 1095


@lru_cache(maxsize=None)
def fixture(name: str) -> list[dict]:
    path = FIXTURES / name
    if not path.exists():
        return []
    return json.loads(path.read_text(encoding="utf-8"))


def _json(data, status: int = 200) -> FakeResponse:
    return FakeResponse(status=status, headers={"Content-Type": "application/json; charset=utf-8"}, body=json.dumps(data).encode("utf-8"))


def _problem(detail: str) -> FakeResponse:
    return FakeResponse(
        status=400, headers={"Content-Type": "application/problem+json"},
        body=json.dumps({"title": "Bad Request", "status": 400, "detail": detail}).encode("utf-8"),
    )


@dataclass
class FakeOpenHolidays:
    # Ersatzdaten je Jahr (None = aufgezeichnete Antworten)
    public: dict[int, list[dict]] | None = None
    school: dict[int, list[dict]] | None = None
    fail_status: int | None = None
    requests: list[str] = field(default_factory=list)

    def _holidays(self, kind: str, query: dict[str, str]) -> FakeResponse:
        country = query.get("countryIsoCode", "")
        try:
            start, end = date.fromisoformat(query["validFrom"]), date.fromisoformat(query["validTo"])
        except (KeyError, ValueError):
            return _problem("validFrom and validTo are required")
        if (end - start).days > MAX_RANGE_DAYS:
            return _problem(f"The maximum date range is {MAX_RANGE_DAYS} days.")
        if country != "CH":
            return _json([])
        override = self.public if kind == "public" else self.school
        items: list[dict] = []
        for year in range(start.year, end.year + 1):
            if override is not None:
                items.extend(override.get(year, []))
            else:
                items.extend(fixture(f"{kind}_CH_{year}.json"))
        # wie die echte API: alles, was den Zeitraum überschneidet (Duplikate über Jahre möglich)
        return _json([
            item for item in items
            if str(item.get("endDate", "")) >= start.isoformat() and str(item.get("startDate", "")) <= end.isoformat()
        ])

    def handle(self, request: FakeRequest) -> FakeResponse:
        self.requests.append(request.path)
        if self.fail_status is not None:
            return FakeResponse(status=self.fail_status, headers={"Retry-After": "60"}, body=b"{}")
        if request.method != "GET":
            return FakeResponse(status=405, body=b"")
        query = request.query
        path = request.path
        if path == "/Countries":
            return _json(fixture("countries.json"))
        if path == "/Subdivisions":
            return _json(fixture("subdivisions_CH.json") if query.get("countryIsoCode") == "CH" else [])
        if path == "/Groups":
            return _json(fixture("groups_CH.json") if query.get("countryIsoCode") == "CH" else [])
        if path == "/PublicHolidays":
            return self._holidays("public", query)
        if path == "/SchoolHolidays":
            return self._holidays("school", query)
        return FakeResponse(status=404, body=b"")


_shared = FakeOpenHolidays()


def transport() -> FakeTransport:
    """Transport für den E2E-Stack (``providers.client_for`` im Fake-Modus)."""
    return FakeTransport(_shared.handle)
