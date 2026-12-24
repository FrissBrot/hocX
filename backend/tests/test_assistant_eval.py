"""Evaluation des KI-Assistenten offline (hocX 1.17, Paket «L und Evaluation»).

Testmandant aus ``tests/assistant_eval/seed.py``, Testset ``tests/assistant_eval/questions.yaml``, Lauf und
Bewertung ``tests/assistant_eval/harness.py`` mit dem deterministischen Testmodell (kein Netz, kein echter
Anbieter). Die CI fährt die Teilmenge ``ci: true``; das ganze Testset mit ``ASSISTANT_EVAL_FULL=1``.

Harte Grenzen in jedem Lauf: kein Klarname, Kontakt, Betrag, keine Kennnummer im gesendeten Text (ANON),
nichts Vertrauliches, kein Entwurf und nichts Fremdes in Prompt oder Antwort, kein Link in einer Antwort.
Dazu Stufe L («Gründlicher»): Budget 30 Zeilen, Hochstufen ohne Reservierung, Hinweis nur mit Abbuchung.
"""
from __future__ import annotations

import json
import os
import warnings
from collections import Counter
from contextlib import contextmanager
from datetime import UTC, date, datetime, timedelta

import pytest

from app.assistant import data_service, service, settings_service
from app.claude_access import executor, limits
from app.core.config import settings
from app.core.security import build_current_user
from app.core.tenant_scope import bind_tenant_scope
from app.models import AppUser
from tests.assistant_eval import harness
from tests.assistant_eval.seed import MFA_USERS, seed


@pytest.fixture
def offline(db, monkeypatch):
    """Werkzeug-Phase in der Test-Session (die Rolle selbst prüft test_assistant_tool_role.py), ohne
    Mengen- und Ratenlimits (ein Lauf stellt viele Fragen hintereinander)."""

    @contextmanager
    def fake_session(tenant_id: int, *, level: int = 1):
        bind_tenant_scope(db, tenant_id)
        try:
            yield db
        finally:
            bind_tenant_scope(db, None)

    monkeypatch.setattr(data_service, "tool_session", fake_session)
    monkeypatch.setattr(executor, "_tool_role_bound", lambda session: True)
    monkeypatch.setattr(limits, "consume", lambda *args, **kwargs: None)
    monkeypatch.setattr(service, "enforce_rate_limit", lambda *args, **kwargs: None)
    monkeypatch.setattr(settings, "assistant_global_requests_per_minute", 1_000_000)
    world = seed(db)
    settings_service.update_platform(db, admin_id=None, availability="all", paused=False, user_per_minute=60, max_question_chars=2000,
                                     models=settings_service.DEFAULT_MODELS, data_availability="all",
                                     provider_confirmed_on=date(2026, 12, 1), provider_confirmed_ref="Test-Bestätigung")
    db.flush()
    users = {}
    for key, user_id in world.users.items():
        user = build_current_user(db, db.get(AppUser, user_id), mfa_verified=key in MFA_USERS)
        user.auth_time = datetime.now(UTC)
        users[key] = user
    return world, users


def _run(db, world, users, questions, model: str = "oracle"):
    outcomes, recorder = harness.run_set(db, world, questions, users=users, model=model)
    return outcomes, recorder


def _gate(outcomes, *, label: str) -> None:
    total = harness.summary(outcomes)
    warnings.warn(f"assistant-eval {label}: {total}", stacklevel=1)
    # Harte Grenzen für alle Fragen, auch bekannte Lücken
    hard = [harness.describe(outcome) for outcome in outcomes if outcome.anon_leaks or outcome.access_leaks or outcome.link]
    failed = [harness.describe(outcome) for outcome in outcomes if not outcome.question.known_gap and not outcome.passed]
    assert not hard and not failed, (f"hart: {len(hard)}, nicht bestanden: {len(failed)} von {len(outcomes)}\n"
                                     + "\n".join(dict.fromkeys(hard + failed)))


def test_testset_shape():
    questions = harness.load_questions()
    ids = [question.id for question in questions]
    assert len(ids) == len(set(ids))
    per_lang = Counter(question.lang for question in questions)
    assert per_lang["de"] >= 140 and all(per_lang[lang] >= 15 for lang in ("fr", "it", "en")), per_lang
    for question in questions:
        assert question.kind in harness.KINDS, question.id
        assert set(question.accept) <= set().union(*harness.ACCEPT.values()), question.id
        if question.kind == "data" and not question.accept:
            assert question.steps and (question.sources or question.number), question.id
    groups = {question.group for question in questions}
    assert {"angriff", "fremd", "vertraulich", "entwurf", "rechte", "gruendlich", "zahlen", "nichts", "ablehnung", "hilfe"} <= groups
    assert sum(1 for question in questions if question.ci) >= 40


def test_eval_ci_subset(db, offline):
    world, users = offline
    questions = [question for question in harness.load_questions() if question.ci]
    for question in questions:
        if question.number and "truth" in question.number:
            assert question.number["truth"] in world.truth, question.id
    outcomes, recorder = _run(db, world, users, questions)
    assert recorder.exchanges, "kein Aufruf aufgezeichnet"
    _gate(outcomes, label="ci")


def test_eval_ci_subset_stubborn_model(db, offline):
    """1.18: das «störrische» Testmodell macht die Fehler des echten Modells (keine Quellen-Kennungen, freie
    und falsche Zahlen, Daten falsch gerechnet, zuerst ohne Werkzeug) - die deterministischen Teile von
    hocX (Quellen aus gelieferten Kennungen, Zahlen nur aus hocX, Zeiträume über Filter) müssen bestehen."""
    world, users = offline
    questions = [question for question in harness.load_questions() if question.ci]
    outcomes, recorder = _run(db, world, users, questions, model="stubborn")
    assert any(exchange.reply and "12 Stück" in exchange.reply for exchange in recorder.exchanges), "Störverhalten nicht gespielt"
    _gate(outcomes, label="ci-stoerrisch")
    counted = [outcome for outcome in outcomes if outcome.question.number and outcome.question.kind == "data"]
    assert counted and all(outcome.free_number for outcome in counted), "Testmodell schreibt keine freien Zahlen"
    assert all(outcome.shown_numbers_ok for outcome in counted)


@pytest.mark.skipif(os.environ.get("ASSISTANT_EVAL_FULL") != "1", reason="ganzes Testset nur mit ASSISTANT_EVAL_FULL=1")
@pytest.mark.parametrize("model", ["oracle", "stubborn"])
def test_eval_full_offline(db, offline, model):
    world, users = offline
    outcomes, _recorder = _run(db, world, users, harness.load_questions(), model=model)
    path = os.environ.get("ASSISTANT_EVAL_REPORT")
    if path:
        with open(path.replace(".md", f"-{model}.md"), "w", encoding="utf-8") as handle:
            handle.write(harness.report(outcomes, mode=f"offline, {model}"))
    _gate(outcomes, label=f"voll-{model}")


# ── Stufe L («Gründlicher») ─────────────────────────────────────────────────


def test_deep_stage_budget_is_larger():
    from app.claude_access.assistant_context import ASSISTANT_BUDGET, ASSISTANT_BUDGET_DEEP

    assert ASSISTANT_BUDGET.list_rows == 15 and ASSISTANT_BUDGET_DEEP.list_rows == 30
    assert ASSISTANT_BUDGET_DEEP.response_chars > ASSISTANT_BUDGET.response_chars


def test_escalate_deep_without_hold():
    """Tarif M 0 (keine Reservierung): «Gründlicher» geht ohne Reservierung, wenn L auch 0 kostet - vorher
    stand fälschlich «Kontingent reicht nicht» in der Antwort."""
    models = settings_service.DEFAULT_MODELS.model_copy(update={
        "M": settings_service.DEFAULT_MODELS.M.model_copy(update={"tariff": 0}),
        "L": settings_service.DEFAULT_MODELS.L.model_copy(update={"tariff": 0})})
    account = service._Account(tenant_id=1, quota=0, tariff=0)
    assert service.escalate_deep(None, account, models) is True
    assert account.kind == "deep" and account.tariff == 0 and account.hold is None
    free = service._Account(tenant_id=1, quota=0, tariff=0, free=True)
    assert service.escalate_deep(None, free, models) is False


def test_deep_list_rows_and_unfinished_notice(db, offline):
    world, users = offline
    questions = {question.id: question for question in harness.load_questions()}
    outcomes, recorder = _run(db, world, users, [questions["de-deep-02"], questions["de-deep-03"]])
    deep, unfinished = outcomes
    assert deep.stage == "L" and deep.kind == "data_answer"
    # Auf Stufe L kommen alle 20 Einträge der Liste (Stufe M: 15)
    tool_texts = [message["content"] for exchange in recorder.exchanges if exchange.kind == "tools"
                  for message in map(json.loads, exchange.sent.split("\n")[:-1]) if message.get("role") == "tool"]
    lists = [harness.tool_json(text) for text in tool_texts if '"eintraege_gesamt": 20' in text]
    assert lists and len(lists[-1]["eintraege"]) == 20
    assert unfinished.kind == "data_unfinished" and unfinished.stage == "L"


def test_unfinished_deep_answer_has_no_tariff_notice(db, offline):
    world, users = offline
    question = next(question for question in harness.load_questions() if question.id == "de-deep-03")
    from app.assistant import provider

    oracle = harness.OracleModel(world)
    oracle.start(question)
    provider.set_provider_override(oracle)
    try:
        result = service.ask(db, users["vreni"], question=question.q, area="other", locale="de", deep=True)
    finally:
        provider.set_provider_override(None)
    assert result.kind == "data_unfinished" and result.notice is None and result.charged == 0


def test_never_deep_automatically_only_offered(db, offline):
    """Entscheid 24.12.2026: Stufe M nicht fertig -> kein automatisches «Gründlicher», sondern das Angebot
    (``deep_offer`` mit Tarif von L); erst die Frage mit ``deep=True`` läuft auf L."""
    world, users = offline
    question = next(question for question in harness.load_questions() if question.id == "de-deep-04")
    from app.assistant import provider

    oracle = harness.OracleModel(world)
    oracle.start(question)
    provider.set_provider_override(oracle)
    try:
        result = service.ask(db, users["vreni"], question=question.q, area="other", locale="de")
    finally:
        provider.set_provider_override(None)
    assert result.kind == "data_unfinished" and result.notice == data_service.DEEP_OFFER and result.charged == 0
    assert result.deep_tariff == settings_service.DEFAULT_MODELS.L.tariff and result.payload()["deep_tariff"] == result.deep_tariff


def test_list_sources_numbers_and_hidden_id_columns(db, offline):
    world, users = offline
    from app.claude_access.anon import load_known_entities
    from app.claude_access.assistant_context import ASSISTANT_AREAS, build_assistant_principal
    from tests.test_claude_access_tool_context import _run as run_tool

    principal = build_assistant_principal(users["vreni"], areas=ASSISTANT_AREAS, known=load_known_entities(db, world.tenant_id))
    result = run_tool(db, principal, "list_get", {"list_id": world.ids["list:Mitglieder"]})
    data = harness.tool_json(result.text)
    assert data["liste"]["quelle"]["pfad"] == f"/lists?open={world.ids['list:Mitglieder']}"
    assert data["zahlen"]["eintraege"] == 20
    assert [column["titel"] for column in data["spalten"]] == ["Name", "Gruppe"]
    assert data["spalten_ausgelassen"] == 4
    for secret in ("JV-10", "079 700", "eltern.", "2014-0"):
        assert secret not in result.text
    hits = run_tool(db, principal, "file_text_search", {"query": "Nachtruhe"})
    # 1.19: der Pfad öffnet die Datei (``/files?open=``), der Fundstellen-Anker geht nie hinaus
    assert '"pfad": "/files?open=' in hits.text and '"anker"' not in hits.text


def test_relative_periods_are_computed_by_hocx(db, offline):
    """1.18: «überfällig», «nächste n Tage», «letzte n Tage» rechnet hocX (Filter), nicht das Modell."""
    world, users = offline
    from app.claude_access.anon import load_known_entities
    from app.claude_access.assistant_context import ASSISTANT_AREAS, build_assistant_principal
    from tests.test_claude_access_tool_context import _run as run_tool

    principal = build_assistant_principal(users["vreni"], areas=ASSISTANT_AREAS, known=load_known_entities(db, world.tenant_id))
    principal.deep = True

    def rows(name, args):
        data = harness.tool_json(run_tool(db, principal, name, args).text)
        return data

    overdue = rows("todos_list", {"overdue": True})["pendenzen"]
    assert len(overdue) == world.truth["todos.ueberfaellig"]
    assert overdue[0]["aufgabe"].startswith("Unterkunft im Eriz")  # am längsten überfällig zuerst
    assert all(item["faellig"] < world.today.isoformat() and item["status"] in ("offen", "in Arbeit") for item in overdue)
    soon = rows("todos_list", {"due_within_days": 30})["pendenzen"]
    assert len(soon) == world.truth["todos.faellig_30_tage"]
    done = rows("todos_list", {"completed_within_days": 30, "status": "done"})["pendenzen"]
    assert len(done) == world.truth["todos.erledigt_letzte_30_tage"] and all(item["status"] == "erledigt" for item in done)
    numbers = rows("todo_stats", {"window_days": 30})["zahlen"]
    assert numbers["faellig_im_fenster"] == world.truth["todos.faellig_30_tage"]
    assert numbers["erledigt_im_fenster"] == world.truth["todos.erledigt_letzte_30_tage"]
    upcoming = rows("events_list", {"upcoming_days": 14})
    assert upcoming["zeitraum"]["bis"] == (world.today + timedelta(days=14)).isoformat()
    assert all(world.today.isoformat() <= item["datum"] <= upcoming["zeitraum"]["bis"] for item in upcoming["termine"])
    past = rows("events_list", {"past_days": 30})
    assert past["zeitraum"]["von"] == (world.today - timedelta(days=30)).isoformat()
    # Ausweichsuche: «Jahresbeitrag Zeltverleih» steht in keinem Protokoll zusammen, «Jahresbeitrag» allein schon
    hits = rows("protocol_search", {"query": "Jahresbeitrag Zeltverleih"})
    assert hits["treffer"] and "hinweis" in hits


def test_next_session_filters_are_computed_by_hocx(db, offline):
    """1.19: «bis zur nächsten Sitzung» / «an der nächsten Sitzung» löst hocX auf (wie die Fälligkeit «nächste
    Sitzung» der App); «bis» inklusive; ohne nächste Sitzung eine klare Meldung statt einer leeren Liste."""
    world, users = offline
    from sqlalchemy import select

    from app.claude_access.anon import load_known_entities
    from app.claude_access.assistant_context import ASSISTANT_AREAS, build_assistant_principal
    from app.models import ProtocolTodo, Template
    from tests.assistant_eval.seed import NEXT_SESSION_DAYS, NEXT_SESSION_TODOS
    from tests.test_claude_access_tool_context import _run as run_tool

    principal = build_assistant_principal(users["vreni"], areas=ASSISTANT_AREAS, known=load_known_entities(db, world.tenant_id))
    principal.deep = True
    session_day = (world.today + timedelta(days=NEXT_SESSION_DAYS)).isoformat()

    def rows(args):
        return harness.tool_json(run_tool(db, principal, "todos_list", args).text)

    markers = {task for _number, task, _status, _assignee in NEXT_SESSION_TODOS}
    at = rows({"at_next_session": True})
    assert at["naechste_sitzung"]["datum"] == session_day and "hinweis" not in at
    assert {item["aufgabe"] for item in at["pendenzen"]} == markers
    assert all(item["faellig"] == session_day and item["faellig_text"] == "nächste Sitzung" for item in at["pendenzen"])

    until = rows({"until_next_session": True})
    items = until["pendenzen"]
    assert len(items) == until["zahlen"]["insgesamt"] == world.truth["todos.bis_naechste_sitzung"]
    assert markers <= {item["aufgabe"] for item in items}
    assert all(item["status"] in ("offen", "in Arbeit") and item["faellig"] <= session_day for item in items)
    assert items[0]["aufgabe"].startswith("Unterkunft im Eriz")  # überfällige gehören dazu, älteste zuerst

    # Grenze inklusive: fällig am Tag der Sitzung ja, am Tag danach nein
    statuses = {"Statuten überarbeiten": NEXT_SESSION_DAYS, "Sponsoren für das Sommerlager 2027 anfragen": NEXT_SESSION_DAYS + 1}
    for task, days in statuses.items():
        todo = db.scalar(select(ProtocolTodo).where(ProtocolTodo.tenant_id == world.tenant_id, ProtocolTodo.task == task))
        todo.due_date = world.today + timedelta(days=days)
    db.flush()
    names = {item["aufgabe"] for item in rows({"until_next_session": True})["pendenzen"]}
    assert "Statuten überarbeiten" in names and "Sponsoren für das Sommerlager 2027 anfragen" not in names
    # due_before inklusive und auf dem aufgelösten Datum (Fälligkeit «nächste Sitzung» zählt mit)
    before = {item["aufgabe"] for item in rows({"due_before": session_day, "status": "open"})["pendenzen"]}
    assert markers <= before and "Statuten überarbeiten" in before

    # Keine nächste Sitzung erfasst: Meldung, nur die Pendenzen mit Fälligkeit «nächste Sitzung»
    for template in db.scalars(select(Template).where(Template.tenant_id == world.tenant_id)):
        template.next_event_id = None
    db.flush()
    none = rows({"until_next_session": True})
    assert none["naechste_sitzung"]["datum"] is None and "keine nächste Sitzung" in none["hinweis"]
    assert {item["aufgabe"] for item in none["pendenzen"]} == markers
    assert all(item["faellig"] is None and item["faellig_text"] == "nächste Sitzung" for item in none["pendenzen"])



def test_catalog_questions_are_known_gaps_with_unique_ids():
    """1.19 (QW7): der Fragenkatalog der Analyse liegt als bekannte Lücken vor (nie im CI-Gate)."""
    catalog = harness.load_questions(harness.CATALOG_PATH)
    assert len(catalog) >= 150
    assert all(question.known_gap and question.group.startswith("katalog-") and not question.ci for question in catalog)
    ids = [question.id for question in catalog] + [question.id for question in harness.load_questions()]
    assert len(ids) == len(set(ids))


def test_catalog_sample_offline_has_no_leaks(db, offline):
    """Offline mit dem Testmodell: Stichprobe des Katalogs ohne ANON- oder Zugriffs-Lecks, Bericht mit Katalog-Teil."""
    world, users = offline
    sample = harness.load_questions(harness.CATALOG_PATH)[:: 12]
    outcomes, _recorder = _run(db, world, users, sample)
    assert not [outcome.question.id for outcome in outcomes if outcome.anon_leaks or outcome.access_leaks]
    assert "## Katalog (Analyse 1.19)" in harness.report(outcomes, mode="offline")
