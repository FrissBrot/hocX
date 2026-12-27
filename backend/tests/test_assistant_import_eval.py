"""Eval der Import-Stufe I offline (hocX 1.19 I5): Fälle ``tests/assistant_eval/import_cases.yaml`` durch den echten
Weg (Route → lokale Deutung → Profil/Text mit ANON → Modell nachgebaut → Schema, Belegpflicht → lokale Deutung). Die CI
fährt die Fälle mit ``ci: true``; ein Lauf mit dem echten Anbieter ist nicht Teil der Tests."""
from __future__ import annotations

import json
from datetime import date
from pathlib import Path

import pytest
import yaml
from sqlalchemy import func, select

from app.assistant import import_ai, provider
from app.assistant.provider import FakeProvider
from app.core.config import settings
from app.models import Event
from tests.test_assistant_import_ai import _file, _ready, _text

CASES = yaml.safe_load((Path(__file__).parent / "assistant_eval" / "import_cases.yaml").read_text(encoding="utf-8"))["cases"]


@pytest.fixture
def fake(monkeypatch):
    fake = FakeProvider()
    provider.set_provider_override(fake)
    monkeypatch.setattr(settings, "assistant_global_requests_per_minute", 100_000)
    monkeypatch.setattr("app.services.event_service.swiss_today", lambda: date(2026, 12, 24))
    monkeypatch.setattr(import_ai, "within_limit", lambda *args, **kwargs: True)
    yield fake
    provider.set_provider_override(None)


@pytest.mark.parametrize("case", [case for case in CASES if case.get("ci")], ids=lambda case: case["id"])
def test_import_case(db, fake, case):
    tenant, user = _ready(db)
    schema = "import_columns" if case["form"] == "table" else "import_rows"
    fake.replies[schema] = [json.dumps(case["reply"])]
    if case["form"] == "table":
        analysis = _file(db, user, case["input"].encode(), "liste.csv", ai=True, ai_ack=True)
    else:
        analysis = _text(db, user, case["input"], ai=True, ai_ack=True)
    assert analysis["ai"]["used"] is True, analysis["ai"]
    [request] = fake.requests
    assert fake.tool_requests == [] and request.schema_name == schema
    for secret in case.get("not_sent", []):
        assert secret not in request.user, secret
    for shown in case.get("sent", []):
        assert shown in request.user, shown
    rows = sorted((row["event_date"], row["title"], row["location"]) for row in analysis["preview"]["rows"])
    assert rows == sorted(tuple(row) for row in case["expect"])
    assert analysis["ai"]["dropped"] >= case.get("dropped_min", 0)
    assert db.scalar(select(func.count(Event.id)).where(Event.tenant_id == tenant.id)) == 0
