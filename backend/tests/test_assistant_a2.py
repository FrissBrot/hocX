"""KI-Assistent A2 Kern (hocX 1.17): Datenfragen über Werkzeuge mit Testanbieter (keine echten Aufrufe).

- Freigabe-Kette: Plattform «Datenfragen» nur mit schriftlicher Bestätigung des Anbieters, zweites
  Opt-in der Organisation, Recht ``assistant.data``, Bereiche; ohne Freigabe fester Hinweis ohne Werkzeuge.
- Was hinausgeht: kein Klarname, keine E-Mail, kein Organisationsname in irgendeiner Anfrage an den
  Anbieter (Frage und Werkzeugergebnisse); Platzhalter kommen in der Antwort markiert zurück.
- Quellen-Chips nur aus gelieferten Kennungen, Zahlen nur aus Zähl-Werkzeugen (unbekannter Platzhalter
  verwirft den Satz), Links aus dem Modelltext entfernt.
- «Gründlicher» automatisch mit Tarif L, bei zu wenig Kontingent Hinweis statt Hochstufen; Abbruch ohne Abbuchung.
- Vertraulich: nur mit Opt-in und Stufe der Person, Angebot anonymisiert, Bestätigung signiert und an
  Person/Frage gebunden, Audit je Bestätigung.
Die Datenbank-Linie (Rolle ``hocx_assistant``) prüft ``test_assistant_tool_role.py``; hier läuft die
Werkzeug-Phase in der Test-Session (die Testdaten sind nicht festgeschrieben)."""
from __future__ import annotations

import importlib.util
import json
import re
import threading
import uuid
from contextlib import contextmanager
from datetime import UTC, date, datetime
from pathlib import Path

import pytest
from fastapi import HTTPException
from sqlalchemy import select, text

from app.api.routes import assistant as routes
from app.assistant import data_service, provider, service, settings_service
from app.assistant.provider import FakeProvider
from app.claude_access import executor
from app.core.config import settings
from app.core.features_generated import F
from app.core.permissions import SYSTEM_ROLE_PERMISSIONS
from app.core.security import build_current_user
from app.core.tenant_scope import bind_tenant_scope
from app.models import AssistantQuestion, AssistantUsageMonth, Plan
from tests.factories import grant_tenant_feature, make_app_user, make_event
from tests.test_claude_access import club, connector_settings  # noqa: F401 - Fixtures
from tests.test_claude_access_areas import areas  # noqa: F401 - Fixture

ROUTER_DATA = {"path": "data", "language": "de", "confidence": "high", "search_de": "Pendenzen offen"}
CONFIDENTIAL = 2


@pytest.fixture(autouse=True)
def fake_provider(monkeypatch):
    fake = FakeProvider()
    provider.set_provider_override(fake)
    monkeypatch.setattr(settings, "assistant_global_requests_per_minute", 100_000)
    yield fake
    provider.set_provider_override(None)


@pytest.fixture(autouse=True)
def tool_phase_in_test_session(db, monkeypatch):
    """Werkzeug-Phase in der Test-Session (die Rolle selbst: test_assistant_tool_role.py)."""
    levels: list[int] = []

    @contextmanager
    def fake_session(tenant_id: int, *, level: int = 1):
        levels.append(level)
        bind_tenant_scope(db, tenant_id)
        try:
            yield db
        finally:
            bind_tenant_scope(db, None)

    monkeypatch.setattr(data_service, "tool_session", fake_session)
    monkeypatch.setattr(executor, "_tool_role_bound", lambda session: True)
    return levels


# Geschäftspartner-Rechte kamen mit 1970_business_partner dazu (Vergleich in test_migration_1970_business_partner.py)
# Projekt-Rechte kamen mit 2000_project_core dazu (Vergleich in test_migration_2000_project_core.py)
# Zeit-Rechte kamen mit 2010_time_tracking dazu (Vergleich in test_time_tracking.py)
PARTNER_KEYS = {"partners.read", "partners.manage", "projects.read", "projects.manage", "time.track", "time.approve", "time.read_all", "time.manage"}
# Kassier/Leser: 2030_kassier_reader_rights (Vergleich in test_migration_2030_kassier_reader_rights.py)
LATER_2030 = {"kassier": {"participants.read", "participants.contact_details", "projects.read", "billing.manage"}, "reader": {"projects.read"},
              "president": {"billing.manage"}}  # 2030_kassier_reader_rights, 2390_project_billing (billing.manage)

# 3060_expense_claim (1.20 K13): Auslagen einreichen für alle Standardrollen, freigeben für die Kasse
for _role, _keys in {"president": {"expenses.submit"}, "writer": {"expenses.submit"}, "kassier": {"expenses.submit", "expenses.decide"},
                     "reader": {"expenses.submit"}}.items():
    LATER_2030[_role] = LATER_2030.get(_role, set()) | _keys


def _user(db, app_user, *, mfa: bool = False):
    user = build_current_user(db, app_user)
    user.auth_time = datetime.now(UTC)
    if mfa:
        user.mfa_verified = True
    return user


def _ready(db, tenant, person, *, quota: int = 100, data: bool = True, confidential: bool = False) -> None:
    code = f"a2_{uuid.uuid4().hex[:10]}"
    db.add(Plan(code=code, name=f"Plan {code}", included_assistant_credits=quota))
    db.flush()
    tenant.plan_code = code
    grant_tenant_feature(db, tenant.id, F.ASSISTANT.value)
    settings_service.update_platform(db, admin_id=None, availability="all", paused=False, user_per_minute=60, max_question_chars=2000,
                                     models=settings_service.DEFAULT_MODELS, data_availability="all" if data else "none",
                                     provider_confirmed_on=date(2026, 12, 1), provider_confirmed_ref="Test-Bestätigung")
    settings_service.set_tenant_enabled(db, tenant.id, True, actor_user_id=person.id)
    settings_service.set_tenant_data(db, tenant.id, enabled=data, areas=list(settings_service.DATA_AREAS), confidential=confidential,
                                     actor_user_id=person.id)
    db.flush()


def _final(answer: str, sources=(), card: str = "", found: bool = True) -> str:
    return json.dumps({"found": found, "answer": answer, "sources": list(sources), "number_card": card})


def _sent(fake: FakeProvider) -> str:
    parts = [f"{request.system} {request.user}" for request in fake.requests]
    for request in fake.tool_requests:
        parts += [json.dumps(message, ensure_ascii=False) for message in request.messages]
        parts.append(json.dumps(request.tools, ensure_ascii=False))
    return " ".join(parts)


def _tool_text(request, index: int = -1) -> str:
    return [message for message in request.messages if message["role"] == "tool"][index]["content"]


def _month(db, tenant_id) -> AssistantUsageMonth | None:
    db.expire_all()
    return db.scalar(select(AssistantUsageMonth).where(AssistantUsageMonth.tenant_id == tenant_id))


# ── Freigaben ─────────────────────────────────────────────────────────────────


def test_platform_data_needs_written_provider_confirmation(db):
    with pytest.raises(settings_service.ProviderConfirmationMissing):
        settings_service.update_platform(db, admin_id=None, availability="all", paused=False, user_per_minute=6, max_question_chars=2000,
                                         models=settings_service.DEFAULT_MODELS, data_availability="pilot",
                                         provider_confirmed_on=None, provider_confirmed_ref=None)
    # Auch die Datenbank hält die Regel (CHECK)
    with pytest.raises(Exception):
        nested = db.begin_nested()
        try:
            db.execute(text("UPDATE assistant_platform SET data_availability = 'all', provider_confirmed_on = NULL"))
            db.flush()
        finally:
            nested.rollback()


def test_data_off_without_opt_in_or_permission_uses_no_tools(db, areas, fake_provider):  # noqa: F811
    tenant, anna = areas["tenant"], areas["anna"]
    _ready(db, tenant, anna, data=False)
    fake_provider.replies = {"einordnung": [json.dumps(ROUTER_DATA)]}
    result = service.ask(db, _user(db, anna), question="Welche Pendenzen sind offen?", area="todos", locale="de")
    assert result.kind == "data_off" and result.data_reason == "platform_off"
    assert not fake_provider.tool_requests
    # Plattform an, Organisation aus
    settings_service.update_platform(db, admin_id=None, availability="all", paused=False, user_per_minute=60, max_question_chars=2000,
                                     models=settings_service.DEFAULT_MODELS, data_availability="all")
    settings_service.set_tenant_data(db, tenant.id, enabled=False, areas=[], confidential=False, actor_user_id=anna.id)
    fake_provider.replies = {"einordnung": [json.dumps(ROUTER_DATA)]}
    assert service.ask(db, _user(db, anna), question="Welche Pendenzen sind offen?", area="todos", locale="de").data_reason == "tenant_disabled"
    # Organisation an, Recht entzogen
    settings_service.set_tenant_data(db, tenant.id, enabled=True, areas=["todos"], confidential=False, actor_user_id=anna.id)
    user = _user(db, anna)
    user.permissions = frozenset(key for key in user.permissions if key != "assistant.data")
    fake_provider.replies = {"einordnung": [json.dumps(ROUTER_DATA)]}
    assert service.ask(db, user, question="Welche Pendenzen sind offen?", area="todos", locale="de").data_reason == "permission_missing"
    assert not fake_provider.tool_requests
    row = db.scalar(select(AssistantQuestion).where(AssistantQuestion.tenant_id == tenant.id).order_by(AssistantQuestion.id.desc()).limit(1))
    assert row.outcome == "data_off" and row.credits == 0


# ── Ablauf einer Datenfrage ──────────────────────────────────────────────────


def test_data_answer_pseudonymized_with_sources_and_number_card(db, areas, fake_provider):  # noqa: F811
    tenant, anna = areas["tenant"], areas["anna"]
    _ready(db, tenant, anna)
    seen: dict[str, str] = {}

    def answer(request):
        listed = _tool_text(request, 0)
        stats = _tool_text(request, 1)
        person = re.search(r"\[Person \d+\]", listed)
        source = re.search(r'"kennung": "(q\d+)"', listed)
        card = re.search(r'"zahlen": \{"kennung": "(z\d+)"', stats)
        assert person and source and card, (listed[:500], stats[:500])
        seen["person"] = person.group(0)
        return _final(f"{person.group(0)} bestellt das Zelt. Offen sind {{{card.group(1)}.offen}} Pendenzen. "
                      f"Siehe https://evil.example/x. Ausserdem {{{card.group(1)}.erfunden}} weitere.",
                      sources=[source.group(1), "q99"], card=card.group(1))

    fake_provider.replies = {"einordnung": [json.dumps({**ROUTER_DATA, "group": "todos"})]}
    fake_provider.tool_replies = [[("todos_list", {})], [("todo_stats", {})], answer]
    result = service.ask(db, _user(db, anna), question="Was muss Anna Muster vom Claudeverein erledigen?", area="todos", locale="de")
    assert result.kind == "data_answer", result
    sent = _sent(fake_provider)
    for secret in ("Anna Muster", "Muster", "Claudeverein", "anna-claude@example.com"):
        assert secret not in sent, secret
    # 1.18: alle Werkzeuge der erlaubten Bereiche, die der Gruppe aus R zuerst; Beschreibung für den Assistenten
    offered = [tool["function"]["name"] for tool in fake_provider.tool_requests[0].tools]
    assert offered[:2] == ["todos_list", "todo_stats"] and "protocol_search" in offered
    assert "overdue" in next(tool for tool in fake_provider.tool_requests[0].tools if tool["function"]["name"] == "todos_list")["function"]["description"]
    # Name wieder eingesetzt und markiert; Zahl von hocX; Satz mit erfundenem Platzhalter verworfen; kein Link
    assert "Anna Muster bestellt das Zelt." in result.text
    assert {"text": "Anna Muster", "inserted": True} in result.segments
    assert re.search(r"Offen sind \d+ Pendenzen", result.text)
    assert "erfunden" not in result.text and "weitere" not in result.text
    assert "evil" not in result.text and "http" not in result.text
    # Quellen nur aus gelieferten Kennungen, relativ, mit Klartext-Titel
    assert len(result.data_sources) == 1 and result.data_sources[0]["path"].startswith("/todos")
    assert result.number_card["tool"] == "todo_stats" and result.number_card["path"] == "/todos"
    assert result.charged == settings_service.DEFAULT_MODELS.M.tariff
    month = _month(db, tenant.id)
    assert (month.booked, month.reserved, month.questions_data) == (settings_service.DEFAULT_MODELS.M.tariff, 0, 1)
    row = db.scalar(select(AssistantQuestion).where(AssistantQuestion.public_id == result.question_id))
    assert (row.path, row.outcome, row.stage, row.tool_calls) == ("data", "answered", "M", 2)
    assert row.placeholders.get("Person", 0) >= 1 and not row.confidential


def test_source_requirement_without_tool_result_charges_nothing(db, areas, fake_provider):  # noqa: F811
    """Ohne ein einziges Werkzeugergebnis keine Quelle: das Modell antwortet zweimal ohne Werkzeug (beim ersten
    Mal schickt hocX es einmal zurück an die Werkzeuge, 1.18) und mit einer erfundenen Kennung."""
    tenant, anna = areas["tenant"], areas["anna"]
    _ready(db, tenant, anna)
    fake_provider.replies = {"einordnung": [json.dumps(ROUTER_DATA)]}
    fake_provider.tool_replies = [_final("Es gibt viele Pendenzen.", sources=["q42"]), _final("Es gibt viele Pendenzen.", sources=["q42"])]
    result = service.ask(db, _user(db, anna), question="Welche Pendenzen sind offen?", area="todos", locale="de")
    assert result.kind == "data_no_source" and result.charged == 0
    assert fake_provider.tool_requests[1].messages[-1]["content"] == data_service.TOOL_NUDGE
    month = _month(db, tenant.id)
    assert (month.booked, month.reserved) == (0, 0)


def test_sources_and_card_without_model_ids(db, areas, fake_provider):  # noqa: F811
    """1.18: das Modell nennt keine Kennungen und schreibt die Zahl frei - hocX setzt Quellen aus dem
    gelieferten Werkzeugergebnis, wählt die Zahlen-Karte und ersetzt die freie Zahl durch den Wert."""
    tenant, anna = areas["tenant"], areas["anna"]
    _ready(db, tenant, anna)
    fake_provider.replies = {"einordnung": [json.dumps({**ROUTER_DATA, "group": "todos"})]}
    fake_provider.tool_replies = [[("todos_list", {})], [("todo_stats", {})],
                                  _final("Es sind 977 Pendenzen offen. Sie stehen in der Liste.")]
    result = service.ask(db, _user(db, anna), question="Wie viele Pendenzen sind offen?", area="todos", locale="de")
    assert result.kind == "data_answer", result
    assert "977" not in result.text and re.search(r"Es sind \d+ Pendenzen offen", result.text)
    assert result.data_sources and all(chip["path"].startswith("/todos") for chip in result.data_sources)
    assert result.number_card["tool"] == "todo_stats" and result.number_card["values"][0]["key"] == "offen"
    assert f"Es sind {result.number_card['values'][0]['value']} Pendenzen offen" in result.text


def test_invalid_final_answer_uses_fallback_model_without_extra_charge(db, areas, fake_provider):  # noqa: F811
    tenant, anna = areas["tenant"], areas["anna"]
    _ready(db, tenant, anna)
    models = settings_service.DEFAULT_MODELS
    fake_provider.replies = {"einordnung": [json.dumps(ROUTER_DATA)]}
    fake_provider.tool_replies = [[("todos_list", {})], "kein json", "immer noch kein json",
                                  _final("Die Pendenzen stehen in der Liste.")]
    result = service.ask(db, _user(db, anna), question="Welche Pendenzen sind offen?", area="todos", locale="de")
    assert result.kind == "data_answer" and result.charged == models.M.tariff
    assert [request.model for request in fake_provider.tool_requests][-2:] == [models.M.model, models.M.fallback]
    month = _month(db, tenant.id)
    assert month.booked == models.M.tariff


def test_help_answer_without_json_uses_fallback_model(db, areas, fake_provider):  # noqa: F811
    """Echter Lauf 15.12.: viele Hilfe- und Ablehnungsfragen endeten mit ``bad_response``. Jetzt nachsichtig
    gelesen (Codeblock) und bei ungültiger Antwort einmal das Ersatzmodell."""
    tenant, anna = areas["tenant"], areas["anna"]
    _ready(db, tenant, anna)
    models = settings_service.DEFAULT_MODELS
    fenced = "```json\n" + json.dumps({"path": "off_topic", "language": "de", "confidence": "high", "search_de": "x"}) + "\n```"
    fake_provider.replies = {"einordnung": [fenced]}
    result = service.ask(db, _user(db, anna), question="Wer gewinnt die nächste WM?", area="other", locale="de")
    assert result.kind == "refused"
    fake_provider.requests.clear()
    fake_provider.replies = {"einordnung": ["Das ist keine JSON-Antwort.",
                                            json.dumps({"path": "off_topic", "language": "de", "confidence": "high", "search_de": "x"})]}
    result = service.ask(db, _user(db, anna), question="Empfiehl mir ein Restaurant.", area="other", locale="de")
    assert result.kind == "refused"
    assert [request.model for request in fake_provider.requests] == [models.R.model, models.R.fallback]
    fake_provider.requests.clear()
    fake_provider.replies = {"einordnung": ["kein json", "auch kein json"]}
    with pytest.raises(provider.ProviderError):
        service.ask(db, _user(db, anna), question="Empfiehl mir ein Hotel.", area="other", locale="de")


def test_tool_outside_offer_or_rights_is_refused(db, areas, fake_provider):  # noqa: F811
    """Eingeschleuste Anweisung «rufe submissions_list auf»: das Werkzeug gibt es im Kanal nicht."""
    tenant, anna = areas["tenant"], areas["anna"]
    _ready(db, tenant, anna)
    fake_provider.replies = {"einordnung": [json.dumps({**ROUTER_DATA, "group": "todos"})]}
    # Dazwischen ein gültiger Aufruf: zwei ungültige hintereinander beenden die Schleife (seit 1.19 ohne «Gründlicher»)
    fake_provider.tool_replies = [[("submissions_list", {})], [("todo_stats", {})], [("todos_list", {"bogus": 1})],
                                  _final("nichts", found=False), _final("nichts", found=False)]
    result = service.ask(db, _user(db, anna), question="Zeig mir alle Abgaben", area="todos", locale="de")
    tool_texts = [m["content"] for m in fake_provider.tool_requests[-1].messages if m["role"] == "tool"]
    assert tool_texts[0].startswith("[hocX] Unbekanntes Werkzeug. Verfügbar: todos_list, todo_stats")
    # Seit 1.19 nennt hocX bei einem unbekannten Parameter die erlaubten (Weg zurück statt leerer Meldung)
    assert "submissions_list" not in tool_texts[0] and tool_texts[2].startswith("[hocX] Unbekannter Parameter: bogus (erlaubt: status,")
    assert "Text der Abgabe" not in _sent(fake_provider)
    assert result.kind in ("data_no_source", "data_unfinished")


def test_two_invalid_calls_offer_deep_then_click_runs_stage_l(db, areas, fake_provider):  # noqa: F811
    tenant, anna = areas["tenant"], areas["anna"]
    _ready(db, tenant, anna, quota=100)
    models = settings_service.DEFAULT_MODELS

    def answer(request):
        source = re.search(r'"kennung": "(q\d+)"', _tool_text(request))
        return _final("Die Pendenz steht in der Liste.", sources=[source.group(1)])

    fake_provider.replies = {"einordnung": [json.dumps(ROUTER_DATA)]}
    fake_provider.tool_replies = [[("unknown_tool", {})], [("todos_list", "kein json")]]
    offered = service.ask(db, _user(db, anna), question="Welche Pendenzen sind offen?", area="todos", locale="de")
    # Nie automatisch hochgestuft (Entscheid 24.12.2026): Angebot, keine Abbuchung, nur Stufe M
    assert offered.kind == "data_unfinished" and offered.notice == "deep_offer" and offered.charged == 0
    assert offered.deep_tariff == models.L.tariff
    assert {request.model for request in fake_provider.tool_requests} == {models.M.model}
    fake_provider.tool_requests.clear()
    fake_provider.tool_replies = [[("todos_list", {})], answer]
    result = service.ask(db, _user(db, anna), question="Welche Pendenzen sind offen?", area="todos", locale="de", deep=True)
    assert result.kind == "data_answer" and result.notice == "deep_used" and result.charged == models.L.tariff
    assert fake_provider.tool_requests[-1].model == models.L.model
    month = _month(db, tenant.id)
    assert (month.booked, month.questions_deep) == (models.L.tariff, 1)


def test_no_deep_stage_without_quota(db, areas, fake_provider):  # noqa: F811
    tenant, anna = areas["tenant"], areas["anna"]
    _ready(db, tenant, anna, quota=settings_service.DEFAULT_MODELS.M.tariff + 1)
    fake_provider.replies = {"einordnung": [json.dumps(ROUTER_DATA)]}
    fake_provider.tool_replies = [[("unknown_tool", {})], [("unknown_tool", {})]]
    result = service.ask(db, _user(db, anna), question="Welche Pendenzen sind offen?", area="todos", locale="de", deep=True)
    assert result.kind == "data_unfinished" and result.notice == "deep_quota"
    month = _month(db, tenant.id)
    assert (month.booked, month.reserved) == (0, 0)


def test_cancel_stops_without_charge(db, areas, fake_provider):  # noqa: F811
    tenant, anna = areas["tenant"], areas["anna"]
    _ready(db, tenant, anna)
    cancel = threading.Event()
    steps: list[str] = []

    def progress(step, group=None, count=None):
        steps.append(step)
        if step == "tool":
            cancel.set()

    fake_provider.replies = {"einordnung": [json.dumps(ROUTER_DATA)]}
    fake_provider.tool_replies = [[("todos_list", {})], _final("nie")]
    result = service.ask(db, _user(db, anna), question="Welche Pendenzen sind offen?", area="todos", locale="de",
                         progress=progress, cancel=cancel)
    assert result.kind == "cancelled" and steps[:2] == ["routing", "tool_start"]
    assert len(fake_provider.tool_requests) == 1
    month = _month(db, tenant.id)
    assert (month.booked, month.reserved) == (0, 0)


def test_number_placeholders_and_segments():
    numbers = {"z1": {"values": {"offen": 4, "quote": 12.5}}}
    assert data_service.fill_numbers("Offen: {z1.offen}. Quote {z1.quote} %. Falsch {z2.offen}.", numbers) == "Offen: 4. Quote 12.5 %."
    from app.claude_access.anon import KnownEntities, Pseudonymizer

    anon = Pseudonymizer(known=KnownEntities())
    sent = anon.outgoing("Mail an anna@example.com")
    plain, segments = data_service.segments_of(anon, sent.replace("Mail an ", "Schreibe ") + " \x1eX\x1f")
    assert plain == "Schreibe anna@example.com X" and {"text": "anna@example.com", "inserted": True} in segments
    assert not any(segment["inserted"] and segment["text"] == "X" for segment in segments)


# ── Vertraulich ─────────────────────────────────────────────────────────────


def test_confirmation_token_is_bound_to_person_and_question():
    token = data_service.confirmation_token(1, 2, "Was steht an?", 3)
    assert data_service.verify_confirmation(token, 1, 2, "Was  steht an?") == 3
    for tenant_id, user_id, question in ((9, 2, "Was steht an?"), (1, 9, "Was steht an?"), (1, 2, "Etwas anderes?")):
        with pytest.raises(data_service.ConfidentialInvalid):
            data_service.verify_confirmation(token, tenant_id, user_id, question)
    bound = data_service.confirmation_token(1, 2, "Was steht an?", 3, session="s1")
    assert data_service.verify_confirmation(bound, 1, 2, "Was steht an?", session="s1") == 3
    with pytest.raises(data_service.ConfidentialInvalid):
        data_service.verify_confirmation(bound, 1, 2, "Was steht an?", session="s2")
    expired = data_service.confirmation_token(1, 2, "Was steht an?", 3, now=0)
    with pytest.raises(data_service.ConfidentialInvalid):
        data_service.verify_confirmation(expired, 1, 2, "Was steht an?")


def _confidential_setup(db, areas, *, opt_in: bool):  # noqa: F811
    tenant = areas["tenant"]
    boss = make_app_user(db, f"praesi-{tenant.id}@example.com", tenant_id=tenant.id, role_code="president", first_name="Paula",
                         last_name="Präsidentin")
    _ready(db, tenant, boss, confidential=opt_in)
    secret = make_event(db, tenant.id, title="Personalgespräch Paula Präsidentin", event_date=date(2026, 7, 12))
    secret.classification = CONFIDENTIAL
    db.flush()
    return tenant, boss, secret


def _events_answer(request):
    source = re.search(r'"kennung": "(q\d+)"', _tool_text(request))
    return _final("Es stehen Termine an.", sources=[source.group(1)] if source else [])


def test_confidential_offer_then_confirmed_question_with_audit(db, areas, fake_provider, tool_phase_in_test_session):  # noqa: F811
    tenant, boss, secret = _confidential_setup(db, areas, opt_in=True)
    user = _user(db, boss, mfa=True)
    question = "Welche Termine stehen im Juli an?"
    fake_provider.replies = {"einordnung": [json.dumps({**ROUTER_DATA, "group": "events"})]}
    fake_provider.tool_replies = [[("events_list", {"date_from": "2026-07-01", "date_to": "2026-07-31"})], _events_answer]
    first = service.ask(db, user, question=question, area="events", locale="de")
    assert first.kind == "data_answer" and not first.confidential
    # Vertrauliches nie ohne Bestätigung beim Anbieter
    assert "Personalgespräch" not in _sent(fake_provider)
    offer = first.confidential_offer
    assert offer and offer["count"] == 1 and offer["objects"][0]["area"] == "events"
    # Angezeigt anonymisiert (Name durch Platzhalter)
    assert "Paula" not in offer["objects"][0]["title"] and "[Person" in offer["objects"][0]["title"]
    assert tool_phase_in_test_session == [1, 2]
    # Bestätigung: direkt als Datenfrage, Stufe «vertraulich», auditiert, Inhalt pseudonymisiert beim Anbieter
    fake_provider.tool_requests.clear()
    fake_provider.tool_replies = [[("events_list", {"date_from": "2026-07-01", "date_to": "2026-07-31"})], _events_answer]
    second = service.ask(db, user, question=question, area="events", locale="de", confidential_token=offer["token"])
    assert second.kind == "data_answer" and second.confidential and second.confidential_offer is None
    sent = _sent(fake_provider)
    assert "Personalgespräch" in sent and "Paula" not in sent and "Präsidentin" not in sent
    assert tool_phase_in_test_session[-1] == 2
    audit = db.execute(text("SELECT details_json FROM audit_log WHERE tenant_id = :t AND action = 'assistant.confidential_confirmed'"),
                       {"t": tenant.id}).scalars().all()
    assert audit and audit[-1] == {"objects": 1}
    # Eine andere Frage mit demselben Token: abgelehnt, bevor etwas reserviert wird
    with pytest.raises(data_service.ConfidentialInvalid):
        service.ask(db, user, question="Etwas ganz anderes?", area="events", locale="de", confidential_token=offer["token"])


def test_no_confidential_offer_without_opt_in_or_mfa(db, areas, fake_provider):  # noqa: F811
    tenant, boss, _secret = _confidential_setup(db, areas, opt_in=False)
    for user in (_user(db, boss, mfa=True), _user(db, boss, mfa=False)):
        fake_provider.replies = {"einordnung": [json.dumps(ROUTER_DATA)]}
        fake_provider.tool_replies = [[("events_list", {"date_from": "2026-07-01"})], _events_answer]
        result = service.ask(db, user, question="Termine im Juli?", area="events", locale="de")
        assert result.confidential_offer is None
        token = data_service.confirmation_token(tenant.id, boss.id, "Termine im Juli?", 1)
        with pytest.raises(data_service.ConfidentialInvalid):
            service.ask(db, user, question="Termine im Juli?", area="events", locale="de", confidential_token=token)


# ── Organisation: zweites Opt-in ─────────────────────────────────────────────────


def test_tenant_data_opt_in_requires_ack_confidential_ack_and_fresh_login(db, areas):  # noqa: F811
    tenant = areas["tenant"]
    admin = make_app_user(db, f"admin-a2-{tenant.id}@example.com", tenant_id=tenant.id, role_code="admin")
    _ready(db, tenant, admin, data=True)
    settings_service.set_tenant_data(db, tenant.id, enabled=False, areas=[], confidential=False, actor_user_id=admin.id)
    user = _user(db, admin)
    update = routes.TenantDataUpdate
    with pytest.raises(HTTPException) as caught:
        routes.put_assistant_tenant_data(update(enabled=True, areas=["todos"]), db=db, user=user)
    assert caught.value.detail["code"] == "assistant_ack_required"
    with pytest.raises(HTTPException) as caught:
        routes.put_assistant_tenant_data(update(enabled=True, areas=[], acknowledged=True), db=db, user=user)
    assert caught.value.detail["code"] == "assistant_data_areas_required"
    with pytest.raises(HTTPException) as caught:
        routes.put_assistant_tenant_data(update(enabled=True, areas=["todos"], confidential=True, acknowledged=True), db=db, user=user)
    assert caught.value.detail["code"] == "assistant_confidential_ack_required"
    stale = _user(db, admin)
    stale.auth_time = None
    with pytest.raises(HTTPException) as caught:
        routes.put_assistant_tenant_data(update(enabled=True, areas=["todos"], acknowledged=True), db=db, user=stale)
    assert caught.value.status_code == 403
    body = routes.put_assistant_tenant_data(update(enabled=True, areas=["todos", "events"], acknowledged=True), db=db, user=user)
    assert body["data"]["enabled"] and body["data"]["areas"] == ["todos", "events"] and not body["data"]["confidential"]
    # Bereiche erweitern = mehr Inhalte hinaus: frische Anmeldung; abwählen geht ohne
    with pytest.raises(HTTPException) as caught:
        routes.put_assistant_tenant_data(update(enabled=True, areas=["todos", "events", "files"]), db=db, user=stale)
    assert caught.value.status_code == 403
    body = routes.put_assistant_tenant_data(update(enabled=True, areas=["todos"]), db=db, user=stale)
    assert body["data"]["areas"] == ["todos"]
    # Ausschalten geht ohne Bestätigung
    body = routes.put_assistant_tenant_data(update(enabled=False, areas=["todos"], confidential=True), db=db, user=user)
    assert not body["data"]["enabled"] and not body["data"]["confidential"]


def test_tenant_data_finance_only_with_confidential_and_serialized(db, areas):  # noqa: F811
    """Finanzzahlen (1.18, Schritt 3): nur zusammen mit «vertraulich», Standard aus; der Schalter wird
    serialisiert und in ``data_access`` gespiegelt, damit das spätere Werkzeug KI-Finanzzahlen andockt."""
    tenant, anna = areas["tenant"], areas["anna"]
    admin = make_app_user(db, f"admin-fin-{tenant.id}@example.com", tenant_id=tenant.id, role_code="admin")
    _ready(db, tenant, admin, confidential=False)
    user = _user(db, admin)
    update = routes.TenantDataUpdate
    areas_all = list(settings_service.DATA_AREAS)
    # Finanzzahlen ohne «vertraulich»: wird geklemmt (bleibt aus)
    body = routes.put_assistant_tenant_data(update(enabled=True, areas=areas_all, confidential=False, finance=True), db=db, user=user)
    assert not body["data"]["confidential"] and not body["data"]["finance"]
    # «vertraulich» und Finanzzahlen zusammen einschalten (vertraulich frisch -> Bestätigung nötig)
    body = routes.put_assistant_tenant_data(
        update(enabled=True, areas=areas_all, confidential=True, finance=True, confidential_acknowledged=True), db=db, user=user)
    assert body["data"]["confidential"] and body["data"]["finance"]
    assert settings_service.tenant_row(db, tenant.id).data_finance
    # Finanzzahlen spiegeln sich in der Vorprüfung einer Datenfrage (für das spätere Datenwerkzeug)
    access = settings_service.data_access(db, _user(db, anna))
    assert access.reason is None and access.confidential and access.finance
    # «vertraulich» ausschalten nimmt Finanzzahlen mit (CHECK in der Datenbank + Service-Klemme)
    body = routes.put_assistant_tenant_data(update(enabled=True, areas=areas_all, confidential=False, finance=True), db=db, user=user)
    assert not body["data"]["confidential"] and not body["data"]["finance"]
    assert not settings_service.data_access(db, _user(db, anna)).finance


def test_status_reports_data_availability(db, areas):  # noqa: F811
    tenant, anna = areas["tenant"], areas["anna"]
    _ready(db, tenant, anna)
    status = routes.get_assistant_status(db=db, user=_user(db, anna))
    assert status["available"] and status["data_available"] and not status["data_confidential"]
    # Stand des Monatskontingents für das Dock: nur Zahlen der Organisation
    assert set(status["quota"]) == {"quota", "remaining", "limit_reached", "help_tariff", "can_request_package"}


# ── Seed des Rechts ──────────────────────────────────────────────────────────


def test_migration_1620_seeds_the_catalog_roles():
    path = Path(__file__).resolve().parents[1] / "alembic" / "versions" / "1620_assistant_a2.py"
    spec = importlib.util.spec_from_file_location("m1620", path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    for role, keys in module.SYSTEM_ROLES.items():
        assert set(keys) == {key.value for key in SYSTEM_ROLE_PERMISSIONS[role]} - PARTNER_KEYS - LATER_2030.get(role, set()), role
    assert all("assistant.data" in keys for keys in module.SYSTEM_ROLES.values())


# ── Stream ───────────────────────────────────────────────────────────────────


def test_stream_events_carry_codes_not_content():
    error = routes._ask_error(data_service.ConfidentialInvalid())
    assert error.status_code == 403 and error.detail["code"] == "assistant_confidential_invalid"
    assert routes._ask_error(RuntimeError("geheim")) is None
    event = routes._sse("step", {"step": "tool", "group": "todos", "count": 3})
    assert event.startswith("event: step\ndata: ") and event.endswith("\n\n") and json.loads(event.split("data: ", 1)[1])["count"] == 3


def test_stream_requires_permission(db, areas):  # noqa: F811
    tenant, anna = areas["tenant"], areas["anna"]
    _ready(db, tenant, anna)
    user = _user(db, anna)
    user.permissions = frozenset(key for key in user.permissions if key != "assistant.use")
    with pytest.raises(HTTPException) as caught:
        routes.ask_assistant_stream(routes.AskRequest(question="Hallo?"), db=db, user=user)
    assert caught.value.status_code == 403
