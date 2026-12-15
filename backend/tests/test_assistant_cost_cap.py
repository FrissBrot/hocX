"""KI-Assistent, Nachtrag zu B1 (1.17, Migration 1605): Kostendeckel je Organisation und Monat,
atomares Tageslimit der Gratis-Hilfe.

- Deckel erreicht: der Assistent pausiert nur für diese Organisation, andere fragen weiter.
- Gratis-Hilfe (ohne Kontingent) zählt zum Einkauf und damit zum Deckel.
- Standard am Abo, Abweichung je Organisation nur über die Konsole (mit Audit); im Mandantenkontext
  hält der Wächter-Trigger die Spalten fest.
- Tageslimit: parallele Anfragen belegen nie mehr Plätze als erlaubt.
"""
from __future__ import annotations

import json
import threading
import uuid
from datetime import UTC, datetime, timedelta

import pytest
from sqlalchemy import select, text
from sqlalchemy.orm import Session

from app.api.routes import admin as admin_plan_routes
from app.api.routes import admin_assistant as admin_routes
from app.api.routes import assistant as routes
from app.assistant import credits, knowledge, provider, service, settings_service
from app.assistant.provider import FakeProvider
from app.core.admin_security import CurrentAdmin
from app.core.config import settings
from app.core.db import engine
from app.core.features_generated import F
from app.core.security import build_current_user
from app.core.tenant_scope import bind_tenant_scope
from app.models import AssistantHelpDay, AssistantTenant, AssistantUsageMonth, Plan
from tests.factories import grant_tenant_feature, make_app_user, make_tenant

ROUTER_HELP = json.dumps({"path": "help", "language": "de", "confidence": "high", "search_de": "Pendenz erstellen neue"})
QUESTION = "Wie lege ich eine Pendenz an?"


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


def _plan(db, *, quota: int | None, cap_rp: int | None) -> str:
    code = f"cap_{uuid.uuid4().hex[:10]}"
    db.add(Plan(code=code, name=f"Plan {code}", included_assistant_credits=quota, assistant_cost_cap_rp=cap_rp))
    db.flush()
    return code


def _org(db, plan_code: str, name: str):
    tenant = make_tenant(db, name)
    tenant.plan_code = plan_code
    grant_tenant_feature(db, tenant.id, F.ASSISTANT.value)
    person = make_app_user(db, f"cap-{tenant.id}@example.com", tenant_id=tenant.id, role_code="admin")
    _platform(db)
    settings_service.set_tenant_enabled(db, tenant.id, True, actor_user_id=person.id)
    db.flush()
    return tenant, person


def _help(fake):
    hits = knowledge.docs_search("Pendenz erstellen neue Pendenz")
    answer = json.dumps({"found": True, "answer": "1. Öffne Pendenzen.", "sources": [hits[0].id], "target": ""})
    fake.replies = {"einordnung": [ROUTER_HELP], "antwort": [answer]}


def _spend(db, tenant_id: int, cost_uchf: int) -> None:
    db.execute(
        text("INSERT INTO assistant_usage_month (tenant_id, month, cost_uchf) VALUES (:t, :m, :c) "
             "ON CONFLICT (tenant_id, month) DO UPDATE SET cost_uchf = :c"),
        {"t": tenant_id, "m": credits.month_of(), "c": cost_uchf},
    )


def _admin() -> CurrentAdmin:
    return CurrentAdmin(admin_id=None, admin_public_id=uuid.uuid4(), email="owner-cap@example.com", display_name="Owner", role="owner")


def test_cap_pauses_only_the_one_organisation(db, fake_provider):
    code = _plan(db, quota=100, cap_rp=100)  # 1 Franken je Monat
    capped, capped_person = _org(db, code, "Deckel erreicht")
    other, other_person = _org(db, code, "Deckel frei")
    _spend(db, capped.id, 1_000_000)
    _spend(db, other.id, 500_000)
    assert credits.cost_cap_reached(db, capped.id) and not credits.cost_cap_reached(db, other.id)

    user = _user(db, capped_person)
    calls = len(fake_provider.requests)
    with pytest.raises(service.QuotaExhausted) as caught:
        service.ask(db, user, question=QUESTION, area="todos", locale="de")
    assert caught.value.reason == "cost_cap"
    # Kein Modellaufruf, keine Reservierung
    assert len(fake_provider.requests) == calls
    with pytest.raises(Exception) as route_error:
        routes.ask_assistant(routes.AskRequest(question=QUESTION, area="todos"), db=db, user=user)
    assert route_error.value.status_code == 429 and route_error.value.detail["params"]["reason"] == "cost_cap"
    assert routes.get_assistant_tenant(db=db, user=user)["usage"]["limit_reached"] is True

    # Die andere Organisation fragt weiter (keine Plattform-Pause)
    _help(fake_provider)
    assert service.ask(db, _user(db, other_person), question=QUESTION, area="todos", locale="de").kind == "answer"
    assert routes.get_assistant_tenant(db=db, user=_user(db, other_person))["usage"]["limit_reached"] is False
    assert settings_service.platform(db).paused is False


def test_free_help_counts_towards_the_cap(db, fake_provider):
    code = _plan(db, quota=None, cap_rp=1_000)
    tenant, person = _org(db, code, "Gratis-Hilfe zählt")
    _help(fake_provider)
    assert service.ask(db, _user(db, person), question=QUESTION, area="todos", locale="de").kind == "answer"
    db.expire_all()
    row = db.scalar(select(AssistantUsageMonth).where(AssistantUsageMonth.tenant_id == tenant.id))
    assert row.questions_free == 1 and row.booked == 0 and row.cost_uchf > 0
    # Deckel knapp unter dem gemessenen Einkauf: die nächste Gratis-Frage ist gesperrt
    db.execute(text("UPDATE plan SET assistant_cost_cap_rp = 0 WHERE code = :c"), {"c": code})
    with pytest.raises(service.QuotaExhausted):
        service.ask(db, _user(db, person), question=QUESTION, area="todos", locale="de")


def test_console_override_with_audit_and_back_to_plan_default(db, fake_provider):
    code = _plan(db, quota=100, cap_rp=100)
    tenant, person = _org(db, code, "Deckel Konsole")
    _spend(db, tenant.id, 1_000_000)
    assert credits.cost_cap_reached(db, tenant.id)

    data = admin_routes.put_assistant_cost_cap(
        admin_routes.CostCapUpdate(tenant_id=tenant.public_id, override=True, cost_cap_rp=500), db=db, admin=_admin())
    assert credits.cost_cap_rp(db, tenant.id) == 500 and not credits.cost_cap_reached(db, tenant.id)
    row = next(item for item in data["cost_caps"] if item["name"] == "Deckel Konsole")
    assert row["cap_rp"] == 500 and row["plan_cap_rp"] == 100 and row["reached"] is False
    # Eigener Deckel «keiner»
    admin_routes.put_assistant_cost_cap(
        admin_routes.CostCapUpdate(tenant_id=tenant.public_id, override=True, cost_cap_rp=None), db=db, admin=_admin())
    assert credits.cost_cap_rp(db, tenant.id) is None and not credits.cost_cap_reached(db, tenant.id)
    # Zurück zum Standard des Abos
    admin_routes.put_assistant_cost_cap(
        admin_routes.CostCapUpdate(tenant_id=tenant.public_id, override=False, cost_cap_rp=None), db=db, admin=_admin())
    assert credits.cost_cap_rp(db, tenant.id) == 100 and credits.cost_cap_reached(db, tenant.id)

    audits = db.execute(text(
        "SELECT details_json FROM audit_log WHERE tenant_id = :t AND action = 'assistant.cost_cap_updated' ORDER BY id"
    ), {"t": tenant.id}).scalars().all()
    assert [(a["override"], a["cost_cap_rp"]) for a in audits] == [(True, 500), (True, None), (False, None)]
    assert audits[0]["previous_rp"] == 100 and audits[0]["previous_override"] is False and audits[1]["previous_override"] is True

    with pytest.raises(Exception) as caught:
        admin_routes.put_assistant_cost_cap(
            admin_routes.CostCapUpdate(tenant_id=uuid.uuid4(), override=True, cost_cap_rp=1), db=db, admin=_admin())
    assert caught.value.status_code == 404


def test_cost_cap_cannot_be_set_in_tenant_context(db):
    code = _plan(db, quota=None, cap_rp=100)
    tenant, _ = _org(db, code, "Deckel Mandantenkontext")
    db.execute(text("SELECT set_config('app.tenant_id', :t, true)"), {"t": str(tenant.id)})
    db.execute(text("UPDATE assistant_tenant SET cost_cap_override = true, cost_cap_rp = NULL WHERE tenant_id = :t"), {"t": tenant.id})
    row = db.execute(text("SELECT cost_cap_override, cost_cap_rp FROM assistant_tenant WHERE tenant_id = :t"), {"t": tenant.id}).one()
    db.execute(text("SELECT set_config('app.tenant_id', '', true)"))
    assert tuple(row) == (False, None)


def test_plan_default_is_saved_with_the_plan(db):
    code = _plan(db, quota=None, cap_rp=None)
    payload = admin_plan_routes.AdminPlanWrite(name=f"Plan {code}", assistant_cost_cap_rp=2_500)
    result = admin_plan_routes.upsert_plan(code, payload, db=db, current_admin=_admin())
    assert result.assistant_cost_cap_rp == 2_500
    assert db.scalar(select(Plan.assistant_cost_cap_rp).where(Plan.code == code)) == 2_500


def test_daily_help_slots_and_job_cleanup(db, fake_provider):
    code = _plan(db, quota=None, cap_rp=None)
    tenant, person = _org(db, code, "Tageslimit")
    assert [credits.take_help_slot(db, tenant.id, person.id, limit=2) for _ in range(3)] == [True, True, False]
    assert credits.help_used_today(db, tenant.id, person.id) == 2
    # Ältere Tage löscht der Job
    db.add(AssistantHelpDay(tenant_id=tenant.id, user_id=person.id, day=credits.help_day() - timedelta(days=5), count=3))
    db.flush()
    credits.run(db)
    days = db.scalars(select(AssistantHelpDay.day).where(AssistantHelpDay.tenant_id == tenant.id)).all()
    assert days == [credits.help_day()]


# ── Rennen: parallele Gratis-Hilfe überschreitet das Tageslimit nie ──────────────────────────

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
def race_person():
    session = _session()
    try:
        tenant = make_tenant(session, "Tageslimit-Wettlauf")
        person = make_app_user(session, f"race-{uuid.uuid4().hex[:8]}@example.com", tenant_id=tenant.id, role_code="reader")
        session.commit()
        ids = (tenant.id, person.id)
    finally:
        _close(session)
    yield ids
    with engine.connect() as connection:
        connection.execute(text("DELETE FROM tenant WHERE id = :tid"), {"tid": ids[0]})
        connection.commit()


def test_parallel_help_questions_never_exceed_daily_limit(race_person):
    tenant_id, user_id = race_person
    barrier = threading.Barrier(12)
    results: list[bool] = []
    errors: list[BaseException] = []
    lock = threading.Lock()

    def take() -> None:
        session = _session(tenant_id)
        try:
            barrier.wait(timeout=10)
            granted = credits.take_help_slot(session, tenant_id, user_id, limit=3)
            with lock:
                results.append(granted)
        except BaseException as exc:  # noqa: BLE001 - im Test sichtbar machen
            errors.append(exc)
        finally:
            _close(session)

    threads = [threading.Thread(target=take) for _ in range(12)]
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join(timeout=30)
    assert not errors
    assert sorted(results) == [False] * 9 + [True] * 3
    with engine.connect() as connection:
        count = connection.execute(
            text("SELECT count FROM assistant_help_day WHERE tenant_id = :t AND user_id = :u"), {"t": tenant_id, "u": user_id}).scalar()
    assert count == 3


def test_override_column_defaults(db):
    code = _plan(db, quota=None, cap_rp=None)
    tenant, _ = _org(db, code, "Standardwerte")
    row = db.get(AssistantTenant, tenant.id)
    assert row.cost_cap_override is False and row.cost_cap_rp is None
