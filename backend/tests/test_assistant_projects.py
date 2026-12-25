"""KI-Assistent: Projekte (hocX 1.19, Paket P9, Register PR-02).

Werkzeuge ``projects_list``/``project_get`` unter der Werkzeug-Rolle ``hocx_assistant`` (Migration 2190):

- Sicht wie die App (Kreis, Leitung, Stufe, Recht, Abo-Funktion); fremd, unbekannt und unsichtbar = dieselbe Antwort.
- Titel interner Projekte im Klartext (Personen darin ersetzt ANON), vertrauliche nur bei bestätigter Frage und dann
  als «[Projekt n]», nach der Antwort wieder eingesetzt; ANON kennt nur vertrauliche Titel, die die Person sieht.
- Verknüpfte Objekte nur nach der Leseregel ihres Bereichs (vertraulicher Termin am internen Projekt bleibt draussen).
- Kostenstelle nur mit Finanzzugang, Beträge als [Betrag n] - gleich wie ``project_finance_service.finances`` und
  von Hand nachgerechnet (Qualitätsregel Finanzen).
"""
from __future__ import annotations

import re
import uuid
from contextlib import contextmanager

from sqlalchemy import text

from app.assistant.data_service import offered_tools
from app.claude_access import executor
from app.claude_access.anon import Pseudonymizer, load_known_entities
from app.claude_access.assistant_context import build_assistant_principal
from app.core.permissions import P
from app.core.tenant_scope import bind_tenant_scope
from app.models import Circle, CircleMember
from app.services import project_budget_service, project_finance_service
from app.schemas.journal import JournalLineWrite
from tests.factories import make_app_user, make_current_user, make_event, make_tenant
from tests.test_claude_access import _payload
from tests.test_project_cost_center import FEATURES, TODAY, _flush, _journal, _setup, _tx, make_project

_UUID = re.compile(r"[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}")
AREAS = frozenset({"projects", "events", "todos", "protocols", "files", "finance"})
READER = frozenset({P.PROJECTS_READ.value, P.MEETINGS_READ.value, P.TODOS_READ_ALL.value, P.FILES_READ.value})


@contextmanager
def _tool_role(db, level: int = 1):
    from app.claude_access.tool_db_role import TOOL_LEVEL_KEY, TOOL_ROLE_KEY, bind_tool_role, tool_role_active

    db.flush()
    nested = db.begin_nested()
    bind_tool_role(db, level=level)
    assert tool_role_active(db)
    try:
        yield
    finally:
        db.info.pop(TOOL_ROLE_KEY, None)
        db.info.pop(TOOL_LEVEL_KEY, None)
        if nested.is_active:
            nested.rollback()
        db.execute(text("RESET ROLE"))


def _run(db, principal, name: str, args: dict):
    bind_tenant_scope(db, principal.tenant_id)
    try:
        with _tool_role(db, level=principal.confidential_level):
            return executor.run_tool(db, principal, name, args, log=lambda *a, **k: None)
    finally:
        bind_tenant_scope(db, None)


def _ok(db, principal, name, args):
    result = _run(db, principal, name, args)
    assert result.outcome == "ok", (result.reason, result.text)
    return result


def _principal(db, user, *, areas=AREAS, confidential=False):
    known = load_known_entities(db, user.current_tenant_id, viewer=user)
    return build_assistant_principal(user, areas=areas, known=known, confidential=confidential)


def _person(db, tenant_id, permissions=READER, *, features=FEATURES, level=1, mfa=False, email=None):
    account = make_app_user(db, email=email or f"p9-{uuid.uuid4().hex[:10]}@example.com", tenant_id=tenant_id, role_code="reader",
                            first_name="Ruedi", last_name="Hostettler")
    user = make_current_user(tenant_id, user_id=account.id, permissions=frozenset(permissions), features=features, max_classification=level)
    user.mfa_verified = mfa
    return user, account


def _world(db, name="P9 Projekte"):
    tenant, admin, cash, bank, book, year, accounts = _setup(db, name)
    leader = make_app_user(db, email=f"p9-leitung-{tenant.id}@example.com", tenant_id=tenant.id, role_code="writer",
                           first_name="Vreni", last_name="Zbinden")
    lager = make_project(db, tenant.id, "Sommerlager Vreni Zbinden", budget_rappen=50_000)
    lager.leader_user_id = leader.id
    secret = make_project(db, tenant.id, "Umbau Villa Sonnenhalde", classification=2)
    circle = Circle(tenant_id=tenant.id, name="Lagerleitung")
    db.add(circle)
    db.flush()
    db.add(CircleMember(tenant_id=tenant.id, circle_id=circle.id, kind="user", user_id=leader.id))
    circled = make_project(db, tenant.id, "Leiterweekend", circle_id=circle.id)
    day = make_event(db, tenant.id, "Lagertag", event_date=TODAY)
    day.project_id = lager.id
    hidden_event = make_event(db, tenant.id, "VERTRAULICH-LAGER Elterngespräch", event_date=TODAY)
    hidden_event.project_id = lager.id
    hidden_event.classification = 2
    db.flush()
    return {"tenant": tenant, "admin": admin, "cash": cash, "bank": bank, "book": book, "year": year, "accounts": accounts,
            "leader": leader, "lager": lager, "secret": secret, "circled": circled, "circle": circle, "day": day}


def test_list_shows_internal_titles_in_clear_people_as_placeholders(db):
    w = _world(db)
    user, _account = _person(db, w["tenant"].id)
    principal = _principal(db, user)
    assert {"projects_list", "project_get"} <= set(offered_tools(principal, None))
    result = _ok(db, principal, "projects_list", {})
    sent = _UUID.sub("", result.text)
    assert "Sommerlager" in sent and "Vreni" not in sent and "Zbinden" not in sent
    # Vertrauliches Projekt ohne Bestätigung und Projekt im fremden Kreis: nicht da, auch nicht als Anzahl
    assert "Sonnenhalde" not in sent and "Leiterweekend" not in sent
    payload = _payload(result)
    assert payload["zahlen"]["projekte"] == 1
    row = payload["projekte"][0]
    assert row["art"] and row["status"] == "aktiv" and row["leitung"].startswith("[Person ")
    assert principal.unmask(row["titel"]) == "Sommerlager Vreni Zbinden"
    assert row["quelle"]["pfad"] == f"/projects/{w['lager'].public_id}"


def test_circle_leader_and_manage_proof_like_the_app(db):
    w = _world(db, "P9 Kreis")
    outsider, _ = _person(db, w["tenant"].id)
    member, member_account = _person(db, w["tenant"].id)
    db.add(CircleMember(tenant_id=w["tenant"].id, circle_id=w["circle"].id, kind="user", user_id=member_account.id))
    db.flush()
    manager, _ = _person(db, w["tenant"].id, READER | {P.PROJECTS_MANAGE.value})

    def titles(user):
        rows = _payload(_ok(db, _principal(db, user), "projects_list", {}))["projekte"]
        return {row["titel"] for row in rows}

    assert not any("Leiterweekend" in title for title in titles(outsider))
    assert "Leiterweekend" in titles(member)
    assert "Leiterweekend" in titles(manager)
    # Unsichtbar = unbekannt = fremd: dieselbe Antwort
    foreign_tenant = make_tenant(db, "P9 fremd", features=("projects",))
    foreign = make_project(db, foreign_tenant.id, "Fremdprojekt")
    principal = _principal(db, outsider)
    texts = set()
    for project_id in (w["circled"].public_id, w["secret"].public_id, foreign.public_id, uuid.uuid4()):
        result = _run(db, principal, "project_get", {"project_id": str(project_id)})
        assert result.outcome != "ok"
        texts.add(result.text)
    assert len(texts) == 1


def test_rights_and_feature(db):
    w = _world(db, "P9 Rechte")
    no_right, _ = _person(db, w["tenant"].id, READER - {P.PROJECTS_READ.value})
    assert "projects_list" not in offered_tools(_principal(db, no_right), None)
    assert _run(db, _principal(db, no_right), "projects_list", {}).outcome == "denied"
    no_feature, _ = _person(db, w["tenant"].id, features=frozenset(FEATURES - {"projects"}))
    assert "projects_list" not in offered_tools(_principal(db, no_feature), None)
    # Organisation hat den Bereich nicht (z. B. Datenfragen ohne Projekte): nicht angeboten
    user, _ = _person(db, w["tenant"].id)
    assert "projects_list" not in offered_tools(_principal(db, user, areas=frozenset({"events"})), None)


def test_confidential_project_only_after_confirmation_as_placeholder(db):
    w = _world(db, "P9 Vertraulich")
    user, _ = _person(db, w["tenant"].id, READER | {P.PROJECTS_MANAGE.value}, level=2, mfa=True)
    # ANON kennt den Titel (die Person sieht das Projekt in der App): in der Frage ersetzt
    principal = _principal(db, user)
    assert principal.mask(db, "Was fehlt beim Umbau Villa Sonnenhalde?") == "Was fehlt beim [Projekt 1]?"
    # Ohne Bestätigung: nicht in der Liste, nicht lesbar
    assert "Sonnenhalde" not in _ok(db, principal, "projects_list", {}).text
    assert _run(db, principal, "project_get", {"project_id": str(w["secret"].public_id)}).outcome != "ok"
    # Bestätigte Frage: sichtbar, Titel nur als Platzhalter, nach der Antwort wieder eingesetzt
    confirmed = _principal(db, user, confidential=True)
    result = _ok(db, confirmed, "project_get", {"project_id": str(w["secret"].public_id)})
    assert "Sonnenhalde" not in result.text and "Umbau" not in result.text
    project = _payload(result)["projekt"]
    assert re.fullmatch(r"\[Projekt \d+\]", project["titel"]) and project["stufe"] == "vertraulich"
    assert confirmed.unmask(f"Beim {project['titel']} fehlt nichts.") == "Beim Umbau Villa Sonnenhalde fehlt nichts."
    # Wer das Projekt in der App nicht sieht, für den kennt ANON den Titel nicht (kein Orakel über die Existenz)
    low, _ = _person(db, w["tenant"].id, level=1)
    assert _principal(db, low).mask(db, "Umbau Villa Sonnenhalde") == "Umbau Villa Sonnenhalde"
    assert not load_known_entities(db, w["tenant"].id).projects


def test_linked_objects_follow_their_own_rules(db):
    w = _world(db, "P9 Verknüpft")
    user, _ = _person(db, w["tenant"].id)
    result = _ok(db, _principal(db, user), "project_get", {"project_id": str(w["lager"].public_id)})
    payload = _payload(result)
    assert [row["titel"] for row in payload["termine"]] == ["Lagertag"]
    assert payload["zahlen"]["termine"] == 1 and payload["zahlen"]["termine_kommend"] == 1
    assert "VERTRAULICH-LAGER" not in result.text
    # Bereich der Organisation aus: als nicht freigegeben gemeldet, keine Zahl
    only = _ok(db, _principal(db, user, areas=frozenset({"projects"})), "project_get", {"project_id": str(w["lager"].public_id)})
    data = _payload(only)
    assert "termine" not in data and "events" in data["nicht_freigegeben"] and "termine" not in data["zahlen"]
    # Ohne Finanzzugang keine Kostenstelle
    assert "kostenstelle" not in payload


def test_cost_center_matches_the_app_and_hand_calculation(db):
    w = _world(db, "P9 Kostenstelle")
    book, year, accounts, admin = w["book"], w["year"], w["accounts"], w["admin"]
    lager = w["lager"]
    _tx(db, w["bank"], "1200.00", accounts["member_fees"].id, project_id=lager.id, event_id=w["day"].id)   # Ertrag 120000
    _tx(db, w["cash"], "-120.50", accounts["material"].id, project_id=lager.id)                          # Aufwand 12050
    _tx(db, w["cash"], "10.25", accounts["material"].id, project_id=lager.id)                            # Aufwand -1025
    _tx(db, w["cash"], "-300.00", accounts["material"].id, event_id=w["day"].id)                         # ohne Projekt: zählt nicht
    from sqlalchemy import select

    from app.models.entities import LedgerAccount
    money = db.scalar(select(LedgerAccount).where(LedgerAccount.book_id == book.id, LedgerAccount.finance_account_id == w["cash"].id))
    _journal(db, admin, book, [
        JournalLineWrite(account_id=accounts["material"].public_id, debit_rappen=30_000, credit_rappen=0, project_id=lager.public_id),
        JournalLineWrite(account_id=money.public_id, debit_rappen=0, credit_rappen=30_000),
    ])
    budget = project_budget_service.ensure_project_budget(db, book.tenant_id, book.id, year.id, w["day"].id, actor_user_id=admin.user_id)
    # Gruppe budgetiert UND ein Konto darunter: das Konto ist subsumiert
    project_budget_service.set_line(db, budget, accounts["exp_pentecost_camp"].public_id, amount_rappen=100_000, note=None, actor_user_id=None)
    project_budget_service.set_line(db, budget, accounts["pfila_food"].public_id, amount_rappen=40_000, note=None, actor_user_id=None)
    project_budget_service.set_line(db, budget, accounts["member_fees"].public_id, amount_rappen=150_000, note=None, actor_user_id=None)
    project_budget_service.set_line(db, budget, accounts["material"].public_id, amount_rappen=25_000, note=None, actor_user_id=None)
    _flush(db)

    app = project_finance_service.finances(db, book, year, lager)
    # Von Hand: Ertrag 120000; Aufwand 12050 - 1025 + 30000 = 41025; Budget Ertrag 150000, Aufwand 100000 + 25000
    assert (app.income_actual_rappen, app.expense_actual_rappen) == (120_000, 41_025)
    assert (app.income_budget_rappen, app.expense_budget_rappen) == (150_000, 125_000)
    assert app.direct_budget_rappen == 50_000 and app.direct_expense_actual_rappen == 41_025

    finance_user = make_current_user(book.tenant_id, user_id=admin.user_id, permissions=READER | {P.FINANCES_READ.value}, features=FEATURES)
    principal = _principal(db, finance_user)
    result = _ok(db, principal, "project_get", {"project_id": str(lager.public_id)})
    for secret in ("1'200", "1200", "120.50", "410.25", "1'500", "1250", "500.00"):
        assert secret not in result.text, secret
    books = _payload(result)["kostenstelle"]
    assert len(books) == 1
    entry = books[0]

    def chf(rappen: int) -> str:
        sign = "-" if rappen < 0 else ""
        whole, cents = divmod(abs(rappen), 100)
        return f"{sign}{whole:,}".replace(",", "'") + f".{cents:02d}"

    expected = {
        "ertrag_ist": app.income_actual_rappen, "aufwand_ist": app.expense_actual_rappen,
        "ertrag_budget": app.income_budget_rappen, "aufwand_budget": app.expense_budget_rappen,
        "ergebnis_ist": app.result_actual_rappen, "ergebnis_budget": app.result_budget_rappen,
        "aufwand_rest": app.expense_remaining_rappen, "kostenziel_gesamte_dauer": app.direct_budget_rappen,
        "kostenziel_aufwand_alle_jahre": app.direct_expense_actual_rappen, "kostenziel_rest": app.direct_remaining_rappen,
    }
    for key, rappen in expected.items():
        assert entry[key].startswith("[Betrag "), key
        assert principal.unmask(entry[key]) == f"CHF {chf(rappen)}", (key, principal.unmask(entry[key]))
    assert entry["zahlen"]["buchungen"] == app.line_count == 4 and entry["zahlen"]["termin_budgets"] == 1
    assert entry["aufwand_ueber_budget"] is False

    # Ohne Leserecht Finanzen bzw. ohne Bereich «finance» (Finanzzahlen der Organisation aus): keine Kostenstelle
    user, _ = _person(db, book.tenant_id)
    assert "kostenstelle" not in _payload(_ok(db, _principal(db, user), "project_get", {"project_id": str(lager.public_id)}))
    no_area = _principal(db, finance_user, areas=AREAS - {"finance"})
    assert "kostenstelle" not in _payload(_ok(db, no_area, "project_get", {"project_id": str(lager.public_id)}))


def test_search_by_title_and_placeholder_never_by_name(db):
    w = _world(db, "P9 Suche")
    user, _ = _person(db, w["tenant"].id)
    principal = _principal(db, user)
    found = _payload(_ok(db, principal, "projects_list", {"query": "sommerlager"}))
    assert [row["id"] for row in found["projekte"]] == [str(w["lager"].public_id)]
    # Klarname im Suchtext trifft nie (kein Orakel gegenüber dem Anbieter)
    assert _payload(_ok(db, principal, "projects_list", {"query": "Zbinden"}))["projekte"] == []


def test_pseudonymizer_project_tokens_are_collision_safe():
    anon = Pseudonymizer()
    sent = anon.render(anon.mask_data({"titel": "[Projekt 1] wörtlich"})["titel"])
    assert sent == "(Projekt 1) wörtlich"
    token = anon.project(7, "Geheim")
    out = anon.render(token)
    anon.deliver(out)
    assert anon.unmask(out) == "Geheim" and anon.unmask("[Projekt 9]") == "[Projekt 9]"
