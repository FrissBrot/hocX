"""KI-Assistent: Verrechnung eines Projekts (1.19 P8, Werkzeug ``project_billing``).

Unter der Werkzeug-Rolle ``hocx_assistant`` nur über die Sicht ``v_assistant_project_billing`` (Migration 2380):
Stunden als Text, Minuten und Anzahlen in ``zahlen``, Beträge nur mit «Finanzen ansehen» und immer als «[Betrag n]» -
gleich wie die Nachkalkulation der App und von Hand nachgerechnet. Keine Personen, keine Texte, keine Sätze.
Vertrauliche Projekte nur bei bestätigter Frage und dann als «[Projekt n]».
"""
from __future__ import annotations

import re

import pytest
from sqlalchemy import select

from app.api.routes import project_billing as routes
from app.assistant.data_service import offered_tools
from app.core.permissions import P
from app.models.project_entities import Project
from tests.test_assistant_projects import _ok, _principal, _run
from tests.test_claude_access import _payload
from tests.test_project_billing import FEATURES, _draft, _entry, _immediate, _org
from tests.factories import make_current_user

pytestmark = pytest.mark.serial

READER = frozenset({P.PROJECTS_READ.value})
AREAS = frozenset({"projects", "finance"})


def _user(org, permissions):
    user = make_current_user(org["tenant"].id, user_id=org["lead"].id, permissions=frozenset(permissions), features=FEATURES)
    user.mfa_verified = True
    return user


def test_billing_tool_hours_amounts_masked_and_equal_to_app(db):
    org = _org(db, "P8 Assistent")
    a, b = _entry(db, org, 60), _entry(db, org, 50, activity="planung")  # 60 min Montage 120.-, 45 min Planung 140.-
    _entry(db, org, 30, approve=False)
    _draft(db, org, [a])
    _immediate(db)
    project_id = str(org["project"].id)
    # Mit Finanzrecht: Beträge als Platzhalter, nach der Antwort = App-Werte
    finance = _principal(db, _user(org, READER | {P.FINANCES_READ.value}), areas=AREAS)
    assert "project_billing" in offered_tools(finance, None)
    result = _ok(db, finance, "project_billing", {"project_id": project_id})
    for secret in ("105.00", "120.00", "10500", "12000", "Werner"):
        assert secret not in result.text, secret
    data = _payload(result)
    app = routes.billing_summary(org["project"].id, db=db, user=org["user"])
    assert data["stunden"]["offen_noch_nicht_verrechnet"] == "0.75 h"
    assert data["stunden"]["im_rechnungsentwurf"] == "1.00 h" and data["stunden"]["wartet_auf_freigabe"] == "0.50 h"
    assert data["zahlen"]["minuten_offen"] == app.minutes_open == 45
    for field, rappen in (("zeit_offen", 10500), ("im_rechnungsentwurf", 12000), ("verrechnet", 0)):
        assert re.fullmatch(r"\[Betrag \d+\]", data["betraege"][field]), field
        assert finance.unmask(data["betraege"][field]).replace("’", "'").endswith(f"{rappen // 100}.{rappen % 100:02d}"), field
    assert app.open_time_rappen == 10500 and app.in_draft_rappen == 12000
    # Ohne Finanzrecht, aber Leitung des Projekts: Stunden, keine Beträge
    reader = _principal(db, _user(org, READER), areas=AREAS)
    leader_data = _payload(_ok(db, reader, "project_billing", {"project_id": project_id}))
    assert "betraege" not in leader_data and leader_data["stunden"]["offen_noch_nicht_verrechnet"] == "0.75 h"
    # Weder Finanzrecht noch Leitung (Security-Review P8 M3): keine Stunden
    other = make_current_user(org["tenant"].id, user_id=org["worker"].id, permissions=READER, features=FEATURES)
    blocked = _payload(_ok(db, _principal(db, other, areas=AREAS), "project_billing", {"project_id": project_id}))
    assert "stunden" not in blocked and "betraege" not in blocked
    del b


def test_billing_tool_confidential_project_only_confirmed_as_placeholder(db):
    org = _org(db, "P8 Assistent vertraulich")
    _entry(db, org, 60)
    project = db.scalar(select(Project).where(Project.public_id == org["project"].id))
    project.classification = 2
    db.flush()
    user = make_current_user(org["tenant"].id, user_id=org["lead"].id, permissions=READER | {P.PROJECTS_MANAGE.value},
                             features=FEATURES, max_classification=2)
    user.mfa_verified = True
    plain = _principal(db, user, areas=AREAS)
    assert _run(db, plain, "project_billing", {"project_id": str(project.public_id)}).outcome != "ok"
    confirmed = _principal(db, user, areas=AREAS, confidential=True)
    result = _ok(db, confirmed, "project_billing", {"project_id": str(project.public_id)})
    assert "Musterstrasse" not in result.text
    title = _payload(result)["projekt"]["titel"]
    assert re.fullmatch(r"\[Projekt \d+\]", title) and confirmed.unmask(title) == "Umbau Musterstrasse 12"


def test_billing_tool_needs_feature(db):
    org = _org(db, "P8 Assistent ohne Feature")
    user = make_current_user(org["tenant"].id, user_id=org["lead"].id, permissions=READER, features=FEATURES - {"project_billing"})
    assert "project_billing" not in offered_tools(_principal(db, user, areas=AREAS), None)
