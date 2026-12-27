"""KI-Assistent B1 (1.17): Monatskonto, Reservierung und Abrechnung, Rennen ohne Überbuchung,
leeres Kontingent (Hilfe mit Tageslimit, Datenfragen pausiert), «Gründlicher» nur mit Kontingent,
Plattform-Monatsbudget mit Notschalter und Monatswechsel, Anzeige ohne Schreibzugriff."""
from __future__ import annotations

import json
import threading
import uuid
from datetime import UTC, datetime, timedelta

import pytest
from sqlalchemy import select, text
from sqlalchemy.orm import Session

from app.api.routes import admin_assistant as admin_routes
from app.api.routes import assistant as routes
from app.assistant import credits, knowledge, provider, service, settings_service
from app.assistant.provider import FakeProvider, ProviderError
from app.core.config import settings
from app.core.db import engine
from app.core.features_generated import F
from app.core.security import build_current_user
from app.core.tenant_scope import bind_tenant_scope
from app.models import AssistantCreditHold, AssistantPlatform, AssistantUsageMonth, Plan
from tests.factories import grant_tenant_feature, make_app_user, make_tenant

ROUTER_HELP = json.dumps({"path": "help", "language": "de", "confidence": "high", "search_de": "Pendenz erstellen neue"})
ROUTER_DATA = json.dumps({"path": "data", "language": "de", "confidence": "high", "search_de": "Pendenz offen"})


@pytest.fixture(autouse=True)
def fake_provider(monkeypatch):
    fake = FakeProvider()
    provider.set_provider_override(fake)
    monkeypatch.setattr(settings, "assistant_global_requests_per_minute", 100_000)
    yield fake
    provider.set_provider_override(None)


def _user(db, app_user):
    user = build_current_user(db, app_user)
    user.auth_time = datetime.now(UTC)
    return user


def _platform(db, **extra):
    settings_service.update_platform(db, admin_id=None, availability="all", paused=False, user_per_minute=60, max_question_chars=2000,
                                     models=settings_service.DEFAULT_MODELS, **extra)


def _ready(db, *, quota: int | None, name: str = "Kontingent Org", role: str = "writer"):
    code = f"b1_{uuid.uuid4().hex[:10]}"
    db.add(Plan(code=code, name=f"Plan {code}", included_assistant_credits=quota))
    db.flush()
    tenant = make_tenant(db, name)
    tenant.plan_code = code
    grant_tenant_feature(db, tenant.id, F.ASSISTANT.value)
    person = make_app_user(db, f"b1-{tenant.id}@example.com", tenant_id=tenant.id, role_code=role)
    _platform(db)
    settings_service.set_tenant_enabled(db, tenant.id, True, actor_user_id=person.id)
    db.flush()
    return tenant, person


def _answer(doc_id: str) -> str:
    return json.dumps({"found": True, "answer": "1. Öffne Pendenzen.", "sources": [doc_id], "target": ""})


def _help(fake, db):
    hits = knowledge.docs_search("Pendenz erstellen neue Pendenz")
    fake.replies = {"einordnung": [ROUTER_HELP], "antwort": [_answer(hits[0].id)]}


def _month(db, tenant_id) -> AssistantUsageMonth | None:
    db.expire_all()
    return db.scalar(select(AssistantUsageMonth).where(AssistantUsageMonth.tenant_id == tenant_id,
                                                       AssistantUsageMonth.month == credits.month_of()))


# ── Reservierung und Abrechnung ──────────────────────────────────────────────────────────────

def test_reserve_settle_release_never_book_twice(db):
    tenant, _ = _ready(db, quota=10)
    hold = credits.reserve(db, tenant.id, stage="S", amount=3, quota_value=10)
    assert hold is not None
    row = _month(db, tenant.id)
    assert (row.reserved, row.booked) == (3, 0)
    assert credits.settle(db, tenant.id, hold, charge=3) == 3
    # Wiederholung: bucht nichts mehr, Freigeben danach auch nicht
    assert credits.settle(db, tenant.id, hold, charge=3) is None
    assert credits.release(db, tenant.id, hold) is False
    row = _month(db, tenant.id)
    assert (row.reserved, row.booked) == (0, 3)
    # Abbuchung höchstens der reservierte Betrag
    hold = credits.reserve(db, tenant.id, stage="S", amount=1, quota_value=10)
    assert credits.settle(db, tenant.id, hold, charge=25) == 1
    # Freigabe lässt nichts gebucht
    hold = credits.reserve(db, tenant.id, stage="S", amount=2, quota_value=10)
    assert credits.release(db, tenant.id, hold) is True
    assert credits.release(db, tenant.id, hold) is False
    row = _month(db, tenant.id)
    assert (row.reserved, row.booked) == (0, 4)
    assert db.scalar(select(AssistantCreditHold.state).where(AssistantCreditHold.id == hold)) == "released"


def test_reserve_refuses_beyond_quota_and_foreign_tenant_cannot_settle(db):
    tenant, _ = _ready(db, quota=5)
    other, _ = _ready(db, quota=5, name="Andere Org")
    assert credits.reserve(db, tenant.id, stage="S", amount=5, quota_value=5) is not None
    assert credits.reserve(db, tenant.id, stage="S", amount=1, quota_value=5) is None
    hold = credits.reserve(db, other.id, stage="S", amount=1, quota_value=5)
    # Kennung einer fremden Reservierung bewirkt nichts
    assert credits.settle(db, tenant.id, hold, charge=1) is None
    assert credits.reserve(db, tenant.id, stage="S", amount=0, quota_value=5) is None


def test_upgrade_only_when_quota_suffices(db):
    tenant, _ = _ready(db, quota=30)
    hold = credits.reserve(db, tenant.id, stage="M", amount=5, quota_value=30)
    assert credits.upgrade(db, tenant.id, hold, stage="L", amount=25, quota_value=30) is True
    row = _month(db, tenant.id)
    assert row.reserved == 25
    # Zweite Frage findet nur noch 5 frei: Hochstufen geht nicht, Reservierung bleibt bei 5
    second = credits.reserve(db, tenant.id, stage="M", amount=5, quota_value=30)
    assert credits.upgrade(db, tenant.id, second, stage="L", amount=25, quota_value=30) is False
    assert db.scalar(select(AssistantCreditHold.amount).where(AssistantCreditHold.id == second)) == 5
    assert _month(db, tenant.id).reserved == 30


def test_escalate_deep_sets_tariff_or_declines(db):
    tenant, person = _ready(db, quota=26)
    models = settings_service.DEFAULT_MODELS
    account = service._Account(tenant_id=tenant.id, quota=26, tariff=models.M.tariff, kind="data")
    account.hold = credits.reserve(db, tenant.id, stage="M", amount=models.M.tariff, quota_value=26)
    assert service.escalate_deep(db, account, models) is True and account.tariff == 25 and account.kind == "deep"
    poor = service._Account(tenant_id=tenant.id, quota=26, tariff=models.M.tariff, kind="data")
    poor.hold = credits.reserve(db, tenant.id, stage="S", amount=1, quota_value=26)
    assert service.escalate_deep(db, poor, models) is False and poor.tariff == 5
    free = service._Account(tenant_id=tenant.id, quota=26, tariff=5, free=True)
    assert service.escalate_deep(db, free, models) is False


# ── Ablauf einer Frage ───────────────────────────────────────────────────────────────────────

def test_answer_books_tariff_no_source_books_nothing(db, fake_provider):
    tenant, person = _ready(db, quota=10)
    user = _user(db, person)
    _help(fake_provider, db)
    result = service.ask(db, user, question="Wie lege ich eine Pendenz an?", area="todos", locale="de")
    assert result.kind == "answer"
    row = _month(db, tenant.id)
    assert (row.booked, row.reserved, row.questions_help, row.questions_free) == (1, 0, 1, 0)
    # Gemessen inkl. Einordnung R, Einkauf = Tokens × Preis (Testanbieter: 1000 ein / 100 aus je Aufruf)
    assert row.measured >= 2 and row.cost_uchf == 2 * (1000 * 0.20 + 100 * 0.40)
    assert row.tokens_in == 2000
    assert credits.platform_cost_uchf(db) >= row.cost_uchf

    fake_provider.replies = {"einordnung": [ROUTER_HELP], "antwort": [json.dumps({"found": False, "answer": "", "sources": [], "target": ""})]}
    result = service.ask(db, user, question="Wie lege ich eine Pendenz an?", area="todos", locale="de")
    assert result.kind == "no_source"
    row = _month(db, tenant.id)
    assert (row.booked, row.reserved, row.questions_help) == (1, 0, 1)


def test_provider_error_releases_reservation(db, fake_provider):
    tenant, person = _ready(db, quota=10)
    fake_provider.replies = {"einordnung": [ProviderError("unavailable"), ProviderError("unavailable")]}
    with pytest.raises(ProviderError):
        service.ask(db, _user(db, person), question="Wie lege ich eine Pendenz an?", area="todos", locale="de")
    row = _month(db, tenant.id)
    assert (row.booked, row.reserved) == (0, 0)
    assert db.scalar(select(AssistantCreditHold.state).where(AssistantCreditHold.tenant_id == tenant.id)) == "released"


def test_busy_after_reservation_releases_hold_and_books_measured_cost(db, fake_provider):
    """Drosselung (429 statt ProviderError) nach der Reservierung: Halt frei, Einkauf von R gebucht."""
    from fastapi import HTTPException

    tenant, person = _ready(db, quota=10)
    hits = knowledge.docs_search("Pendenz erstellen neue Pendenz")
    assert hits
    fake_provider.replies = {"einordnung": [ROUTER_HELP], "antwort": [ProviderError("throttled")]}
    with pytest.raises(HTTPException) as caught:
        service.ask(db, _user(db, person), question="Wie lege ich eine Pendenz an?", area="todos", locale="de")
    assert caught.value.status_code == 429
    row = _month(db, tenant.id)
    assert (row.booked, row.reserved) == (0, 0)
    assert row.cost_uchf > 0  # Einordnung R lief und zählt zum Monatsbudget
    assert db.scalar(select(AssistantCreditHold.state).where(AssistantCreditHold.tenant_id == tenant.id)) == "released"


def test_platform_put_requires_budget_fields():
    from pydantic import ValidationError

    with pytest.raises(ValidationError):
        admin_routes.PlatformUpdate(availability="all", paused=False, user_per_minute=10, max_question_chars=2000,
                                    models=settings_service.DEFAULT_MODELS)


def test_greeting_reserves_nothing(db, fake_provider):
    tenant, person = _ready(db, quota=0)
    for _ in range(3):
        assert service.ask(db, _user(db, person), question="Danke!", area="todos", locale="de").kind == "greeting"
    assert _month(db, tenant.id) is None


def test_empty_quota_help_runs_free_until_daily_limit(db, fake_provider):
    tenant, person = _ready(db, quota=None)
    _platform(db, help_per_day=2)
    user = _user(db, person)
    for _ in range(2):
        _help(fake_provider, db)
        assert service.ask(db, user, question="Wie lege ich eine Pendenz an?", area="todos", locale="de").kind == "answer"
    row = _month(db, tenant.id)
    assert (row.booked, row.questions_help, row.questions_free) == (0, 2, 2)
    _help(fake_provider, db)
    calls = len(fake_provider.requests)
    with pytest.raises(service.QuotaExhausted):
        service.ask(db, user, question="Wie lege ich eine Pendenz an?", area="todos", locale="de")
    # Kein Modellaufruf nach dem Tageslimit
    assert len(fake_provider.requests) == calls


def test_route_maps_daily_limit_to_429(db, fake_provider):
    tenant, person = _ready(db, quota=0)
    _platform(db, help_per_day=1)
    user = _user(db, person)
    _help(fake_provider, db)
    routes.ask_assistant(routes.AskRequest(question="Wie lege ich eine Pendenz an?", area="todos"), db=db, user=user)
    with pytest.raises(Exception) as caught:
        routes.ask_assistant(routes.AskRequest(question="Wie lege ich eine Pendenz an?", area="todos"), db=db, user=user)
    assert caught.value.status_code == 429 and caught.value.detail["code"] == "assistant_quota_exhausted"


def _data_on(db, tenant_id: int, person_id: int) -> None:
    """A2: Datenfragen auf Plattform (mit Bestätigung des Anbieters) und für die Organisation an."""
    from datetime import date

    _platform(db, data_availability="all", provider_confirmed_on=date(2026, 12, 1), provider_confirmed_ref="Test-Ref")
    settings_service.set_tenant_data(db, tenant_id, enabled=True, areas=list(settings_service.DATA_AREAS), confidential=False,
                                     actor_user_id=person_id)
    db.flush()


def test_data_questions_pause_when_quota_empty(db, fake_provider):
    tenant, person = _ready(db, quota=4)
    _data_on(db, tenant.id, person.id)
    user = _user(db, person)
    fake_provider.replies = {"einordnung": [ROUTER_DATA]}
    # 4 frei, Tarif Daten 5: pausiert, Hilfe-Reservierung verfällt
    assert service.ask(db, user, question="Welche Pendenzen sind offen?", area="todos", locale="de").kind == "data_paused"
    row = _month(db, tenant.id)
    assert (row.booked, row.reserved) == (0, 0)
    tenant2, person2 = _ready(db, quota=50, name="Reiche Org")
    _data_on(db, tenant2.id, person2.id)
    fake_provider.replies = {"einordnung": [ROUTER_DATA]}
    # Mit Kontingent läuft die Werkzeug-Schleife (Testanbieter: nichts gefunden, keine Abbuchung)
    result = service.ask(db, _user(db, person2), question="Welche Pendenzen sind offen?", area="todos", locale="de")
    assert result.kind == "data_no_source"
    row = _month(db, tenant2.id)
    assert (row.booked, row.reserved) == (0, 0)


# ── Rennen: gleichzeitige Fragen überbuchen nie ──────────────────────────────────────────────

def _session(tenant_id: int | None = None) -> Session:
    session = Session(bind=engine.connect(), autoflush=False, future=True)
    if tenant_id is not None:
        bind_tenant_scope(session, tenant_id)
    return session


def _close(session: Session) -> None:
    connection = session.connection()
    session.close()
    connection.close()


@pytest.fixture
def race_tenant():
    session = _session()
    code = f"b1race_{uuid.uuid4().hex[:8]}"
    try:
        session.add(Plan(code=code, name="Wettlauf Assistent", included_assistant_credits=5))
        session.flush()
        tenant = make_tenant(session, "Assistent-Wettlauf")
        tenant.plan_code = code
        session.commit()
        value = tenant.id
    finally:
        _close(session)
    yield value
    with engine.connect() as connection:
        connection.execute(text("DELETE FROM tenant WHERE id = :tid"), {"tid": value})
        connection.execute(text("DELETE FROM plan WHERE code = :code"), {"code": code})
        connection.commit()


def test_concurrent_reservations_never_exceed_quota(race_tenant):
    barrier = threading.Barrier(10)
    holds: list[uuid.UUID | None] = []
    errors: list[BaseException] = []
    lock = threading.Lock()

    def ask_once() -> None:
        session = _session(race_tenant)
        try:
            barrier.wait(timeout=10)
            quota_value = credits.quota(session, race_tenant)
            hold = credits.reserve(session, race_tenant, stage="S", amount=1, quota_value=quota_value)
            with lock:
                holds.append(hold)
        except BaseException as exc:  # noqa: BLE001 - im Test sichtbar machen
            errors.append(exc)
        finally:
            _close(session)

    threads = [threading.Thread(target=ask_once) for _ in range(10)]
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join(timeout=30)
    assert not errors
    granted = [hold for hold in holds if hold is not None]
    assert len(granted) == 5

    # Gleichzeitiges Abrechnen derselben Reservierung (Wiederholung) bucht genau einmal
    target = granted[0]
    barrier2 = threading.Barrier(4)
    results: list[int | None] = []

    def settle_once() -> None:
        session = _session(race_tenant)
        try:
            barrier2.wait(timeout=10)
            value = credits.settle(session, race_tenant, target, charge=1)
            session.commit()
            with lock:
                results.append(value)
        except BaseException as exc:  # noqa: BLE001
            errors.append(exc)
        finally:
            _close(session)

    threads = [threading.Thread(target=settle_once) for _ in range(4)]
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join(timeout=30)
    assert not errors
    assert sorted(results, key=lambda value: value is None) == [1, None, None, None]
    with engine.connect() as connection:
        booked, reserved = connection.execute(
            text("SELECT booked, reserved FROM assistant_usage_month WHERE tenant_id = :t"), {"t": race_tenant}).one()
    assert (booked, reserved) == (1, 4)


# ── Plattform-Monatsbudget, Notschalter, Job ─────────────────────────────────────────────────

def test_budget_blocks_and_job_pauses_then_resumes_next_month(db, fake_provider):
    tenant, person = _ready(db, quota=10)
    user = _user(db, person)
    _platform(db, monthly_budget_chf=1)
    assert settings_service.availability_reason(db, user) is None
    month = credits.month_of()
    db.execute(text("INSERT INTO assistant_platform_month (month, cost_uchf) VALUES (:m, 1000000) "
                    "ON CONFLICT (month) DO UPDATE SET cost_uchf = 1000000"), {"m": month})
    # Sofort gesperrt, auch bevor der Job den Notschalter setzt
    assert settings_service.availability_reason(db, user) == "paused"
    with pytest.raises(service.AssistantUnavailable):
        service.ask(db, user, question="Wie lege ich eine Pendenz an?", area="todos", locale="de")

    now = datetime.now(UTC)
    assert credits.run(db, now=now)["paused"] == 1
    db.expire_all()
    row = db.get(AssistantPlatform, True)
    assert row.paused and row.paused_reason == "budget"
    assert credits.run(db, now=now)["paused"] == 0
    # Neuer Monat: Budget-Pause wird aufgehoben
    next_month = (month + timedelta(days=32)).replace(day=1)
    later = datetime.combine(next_month, datetime.min.time(), UTC) + timedelta(days=1)
    assert credits.run(db, now=later)["resumed"] == 1
    db.expire_all()
    row = db.get(AssistantPlatform, True)
    assert not row.paused and row.paused_reason is None


def test_manual_pause_is_not_lifted_by_month_change(db):
    _platform(db)
    settings_service.update_platform(db, admin_id=None, availability="all", paused=True, user_per_minute=60, max_question_chars=2000,
                                     models=settings_service.DEFAULT_MODELS)
    db.expire_all()
    assert db.get(AssistantPlatform, True).paused_reason == "manual"
    later = datetime.now(UTC) + timedelta(days=40)
    assert credits.run(db, now=later)["resumed"] == 0
    db.expire_all()
    assert db.get(AssistantPlatform, True).paused


def test_job_releases_stale_holds_and_deletes_closed(db):
    tenant, _ = _ready(db, quota=10)
    stale = credits.reserve(db, tenant.id, stage="S", amount=2, quota_value=10)
    done = credits.reserve(db, tenant.id, stage="S", amount=1, quota_value=10)
    credits.settle(db, tenant.id, done, charge=1)
    now = datetime.now(UTC)
    assert credits.run(db, now=now)["released"] == 0
    result = credits.run(db, now=now + timedelta(minutes=credits.STALE_MINUTES + 1))
    assert result["released"] >= 1
    row = _month(db, tenant.id)
    assert (row.reserved, row.booked) == (0, 1)
    # Später abrechnen bucht nichts mehr
    assert credits.settle(db, tenant.id, stale, charge=2) is None
    credits.run(db, now=now + timedelta(days=credits.CLOSED_RETENTION_DAYS, hours=1))
    assert db.scalar(select(AssistantCreditHold).where(AssistantCreditHold.tenant_id == tenant.id)) is None
    # Das Monatskonto bleibt
    assert _month(db, tenant.id) is not None


# ── Anzeige ──────────────────────────────────────────────────────────────────────────────────

def test_tenant_view_reads_without_writing(db, fake_provider):
    tenant, person = _ready(db, quota=300, role="admin")
    user = _user(db, person)
    view = routes.get_assistant_tenant(db=db, user=user)
    assert view["usage"]["quota"] == 300 and view["usage"]["used"] == 0 and view["usage"]["remaining"] == 300
    assert len(view["usage"]["history"]) == credits.HISTORY_MONTHS
    assert view["tariffs"] == {"S": 1, "M": 5, "L": 25}
    # Keine Zeile durch Lesen
    assert _month(db, tenant.id) is None
    # Die Organisation sieht keine gemessenen Credits und keinen Einkauf
    assert "measured" not in json.dumps(view) and "cost" not in json.dumps(view)
    _help(fake_provider, db)
    service.ask(db, user, question="Wie lege ich eine Pendenz an?", area="todos", locale="de")
    usage = routes.get_assistant_tenant(db=db, user=user)["usage"]
    assert usage["used"] == 1 and usage["remaining"] == 299 and usage["questions"]["help"] == 1


def test_history_keeps_snapshot_quota_per_month(db):
    """«Letzte Monate» zeigt je Monat das damals geltende Kontingent (Snapshot, 1840), nicht das
    aktuelle. Monate ohne Snapshot (vor Einführung oder ohne Nutzung) fallen auf das aktuelle
    Kontingent zurück."""
    tenant, _ = _ready(db, quota=100)
    assert credits.quota(db, tenant.id) == 100
    current = credits.month_of()
    past = (current - timedelta(days=40)).replace(day=1)  # innerhalb der letzten Monate
    # Nutzung im Vormonat schreibt den damals geltenden Wert (100) als Snapshot
    credits.record_usage(db, tenant.id, kind="data", free=False,
                         measured=credits.Measured(credits=5), quota_value=100, month=past)
    db.commit()
    # Kontingent steigt danach auf 500 (Abo geändert)
    db.execute(text("UPDATE plan SET included_assistant_credits = 500 WHERE code = :c"), {"c": tenant.plan_code})
    db.commit()
    assert credits.quota(db, tenant.id) == 500
    history = {row["month"]: row for row in credits.tenant_usage(db, tenant.id)["history"]}
    # Vormonat behält 100, der laufende Monat ohne Nutzung fällt auf das aktuelle Kontingent (500) zurück
    assert history[past.isoformat()]["quota"] == 100
    assert history[current.isoformat()]["quota"] == 500
    # Nutzung im laufenden Monat hält den aktuellen Wert fest, überschreibt den alten Snapshot nicht
    credits.record_usage(db, tenant.id, kind="data", free=False,
                         measured=credits.Measured(credits=5), quota_value=500, month=current)
    db.commit()
    history = {row["month"]: row for row in credits.tenant_usage(db, tenant.id)["history"]}
    assert history[current.isoformat()]["quota"] == 500 and history[past.isoformat()]["quota"] == 100


def test_admin_overview_shows_budget_and_usage(db, fake_provider):
    tenant, person = _ready(db, quota=10, name="Konsole Org")
    _platform(db, monthly_budget_chf=50)
    _help(fake_provider, db)
    service.ask(db, _user(db, person), question="Wie lege ich eine Pendenz an?", area="todos", locale="de")
    data = admin_routes._read(db)
    assert data["budget"]["budget_chf"] == 50 and data["budget"]["reached"] is False
    assert set(data["models"]) == {"R", "S", "M", "L", "I"}
    row = next(item for item in data["usage_month"] if item["name"] == "Konsole Org")
    assert row["quota"] == 10 and row["used"] == 1 and row["measured"] >= 1 and row["cost_chf"] > 0


def test_old_model_table_without_m_l_falls_back_visibly():
    legacy = {"R": {"model": "a", "fallback": None, "max_tokens": 200, "weight_in": 1, "weight_out": 1},
              "S": {"model": "b", "fallback": None, "max_tokens": 700, "weight_in": 1, "weight_out": 1}}
    assert settings_service.parse_models(legacy) is settings_service.DEFAULT_MODELS
