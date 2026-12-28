"""KI-Assistent: eigene Zeiterfassung (1.19, Entscheid 28.12.2026 «nur eigene Zeit», Werkzeug ``time_mine``).

Unter der Werkzeug-Rolle ``hocx_assistant`` nur über die Sicht ``v_assistant_time_entry`` (Migration 2420): nur Einträge
der fragenden Person (nie fremde, auch nicht als Leitung), nur mit ``time.track`` und Abo-Funktion, andere Organisation
leer, vertrauliche Projekte nur bei bestätigter Frage als «[Projekt n]», Begründungen anderer Personen maskiert.
Summen sind von Hand gegengerechnet (gerundete Minuten wie die Auswertung der App).
"""
from __future__ import annotations

import re
from datetime import date, timedelta

import pytest
from sqlalchemy import select

from app.api.routes import time_tracking as time_routes
from app.assistant.data_service import offered_tools
from app.claude_access.tools.my_time import _range
from app.core.permissions import P
from app.core.swiss_date import swiss_today
from app.models.project_entities import Project, ProjectType
from app.models.time_entities import TimeEntry
from app.schemas import time_tracking as time_sch
from tests.factories import make_current_user
from tests.test_assistant_projects import _ok, _principal, _run
from tests.test_claude_access import _payload
from tests.test_project_billing import FEATURES, _entry, _org

pytestmark = pytest.mark.serial

# time.track schliesst projects.read ein (permissions.CATALOG.implies, beim Laden der Person aufgelöst)
TRACK = frozenset({P.TIME_TRACK.value, P.PROJECTS_READ.value})
AREAS = frozenset({"projects"})
DAY = swiss_today() - timedelta(days=1)


def _worker(org, permissions=TRACK, features=FEATURES, level=1):
    return make_current_user(org["tenant"].id, user_id=org["worker"].id, permissions=frozenset(permissions), features=features,
                             max_classification=level)


def _principal_of(db, org, **kwargs):
    return _principal(db, _worker(org, **{k: v for k, v in kwargs.items() if k != "confidential"}), areas=AREAS,
                      confidential=kwargs.get("confidential", False))


def _approval(db, org):
    """Projektart mit «Freigabe nötig»: Einreichen ergibt «eingereicht» statt direkt «freigegeben»."""
    project = db.scalar(select(Project).where(Project.public_id == org["project"].id))
    db.get(ProjectType, project.project_type_id).approval_required = True
    db.flush()


def _call(db, principal, **args):
    return _payload(_ok(db, principal, "time_mine", args))


def test_only_own_entries_hours_match_hand_calculation(db):
    org = _org(db, "Zeit Assistent")
    _approval(db, org)
    # Werner (worker): 60 + 50 min -> gerundet 60 + 45; Leitung (lead) erfasst 90 min, darf nie erscheinen
    _entry(db, org, 60, worker=True, approve=False)
    _entry(db, org, 50, worker=True, activity="planung", approve=True)
    _entry(db, org, 90, approve=False)
    principal = _principal_of(db, org)
    assert "time_mine" in offered_tools(principal, None)
    data = _call(db, principal, period="this_year", date_from=None)
    assert data["zahlen"]["eintraege"] == 2 and data["zahlen"]["minuten_gesamt"] == 105
    assert data["stunden_gesamt"] == "1.75 h"
    assert data["stunden_je_status"] == {"nicht eingereicht": "1.00 h", "eingereicht, wartet auf Freigabe": "0.75 h"}
    assert sum(1 for e in data["eintraege"]) == 2
    # Leitung fragt: nur ihre eigenen 90 min, nicht die von Werner
    lead = make_current_user(org["tenant"].id, user_id=org["lead"].id, permissions=TRACK | {P.TIME_APPROVE.value, P.TIME_READ_ALL.value,
                                                                                         P.PROJECTS_MANAGE.value}, features=FEATURES)
    lead_data = _call(db, _principal(db, lead, areas=AREAS), period="this_year")
    assert lead_data["zahlen"]["eintraege"] == 1 and lead_data["stunden_gesamt"] == "1.50 h"


def test_status_filter_not_submitted_and_rejected_with_masked_reason(db):
    org = _org(db, "Zeit Zurückweisung")
    _approval(db, org)
    draft = _entry(db, org, 30, worker=True, approve=False)
    rejected = _entry(db, org, 60, worker=True, approve=True)
    reason = "Bitte mit Ruedi Hostettler abklären"
    time_routes.reject_entries(time_sch.RejectRequest(entry_ids=[rejected.public_id], reason=reason), db=db, user=org["user"])
    db.expire_all()
    principal = _principal_of(db, org)
    only_draft = _call(db, principal, status="draft", period="this_year")
    assert [e["status"] for e in only_draft["eintraege"]] == ["nicht eingereicht"] and only_draft["zahlen"]["eintraege_draft"] == 1
    back = _call(db, principal, status="rejected", period="this_year")
    assert back["zahlen"]["eintraege_rejected"] == 1
    # Zurückgewiesene zählen nicht zur Summe, sind aber einzeln sichtbar, Begründung maskiert (Personenname)
    assert back["stunden_gesamt"] == "0.00 h" and back["stunden_je_status"] == {"zurückgewiesen": "1.00 h"}
    assert "begruendung" in back["eintraege"][0]
    del draft


def test_reject_reason_person_name_is_masked(db):
    org = _org(db, "Zeit ANON")
    _approval(db, org)
    entry = _entry(db, org, 60, worker=True, approve=True)
    name = f"{org['lead'].first_name} {org['lead'].last_name}"
    time_routes.reject_entries(time_sch.RejectRequest(entry_ids=[entry.public_id], reason=f"Bitte {name} fragen"), db=db, user=org["user"])
    db.expire_all()
    principal = _principal_of(db, org)
    result = _ok(db, principal, "time_mine", {"status": "rejected", "period": "this_year"})
    assert org["lead"].last_name not in result.text and re.search(r"\[Person \d+\]", result.text)


def test_project_filter_and_other_tenant_empty(db):
    org = _org(db, "Zeit Projekt")
    foreign = _org(db, "Zeit fremd")
    _entry(db, org, 60, worker=True)
    _entry(db, foreign, 120, worker=True)
    principal = _principal_of(db, org)
    mine = _call(db, principal, project_id=str(org["project"].id), date_from=DAY.isoformat(), date_to=DAY.isoformat())
    assert mine["zahlen"]["eintraege"] == 1 and mine["projekte"][0]["id"] == str(org["project"].id)
    # Projekt einer anderen Organisation: keine Zeilen, keine Fehlermeldung mit Inhalt
    other = _call(db, principal, project_id=str(foreign["project"].id))
    assert other["zahlen"]["eintraege"] == 0 and other["eintraege"] == []
    # Dasselbe Konto-IDs in fremder Organisation (Person gehört dort einem anderen Mandanten): Gesamtliste enthält nur eigenen
    assert _call(db, principal, period="this_year")["zahlen"]["eintraege"] == 1


def test_proxy_entry_for_other_person_never_counts_for_leader(db):
    org = _org(db, "Zeit Stellvertretung")
    _entry(db, org, 60)  # Leitung selbst
    entry = _entry(db, org, 120, worker=True, approve=False)
    # Eintrag von Werner, aber von der Leitung erfasst (entered_by = Leitung): gehört Werner
    row = db.scalar(select(TimeEntry).where(TimeEntry.id == entry.id))
    row.entered_by = org["lead"].id
    db.flush()
    worker_data = _call(db, _principal_of(db, org), period="this_year")
    assert worker_data["zahlen"]["minuten_gesamt"] == 120
    lead = make_current_user(org["tenant"].id, user_id=org["lead"].id, permissions=TRACK | {P.TIME_APPROVE.value}, features=FEATURES)
    assert _call(db, _principal(db, lead, areas=AREAS), period="this_year")["zahlen"]["minuten_gesamt"] == 60


def test_without_right_feature_or_area_not_offered(db):
    org = _org(db, "Zeit Rechte")
    _entry(db, org, 60, worker=True)
    no_right = _principal_of(db, org, permissions=frozenset({P.PROJECTS_READ.value}))
    assert "time_mine" not in offered_tools(no_right, None)
    assert _run(db, no_right, "time_mine", {}).outcome == "denied"
    no_feature = _principal_of(db, org, features=frozenset(FEATURES - {"time_tracking"}))
    assert "time_mine" not in offered_tools(no_feature, None)
    assert _run(db, no_feature, "time_mine", {}).outcome == "denied"
    no_area = _principal(db, _worker(org), areas=frozenset({"events"}))
    assert "time_mine" not in offered_tools(no_area, None)


def test_confidential_project_hidden_unless_confirmed_then_placeholder(db):
    org = _org(db, "Zeit vertraulich")
    _entry(db, org, 60, worker=True)
    project = db.scalar(select(Project).where(Project.public_id == org["project"].id))
    project.classification = 2
    db.flush()
    plain = _principal_of(db, org, level=2)
    data = _call(db, plain, period="this_year")
    assert data["eintraege"] == [] and data["projekte"] == []
    assert data["nicht_angezeigt"]["eintraege"] == 1 and data["nicht_angezeigt"]["stunden"] == "1.00 h"
    assert data["stunden_gesamt"] == "0.00 h"
    confirmed = _principal_of(db, org, level=2, confidential=True)
    result = _ok(db, confirmed, "time_mine", {"period": "this_year"})
    assert "Musterstrasse" not in result.text
    shown = _payload(result)
    assert re.fullmatch(r"\[Projekt \d+\]", shown["eintraege"][0]["projekt"]["titel"]) and "nicht_angezeigt" not in shown
    assert shown["stunden_gesamt"] == "1.00 h"


def test_no_rates_or_descriptions_in_output(db):
    org = _org(db, "Zeit ohne Satz")
    _entry(db, org, 60, worker=True, description="Geheime Notiz")
    result = _ok(db, _principal_of(db, org), "time_mine", {"period": "this_year"})
    for secret in ("120", "12000", "Geheime Notiz", "rate"):
        assert secret not in result.text.replace("2026", "").replace("2027", ""), secret


def test_period_ranges():
    wed = date(2026, 12, 30)  # Mittwoch
    assert _range("this_week", wed) == (date(2026, 12, 28), date(2027, 1, 3))
    assert _range("last_week", wed) == (date(2026, 12, 21), date(2026, 12, 27))
    assert _range("this_month", wed) == (date(2026, 12, 1), date(2026, 12, 31))
    assert _range("last_month", date(2027, 1, 15)) == (date(2026, 12, 1), date(2026, 12, 31))
    assert _range("last_month", date(2026, 3, 31)) == (date(2026, 2, 1), date(2026, 2, 28))
    assert _range("this_year", wed) == (date(2026, 1, 1), date(2026, 12, 31))
    assert _range("last_year", wed) == (date(2025, 1, 1), date(2025, 12, 31))
