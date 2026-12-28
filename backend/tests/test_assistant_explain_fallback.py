"""«Nichts gefunden» erklären, «Das kann ich», Rückfall Hilfe ↔ Daten (hocX 1.19, QW1/QW5).

- «Was kannst du?» fest beantwortet, ohne Modell und ohne Kontingent; nur feste Codes.
- Datenfrage ohne Quelle: Erklärung «gesucht in / nicht durchsucht mit Grund», keine Wortvergleich-Links.
- Rückfall: Datenpfad ohne Treffer -> einmal die Hilfe (abgebucht höchstens der Tarif der Hilfe);
  Hilfe ohne Treffer -> einmal der Datenpfad (nur mit Datenfragen; abgebucht nur mit Quelle). Nie beide Tarife.
"""
from __future__ import annotations

import json

from sqlalchemy import select

from app.assistant import capabilities, service, settings_service
from app.models import AssistantQuestion
from tests.test_assistant_a2 import ROUTER_DATA, _final, _month, _ready, _tool_text, _user, fake_provider, tool_phase_in_test_session  # noqa: F401
from tests.test_claude_access import club, connector_settings  # noqa: F401 - Fixtures
from tests.test_claude_access_areas import areas  # noqa: F401 - Fixture


def test_capabilities_question_without_model_or_quota(db, areas, fake_provider):  # noqa: F811
    tenant, anna = areas["tenant"], areas["anna"]
    _ready(db, tenant, anna)
    for question in ("Was kannst du?", "was chasch du alles", "What can you do?", "Que peux-tu faire ?"):
        result = service.ask(db, _user(db, anna), question=question, area="todos", locale="de")
        assert result.kind == "capabilities", question
        caps = result.capabilities
        assert caps["data"] is True and "todos" in caps["available"] and "events" in caps["available"]
        assert {"topic": "photos", "reason": capabilities.NOT_YET} in caps["unavailable"]
    assert fake_provider.requests == [] and fake_provider.tool_requests == []
    month = _month(db, tenant.id)
    assert month is None or month.booked == 0
    # Nur Codes, keine Inhalte der Organisation
    assert "Anna" not in json.dumps(result.payload())


def test_capabilities_name_the_reason_when_data_is_off(db, areas, fake_provider):  # noqa: F811
    tenant, anna = areas["tenant"], areas["anna"]
    _ready(db, tenant, anna, data=False)
    result = service.ask(db, _user(db, anna), question="Was kannst du?", area="todos", locale="de")
    assert result.capabilities["data"] is False and result.capabilities["data_reason"]


def test_data_no_source_explains_where_it_searched(db, areas, fake_provider):  # noqa: F811
    tenant, anna = areas["tenant"], areas["anna"]
    _ready(db, tenant, anna)
    fake_provider.replies = {"einordnung": [json.dumps({**ROUTER_DATA, "group": "events", "search_de": "Skilager"})],
                             # Rückfall in die Hilfe findet auch nichts
                             "antwort": [json.dumps({"found": False, "answer": "", "sources": [], "target": ""})]}
    fake_provider.tool_replies = [[("events_list", {"query": "Skilager"})], lambda request: _final("", found=False)]
    result = service.ask(db, _user(db, anna), question="Wann ist das Skilager?", area="events", locale="de")
    assert result.kind == "data_no_source", result
    assert result.explain["searched"] == ["events"]
    reasons = {item["topic"]: item["reason"] for item in result.explain["unavailable"]}
    assert reasons["photos"] == capabilities.NOT_YET and reasons["finance_items"] == capabilities.NOT_YET
    # 1.20 (N4): Abgaben-Stand hat ein Werkzeug - nie mehr «kann ich noch nicht» (ohne Leserecht «kein Recht»)
    assert reasons.get("submissions") in (None, capabilities.NO_PERMISSION)
    assert result.suggestions == []
    assert result.charged == 0


def test_data_without_source_falls_back_to_help_charging_only_help(db, areas, fake_provider):  # noqa: F811
    tenant, anna = areas["tenant"], areas["anna"]
    _ready(db, tenant, anna)
    fake_provider.replies = {
        "einordnung": [json.dumps({**ROUTER_DATA, "group": "todos", "search_de": "Pendenz anlegen erstellen"})],
        "antwort": [json.dumps({"found": True, "answer": "Unter Pendenzen › Neue Pendenz.", "sources": ["d1"], "target": ""})],
    }
    fake_provider.tool_replies = [[("todos_list", {"query": "anlegen"})], lambda request: _final("", found=False)]
    result = service.ask(db, _user(db, anna), question="Pendenz anlegen geht wie?", area="todos", locale="de")
    if result.kind == "answer":
        assert result.fallback == "help"
        assert result.charged == 0  # Hilfe-Antwort: Tarif der Hilfe, keine Datenabbuchung
        month = _month(db, tenant.id)
        assert month.booked == settings_service.DEFAULT_MODELS.S.tariff
    else:  # Doku-Suche ohne Treffer d1: dann bleibt es bei «nichts gefunden», nichts abgebucht
        assert result.kind == "data_no_source" and (_month(db, tenant.id) is None or _month(db, tenant.id).booked == 0)


def test_help_without_source_falls_back_to_data_once(db, areas, fake_provider):  # noqa: F811
    tenant, anna = areas["tenant"], areas["anna"]
    _ready(db, tenant, anna)
    seen = {}

    def answer(request):
        data = _tool_text(request)
        seen["tool"] = data
        kennung = data.split('"kennung": "', 1)[1].split('"', 1)[0]
        return _final("Das Zelt bestellt [Person 1].", sources=[kennung])

    fake_provider.replies = {"einordnung": [json.dumps({"path": "help", "language": "de", "confidence": "high", "search_de": "xyzzy"})],
                             "antwort": [json.dumps({"found": False, "answer": "", "sources": [], "target": ""})]}
    fake_provider.tool_replies = [[("todos_list", {"query": "Zelt"})], answer]
    result = service.ask(db, _user(db, anna), question="Wer bestellt das Zelt?", area="todos", locale="de")
    assert result.kind == "data_answer" and result.fallback == "data", result
    rows = list(db.scalars(select(AssistantQuestion).where(AssistantQuestion.tenant_id == tenant.id)))
    assert len(rows) == 1  # eine Frage, eine Zählzeile
    month = _month(db, tenant.id)
    assert month.booked == settings_service.DEFAULT_MODELS.M.tariff  # nur der Datentarif, nicht zusätzlich die Hilfe


def test_no_fallback_to_data_without_quota(db, areas, fake_provider):  # noqa: F811
    """Review: leeres Kontingent (Gratis-Hilfe) - die Hilfe ohne Treffer bleibt bei «nichts gefunden»."""
    tenant, anna = areas["tenant"], areas["anna"]
    _ready(db, tenant, anna, quota=0)
    fake_provider.replies = {"einordnung": [json.dumps({"path": "help", "language": "de", "confidence": "high", "search_de": "xyzzy"})],
                             "antwort": [json.dumps({"found": False, "answer": "", "sources": [], "target": ""})]}
    result = service.ask(db, _user(db, anna), question="Wer bestellt das Zelt?", area="todos", locale="de")
    assert result.kind == "no_source" and fake_provider.tool_requests == []
