"""KI-Assistent A1 (1.16): Freigaben (aus als Standard), Ablauf einer Frage mit Testanbieter (keine
echten Aufrufe), Quellenpflicht, Themengrenze, Berechtigungs-Karte (Namen nie ans Modell), Zählung
ohne Inhalte, Daumen nur für eigene Fragen, Opt-in der Organisation, Endpunkt-Prüfung, Seed des
Rechts, Hilfe-Landkarte nach Rechten gefiltert."""
from __future__ import annotations

import json
from datetime import UTC, datetime

import pytest
from fastapi import HTTPException
from sqlalchemy import select, text

from app.api.routes import assistant as routes
from app.assistant import knowledge, metrics, provider, service, settings_service
from app.assistant.provider import FakeProvider, ProviderError
from app.core.config import settings
from app.core.features_generated import F
from app.core.security import build_current_user
from app.models import AssistantQuestion
from tests.factories import grant_tenant_feature, make_app_user, make_tenant

ROUTER_NAV = json.dumps({"path": "navigation", "language": "de", "confidence": "high", "search_de": "Pendenz erstellen neue"})


@pytest.fixture(autouse=True)
def fake_provider(monkeypatch):
    fake = FakeProvider()
    provider.set_provider_override(fake)
    monkeypatch.setattr(settings, "assistant_global_requests_per_minute", 100_000)
    yield fake
    provider.set_provider_override(None)


# Geschäftspartner-Rechte kamen mit 1970_business_partner dazu (Vergleich in test_migration_1970_business_partner.py)
# Projekt-Rechte kamen mit 2000_project_core dazu (Vergleich in test_migration_2000_project_core.py)
# Zeit-Rechte kamen mit 2010_time_tracking dazu (Vergleich in test_time_tracking.py)
PARTNER_KEYS = {"partners.read", "partners.manage", "projects.read", "projects.manage", "time.track", "time.approve", "time.read_all", "time.manage"}
# Kassier/Leser: 2030_kassier_reader_rights (Vergleich in test_migration_2030_kassier_reader_rights.py)
LATER_2030 = {"kassier": {"participants.read", "participants.contact_details", "projects.read", "billing.manage"}, "reader": {"projects.read"},
              "president": {"billing.manage"}}  # 2030_kassier_reader_rights, 2390_project_billing (billing.manage)

# 3040_expense_claim (1.20 K13): Auslagen einreichen für alle Standardrollen, freigeben für die Kasse
for _role, _keys in {"president": {"expenses.submit"}, "writer": {"expenses.submit"}, "kassier": {"expenses.submit", "expenses.decide"},
                     "reader": {"expenses.submit"}}.items():
    LATER_2030[_role] = LATER_2030.get(_role, set()) | _keys


def _user(db, app_user):
    user = build_current_user(db, app_user)
    user.auth_time = datetime.now(UTC)
    return user


def _ready(db, *, role: str = "writer", availability: str = "all", name: str = "Assistent Org"):
    tenant = make_tenant(db, name)
    grant_tenant_feature(db, tenant.id, F.ASSISTANT.value)
    person = make_app_user(db, f"{role}-{tenant.id}@example.com", tenant_id=tenant.id, role_code=role, first_name="Rita", last_name="Fragt")
    settings_service.update_platform(db, admin_id=None, availability=availability, paused=False, user_per_minute=60,
                                     max_question_chars=2000, models=settings_service.DEFAULT_MODELS)
    settings_service.set_tenant_enabled(db, tenant.id, True, actor_user_id=person.id)
    db.flush()
    return tenant, person


def _answer(doc_id: str, target: str = "", found: bool = True, text_: str = "1. Öffne Pendenzen.\n2. Klicke auf + Pendenz.") -> str:
    return json.dumps({"found": found, "answer": text_, "sources": [doc_id] if doc_id else [], "target": target})


def test_default_is_off(db):
    tenant = make_tenant(db, "Standard aus")
    person = make_app_user(db, f"aus-{tenant.id}@example.com", tenant_id=tenant.id, role_code="writer")
    user = _user(db, person)
    # Plattformzeile aus der Migration: niemand
    assert settings_service.platform(db).availability in ("none", "all", "pilot")
    settings_service.update_platform(db, admin_id=None, availability="none", paused=False, user_per_minute=6,
                                     max_question_chars=2000, models=settings_service.DEFAULT_MODELS)
    assert settings_service.availability_reason(db, user) == "platform_off"
    settings_service.update_platform(db, admin_id=None, availability="all", paused=False, user_per_minute=6,
                                     max_question_chars=2000, models=settings_service.DEFAULT_MODELS)
    assert settings_service.availability_reason(db, user) == "feature_not_booked"
    grant_tenant_feature(db, tenant.id, F.ASSISTANT.value)
    user = _user(db, person)
    assert settings_service.availability_reason(db, user) == "tenant_disabled"


def test_not_configured_without_provider(db, monkeypatch):
    provider.set_provider_override(None)
    monkeypatch.setattr(settings, "assistant_provider", "")
    tenant, person = _ready(db)
    assert settings_service.availability_reason(db, _user(db, person)) == "not_configured"


def test_pilot_and_pause(db):
    tenant, person = _ready(db, availability="pilot")
    user = _user(db, person)
    assert settings_service.availability_reason(db, user) == "not_in_pilot"
    settings_service.set_tenant_pilot(db, tenant.id, True)
    assert settings_service.availability_reason(db, user) is None
    settings_service.update_platform(db, admin_id=None, availability="pilot", paused=True, user_per_minute=6,
                                     max_question_chars=2000, models=settings_service.DEFAULT_MODELS)
    assert settings_service.availability_reason(db, user) == "paused"


def test_answer_with_source_and_target_without_org_data(db, fake_provider):
    tenant, person = _ready(db, name="Geheimverein Nord")
    user = _user(db, person)
    hits = knowledge.docs_search("Pendenz erstellen neue Pendenz")
    assert hits, "Doku-Index leer"
    fake_provider.replies = {"einordnung": [ROUTER_NAV], "antwort": [_answer(hits[0].id, "todos.create")]}
    result = service.ask(db, user, question="Wie lege ich eine Pendenz an?", area="todos", locale="de")
    assert result.kind == "answer"
    assert result.target and result.target["id"] == "todos.create" and result.target["route"] == "/todos"
    assert result.sources and result.sources[0]["page"].startswith("benutzer/")
    # Nichts über Organisation oder Person an den Anbieter
    sent = " ".join(f"{request.system} {request.user}" for request in fake_provider.requests)
    for secret in ("Geheimverein", "Rita", "Fragt", person.email):
        assert secret not in sent
    row = db.scalar(select(AssistantQuestion).where(AssistantQuestion.public_id == result.question_id))
    assert row.tenant_id == tenant.id and row.outcome == "answered" and row.area == "todos" and row.credits >= 1
    # Die Zeile hat keine Spalte für Inhalte
    columns = set(AssistantQuestion.__table__.columns.keys())
    assert not columns & {"question", "answer", "text", "content", "query", "search"}


def test_question_goes_out_pseudonymized_and_answer_comes_back(db, fake_provider):
    """ANON (1.17): Namen, Kontakt, Beträge und Organisation der Frage erreichen den Anbieter nie."""
    tenant, person = _ready(db, name="Geheimverein Nord")
    make_app_user(db, f"lea-{tenant.id}@example.com", tenant_id=tenant.id, role_code="reader", first_name="Lea", last_name="Wald")
    hits = knowledge.docs_search("Pendenz erstellen neue Pendenz")
    fake_provider.replies = {"einordnung": [ROUTER_NAV],
                             "antwort": [_answer(hits[0].id, "todos.create", text_="Weise [Person 1] die Pendenz zu ([Betrag 1]).")]}
    result = service.ask(db, _user(db, person), area="todos", locale="de",
                         question="Wie gebe ich Lea Wald (078 765 43 21) vom Geheimverein Nord eine Pendenz über CHF 80?")
    sent = " ".join(f"{request.system} {request.user}" for request in fake_provider.requests)
    # (Hilfe-Auszüge enthalten erfundene Beispielnamen und -nummern wie «Lea Huber» - geprüft wird die Frage,
    # darum eine Nummer, die in der Hilfe nicht vorkommt)
    for secret in ("Lea Wald", "078 765 43 21", "Geheimverein", "CHF 80"):
        assert secret not in sent, secret
    assert "[Person 1]" in sent and "[Telefon 1]" in sent and "[Organisation 1]" in sent
    assert result.kind == "answer" and result.text == "Weise Lea Wald die Pendenz zu (CHF 80)."


def test_source_requirement_replaces_unbacked_answer(db, fake_provider):
    tenant, person = _ready(db)
    fake_provider.replies = {"einordnung": [ROUTER_NAV], "antwort": [_answer("d999999", "erfunden.ziel")]}
    result = service.ask(db, _user(db, person), question="Wie lege ich eine Pendenz an?", area="todos", locale="de")
    assert result.kind == "no_source" and result.text == ""
    row = db.scalar(select(AssistantQuestion).where(AssistantQuestion.public_id == result.question_id))
    assert row.credits == 0 and row.outcome == "no_source"


def test_off_topic_is_refused_with_one_call(db, fake_provider):
    tenant, person = _ready(db)
    fake_provider.replies = {"einordnung": [json.dumps({"path": "off_topic", "language": "en", "confidence": "high", "search_de": ""})]}
    result = service.ask(db, _user(db, person), question="Write me a poem about the sea", area="dashboard", locale="de")
    assert result.kind == "refused" and result.language == "en"
    assert len(fake_provider.requests) == 1


def test_greeting_without_model(db, fake_provider):
    tenant, person = _ready(db)
    result = service.ask(db, _user(db, person), question="Danke!", area="todos", locale="de")
    assert result.kind == "greeting" and fake_provider.requests == []


@pytest.mark.parametrize(
    "question, expected",
    [("Hallo!", True), ("Dankeschön!", True), ("danke vielmal", True), ("merci beaucoup :)", True), ("  Thank you!!", True),
     ("ok", True), ("hallo welt", False), ("hiya", False), ("ok" + "\t" * 30 + "x", False), ("Wie lege ich ein Protokoll an?", False)],
)
def test_greeting_rule_without_regex_backtracking(question, expected):
    """Gruss-Erkennung ohne verschachtelte Regex-Wiederholung (CodeQL py/polynomial-redos)."""
    assert service._is_greeting(question) is expected


def test_data_question_answers_later_with_pages(db, fake_provider):
    tenant, person = _ready(db)
    fake_provider.replies = {"einordnung": [json.dumps({"path": "data", "language": "de", "confidence": "high", "search_de": "Pendenzen offen"})]}
    result = service.ask(db, _user(db, person), question="Welche Pendenzen sind offen?", area="todos", locale="de")
    # A2 (1.17): ohne zweites Opt-in der Organisation fester Hinweis ohne Werkzeuge; passende Seiten kommen mit.
    # Datenfragen selbst: tests/test_assistant_a2.py
    assert result.kind == "data_off" and result.data_reason == "platform_off" and result.suggestions
    assert len(fake_provider.requests) == 1


def test_access_card_names_never_reach_the_model(db, fake_provider):
    tenant, reader = _ready(db, role="reader")
    make_app_user(db, f"admin-{tenant.id}@example.com", tenant_id=tenant.id, role_code="admin", first_name="Adele", last_name="Admin")
    user = _user(db, reader)
    fake_provider.replies = {
        "einordnung": [json.dumps({"path": "access", "language": "de", "confidence": "high", "search_de": "Finanzen Konto Buchung"})],
        "antwort": [json.dumps({"found": True, "answer": "Dafür fehlt dir ein Recht.", "sources": [], "target": ""})],
    }
    result = service.ask(db, user, question="Warum sehe ich die Finanzen nicht?", area="dashboard", locale="de")
    assert result.access is not None
    assert result.access["reason"] in ("feature_not_booked", "permission_missing")
    assert any("Adele" in name for name in result.access["helpers"])
    sent = " ".join(f"{request.system} {request.user}" for request in fake_provider.requests)
    assert "Adele" not in sent


def test_too_long_question_is_rejected_not_cut(db):
    tenant, person = _ready(db)
    settings_service.update_platform(db, admin_id=None, availability="all", paused=False, user_per_minute=60,
                                     max_question_chars=200, models=settings_service.DEFAULT_MODELS)
    with pytest.raises(service.QuestionInvalid, match="too_long"):
        service.ask(db, _user(db, person), question="x" * 201, area="todos", locale="de")


def test_provider_error_is_counted_without_content(db, fake_provider):
    tenant, person = _ready(db)
    fake_provider.replies = {"einordnung": [ProviderError("unauthorized")]}
    with pytest.raises(ProviderError):
        service.ask(db, _user(db, person), question="Wie lege ich eine Pendenz an?", area="todos", locale="de")
    row = db.scalar(select(AssistantQuestion).where(AssistantQuestion.tenant_id == tenant.id).order_by(AssistantQuestion.id.desc()))
    assert row.outcome == "error" and row.error_code == "unauthorized"


def test_sanitize_removes_links_and_images():
    text_ = "Siehe [hier](https://evil.example/x) und ![b](https://evil.example/b.png) oder www.evil.example/a."
    cleaned = service.sanitize_answer(text_)
    assert "evil" not in cleaned and "hier" in cleaned


def test_feedback_only_for_own_question(db, fake_provider):
    tenant, person = _ready(db)
    other = make_app_user(db, f"other-{tenant.id}@example.com", tenant_id=tenant.id, role_code="writer")
    result = service.ask(db, _user(db, person), question="Danke", area="todos", locale="de")
    assert not service.record_feedback(db, _user(db, other), result.question_id, 1)
    foreign_tenant, foreign = _ready(db, name="Fremde Org")
    assert not service.record_feedback(db, _user(db, foreign), result.question_id, 1)
    assert service.record_feedback(db, _user(db, person), result.question_id, -1)


def test_status_route_without_permission(db):
    tenant, person = _ready(db)
    db.execute(text("DELETE FROM tenant_role_permission WHERE permission_key = 'assistant.use' AND role_id IN "
                    "(SELECT id FROM tenant_role WHERE tenant_id = :t)"), {"t": tenant.id})
    result = routes.get_assistant_status(db=db, user=_user(db, person))
    assert result["available"] is False and result["reason"] == "permission_missing"


def test_tenant_opt_in_requires_ack_and_feature(db):
    tenant = make_tenant(db, "Opt-in Org")
    admin = make_app_user(db, f"optin-{tenant.id}@example.com", tenant_id=tenant.id, role_code="admin")
    settings_service.update_platform(db, admin_id=None, availability="all", paused=False, user_per_minute=6,
                                     max_question_chars=2000, models=settings_service.DEFAULT_MODELS)
    with pytest.raises(HTTPException) as no_feature:
        routes.put_assistant_tenant(routes.TenantUpdate(enabled=True, acknowledged=True), db=db, user=_user(db, admin))
    assert no_feature.value.status_code == 403
    grant_tenant_feature(db, tenant.id, F.ASSISTANT.value)
    with pytest.raises(HTTPException) as no_ack:
        routes.put_assistant_tenant(routes.TenantUpdate(enabled=True), db=db, user=_user(db, admin))
    assert no_ack.value.status_code == 422
    result = routes.put_assistant_tenant(routes.TenantUpdate(enabled=True, acknowledged=True), db=db, user=_user(db, admin))
    assert result["enabled"] is True
    # Opt-in setzt nie das Pilot-Kennzeichen
    assert settings_service.tenant_row(db, tenant.id).pilot is False


@pytest.mark.parametrize(("provider_name", "url", "ok"), [
    ("infomaniak", "https://api.infomaniak.com/2/ai/123/openai/v1", True),
    ("infomaniak", "http://api.infomaniak.com/2/ai/123/openai/v1", False),
    ("infomaniak", "https://api.example.com/v1", False),
    ("infomaniak", "https://user:pw@api.infomaniak.com/v1", False),
    ("infomaniak", "https://api.infomaniak.com:8443/v1", False),
    ("openai", "https://api.openai.com/v1", False),
])
def test_endpoint_only_european_provider_hosts(monkeypatch, provider_name, url, ok):
    monkeypatch.setattr(settings, "assistant_provider", provider_name)
    monkeypatch.setattr(settings, "assistant_base_url", url)
    monkeypatch.setattr(settings, "assistant_api_key", "test-key-not-real")
    if ok:
        assert provider.endpoint().endswith("/chat/completions")
    else:
        with pytest.raises(ProviderError):
            provider.endpoint()


def test_key_only_in_backend_process():
    from app.core.config import Settings

    other = Settings(HOCX_PROCESS_KIND="job-worker", ASSISTANT_API_KEY="test-key-not-real")
    other.apply_process_kind()
    assert other.assistant_api_key == ""


def test_new_tenant_roles_get_assistant_use(db):
    tenant = make_tenant(db, "Neue Org", legacy_reader=False)
    keys = db.execute(text(
        "SELECT r.system_key FROM tenant_role r JOIN tenant_role_permission p ON p.role_id = r.id "
        "WHERE r.tenant_id = :t AND p.permission_key = 'assistant.use'"), {"t": tenant.id}).scalars().all()
    assert {"president", "writer", "kassier", "reader"} <= set(keys)


def test_seed_roles_match_catalog():
    import importlib.util
    from pathlib import Path

    root = Path(__file__).resolve().parents[1]
    spec = importlib.util.spec_from_file_location("m1170", root / "alembic" / "versions" / "1170_assistant_a1.py")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    from app.core.permissions_generated import SYSTEM_ROLE_PERMISSIONS

    for role, keys in SYSTEM_ROLE_PERMISSIONS.items():
        if role == "admin":
            continue
        # attendance.manage kam später dazu (1200_event_attendance, eigener Vergleich dort)
        # attendance.manage (1200) und assistant.data (1620) kamen später dazu (eigene Vergleiche dort)
        assert set(module.SYSTEM_ROLES[role]) == {key.value for key in keys} - {"attendance.manage", "assistant.data"} - PARTNER_KEYS - LATER_2030.get(role, set()), role


def test_ui_locate_filters_by_permission(db):
    tenant, reader = _ready(db, role="reader")
    located = knowledge.ui_locate(_user(db, reader), "neue Pendenz erstellen", "de")
    assert "todos.create" not in {entry["id"] for entry in located.allowed}
    assert "todos.create" in {entry["id"] for entry, _ in located.blocked}


def test_help_map_targets_are_relative_routes():
    for entry in knowledge.help_entries().values():
        assert entry["route"].startswith("/") and "//" not in entry["route"]


def test_metrics_overview_runs(db, fake_provider):
    tenant, person = _ready(db)
    service.ask(db, _user(db, person), question="Hallo", area="todos", locale="de")
    data = metrics.overview(db)
    assert data["questions_today"] >= 1
    assert metrics.tenants(db, since=datetime(2000, 1, 1, tzinfo=UTC))


def test_pilot_flag_cannot_be_set_in_tenant_context(db):
    tenant, person = _ready(db, availability="pilot")
    db.execute(text("SELECT set_config('app.tenant_id', :t, true)"), {"t": str(tenant.id)})
    db.execute(text("UPDATE assistant_tenant SET pilot = true WHERE tenant_id = :t"), {"t": tenant.id})
    assert db.execute(text("SELECT pilot FROM assistant_tenant WHERE tenant_id = :t"), {"t": tenant.id}).scalar() is False
    db.execute(text("SELECT set_config('app.tenant_id', '', true)"))
