"""Personen und Zugriffe im KI-Assistenten (hocX 1.19): Werkzeuge ``person_get``, ``person_access``,
``access_who`` (unter der Rolle ``hocx_assistant``), wer sie bekommt, Erkennung «Fragen über andere
Personen», Karte «Darum siehst du das nicht» nur beim eigenen Zugriff, Zahlen-Karte nur mit Bezug,
kein automatisches «Gründlicher» für einfache Fragen."""
from __future__ import annotations

import json
import uuid
from datetime import UTC, date, datetime

import pytest
from sqlalchemy import delete, text

from app.assistant import data_service, knowledge, service
from app.claude_access.anon import load_known_entities
from app.claude_access.assistant_context import ASSISTANT_AREAS, build_assistant_principal
from app.core.features_generated import F
from app.core.security import build_current_user
from app.models import TenantFeature, TenantRole, TenantRolePermission, UserRole
from tests.factories import grant_tenant_feature, make_app_user, make_tenant
from tests.test_claude_access import _payload
from tests.test_claude_access_tool_context import _run


def _user(db, row, *, mfa: bool = True):
    user = build_current_user(db, row, mfa_verified=mfa)
    user.auth_time = datetime.now(UTC)
    return user


@pytest.fixture
def org(db):
    tenant = make_tenant(db, f"Zugriffsverein {uuid.uuid4().hex[:6]}")
    grant_tenant_feature(db, tenant.id, F.FINANCE.value)
    admin = make_app_user(db, f"za-{uuid.uuid4().hex[:6]}@example.com", tenant_id=tenant.id, role_code="admin",
                          first_name="Alma", last_name="Amstutz")
    kassier = make_app_user(db, f"zk-{uuid.uuid4().hex[:6]}@example.com", tenant_id=tenant.id, role_code="kassier",
                            first_name="Kurt", last_name="Kassenwart")
    writer = make_app_user(db, f"zw-{uuid.uuid4().hex[:6]}@example.com", tenant_id=tenant.id, role_code="writer",
                           first_name="Wanda", last_name="Wegmann")
    off = make_app_user(db, f"zo-{uuid.uuid4().hex[:6]}@example.com", tenant_id=tenant.id, role_code="kassier",
                        first_name="Otto", last_name="Ohnekonto")
    off.is_active = False
    writer.joined_at = date(2019, 3, 1)
    writer.left_at = date(2026, 11, 8)
    other = make_tenant(db, f"Fremdverein {uuid.uuid4().hex[:6]}")
    stranger = make_app_user(db, f"zf-{uuid.uuid4().hex[:6]}@example.com", tenant_id=other.id, role_code="admin",
                             first_name="Fritz", last_name="Fremdling")
    db.flush()
    return {"tenant": tenant, "admin": admin, "kassier": kassier, "writer": writer, "off": off, "stranger": stranger}


def _principal(db, row, *, mfa: bool = True, areas=ASSISTANT_AREAS):
    principal = build_assistant_principal(_user(db, row, mfa=mfa), areas=areas, known=load_known_entities(db, row.tenant_id))
    return principal


def _ask(db, principal, tool: str, args: dict, *, who: str | None = None) -> dict:
    if who is not None:
        # Platzhalter wie in einer Frage: die Person nennt den Namen, hocX vergibt den Platzhalter
        sent = principal.mask(db, f"Frage zu {who}")
        args = {**args, "person": sent.removeprefix("Frage zu ").strip()}
    result = _run(db, principal, tool, args)
    assert result.outcome == "ok", (result.reason, result.text)
    return _payload(result)


def test_admin_sees_finance_access_of_a_person_with_role_and_reason(db, org):
    principal = _principal(db, org["admin"])
    data = _ask(db, principal, "person_access", {"area": "finanzen"}, who="Kurt Kassenwart")
    assert data["gefunden"] is True and data["rollen"] == ["Kassier"]
    area = data["bereiche"][0]
    assert area["sehen"]["erlaubt"] is True and "finances.read" in area["sehen"]["grund"] and "Kassier" in principal.unmask(area["sehen"]["grund"])
    assert area["bearbeiten"]["erlaubt"] is True
    assert "alle Finanzbücher" in area["hinweis"]
    # Name geht nie hinaus, nur der Platzhalter
    assert "Kassenwart" not in json.dumps(data, ensure_ascii=False)
    writer = _ask(db, principal, "person_access", {"area": "finanzen"}, who="Wanda Wegmann")
    # Ausgetreten: Anmeldung gesperrt
    assert writer["konto"]["kann_sich_anmelden"] is False and writer["bereiche"][0]["sehen"]["erlaubt"] is False


def test_feature_not_booked_and_deactivated_account(db, org):
    db.execute(delete(TenantFeature).where(TenantFeature.tenant_id == org["tenant"].id, TenantFeature.feature_code == F.FINANCE.value))
    db.flush()
    principal = _principal(db, org["admin"])
    data = _ask(db, principal, "person_access", {"area": "finanzen"}, who="Kurt Kassenwart")
    assert data["bereiche"][0]["sehen"]["erlaubt"] is False and "Abo" in data["bereiche"][0]["sehen"]["grund"]
    off = _ask(db, principal, "person_access", {"area": "dateien"}, who="Otto Ohnekonto")
    assert off["konto"]["aktiv"] is False and off["bereiche"][0]["sehen"]["grund"] == "Konto kann sich nicht anmelden"
    who = _ask(db, principal, "access_who", {"area": "finanzen"})
    assert who["zahlen"]["personen"] == 0 and "Abo" in who["hinweis"]


def test_who_can_see_finances_and_edit_protocols(db, org):
    principal = _principal(db, org["admin"])
    finances = _ask(db, principal, "access_who", {"area": "finanzen"})
    names = {principal.unmask(row["person"]) for row in finances["personen"]}
    # Admin und Kassier; der Schreiber ist ausgetreten, der deaktivierte Kassier kann sich nicht anmelden
    assert names == {"Alma Amstutz", "Kurt Kassenwart"} and finances["zahlen"]["personen"] == 2
    protocols = _ask(db, principal, "access_who", {"area": "protokolle", "action": "edit"})
    assert {principal.unmask(row["person"]) for row in protocols["personen"]} == {"Alma Amstutz"}
    assert not any("Fremdling" in principal.unmask(row["person"]) for row in finances["personen"])


def test_without_access_manage_or_mfa_no_tool_and_fixed_refusal(db, org):
    for principal in (_principal(db, org["kassier"]), _principal(db, org["admin"], mfa=False)):
        offered = data_service.offered_tools(principal, "access")
        assert "person_access" not in offered and "access_who" not in offered
        result = _run(db, principal, "access_who", {"area": "finanzen"})
        assert result.outcome == "denied" and result.reason == "permission_missing"


def test_unknown_foreign_or_more_powerful_person_is_not_found(db, org):
    principal = _principal(db, org["admin"])
    for label in ("[Person 99]", "Fritz Fremdling", "Kurt Kassenwart"):
        # Nie über Namen, nie über unvergebene Platzhalter (kein Orakel)
        data = _ask(db, principal, "person_access", {"person": label})
        assert data == {"gefunden": False, "hinweis": data["hinweis"]}
    # Konto mit eigener Rolle access.manage (ohne Finanzrechte) sieht den Kassier nicht
    role = TenantRole(tenant_id=org["tenant"].id, name="Benutzerverwaltung")
    db.add(role)
    db.flush()
    for key in ("access.manage", "participants.read", "assistant.use", "assistant.data", "meetings.read"):
        db.add(TenantRolePermission(role_id=role.id, permission_key=key))
    manager = make_app_user(db, f"zm-{uuid.uuid4().hex[:6]}@example.com", tenant_id=org["tenant"].id, first_name="Mona", last_name="Manager")
    db.execute(delete(UserRole).where(UserRole.user_id == manager.id))
    db.add(UserRole(tenant_id=org["tenant"].id, user_id=manager.id, role_id=role.id))
    db.flush()
    limited = _principal(db, manager)
    denied = _ask(db, limited, "person_access", {}, who="Kurt Kassenwart")
    assert denied["gefunden"] is False
    listing = _ask(db, limited, "access_who", {"area": "finanzen"})
    assert listing["personen"] == []
    kinds = [kind for kind, _person, _area in limited.access_lookups]
    assert "person_denied" in kinds


def test_person_get_membership_dates_without_contacts(db, org):
    principal = _principal(db, org["kassier"])
    data = _ask(db, principal, "person_get", {}, who="Wanda Wegmann")
    assert data["mitglied"] is False and data["eingetreten"] == "2019-03-01" and data["ausgetreten"] == "2026-11-08"
    assert "rollen" not in data  # Rollen nur für Verwaltende
    assert data["quelle"]["pfad"].startswith("/participants/")
    text = json.dumps(data, ensure_ascii=False)
    assert "Wegmann" not in text and "@example.com" not in text
    admin_view = _ask(db, _principal(db, org["admin"]), "person_get", {}, who="Wanda Wegmann")
    assert admin_view["rollen"] == ["Schreiber"]


def test_audit_of_access_lookups(db, org):
    principal = _principal(db, org["admin"])
    _ask(db, principal, "person_access", {"area": "finanzen"}, who="Kurt Kassenwart")
    data_service._audit_access_lookups(db, _user(db, org["admin"]), principal)
    db.flush()
    rows = db.execute(text("SELECT outcome, entity_id, details_json FROM audit_log WHERE tenant_id = :t "
                           "AND action = 'assistant.access_viewed' ORDER BY id"), {"t": org["tenant"].id}).all()
    assert [(row.outcome, row.entity_id, row.details_json["area"]) for row in rows] == [("success", org["kassier"].id, "finanzen")]


# ── Erkennung und Karte ─────────────────────────────────────────────────────

@pytest.mark.parametrize(("question", "other", "expected"), [
    ("kann ueli gfeller die finanzen sehen?", True, "access"),
    ("Was darf Ueli Gfeller?", True, "access"),
    ("Hat Ueli Zugriff auf die Protokolle?", True, "access"),
    ("Wer kann Protokolle bearbeiten?", False, "access"),
    ("Wer kann die Finanzen sehen?", False, "access"),
    ("Wann ist Ueli ausgetreten?", True, "people"),
    ("Ist Ueli noch Mitglied?", True, "people"),
    ("Can Ueli see the finances?", True, "access"),
    ("Warum sehe ich die Finanzen nicht?", False, None),
    ("Wer hat die Pendenz zur Vereinsfahne?", False, None),
    ("Welche Pendenzen hat Ueli?", True, None),
])
def test_person_question_detection(question, other, expected):
    assert knowledge.person_question(question, other_person=other) == expected


def test_access_card_only_for_own_access_and_a_fitting_target():
    from app.core.permissions import P
    from tests.factories import make_current_user

    reader = make_current_user(1, role="reader", permissions=frozenset({P.MEETINGS_READ.value}))
    # Genau die Frage aus dem Betrieb (Name anonymisiert): Frage + typische Suchbegriffe der Einordnung
    question = "kann ueli gfeller die finanzen sehen?"
    located = knowledge.ui_locate(reader, f"{question} Rolle Recht Finanzen Zugriff Berechtigung", "de")
    assert located.blocked, "Testvoraussetzung: gesperrte Ziele vorhanden"
    assert service.card_entry(located, question, "de", path="access", about_others=True) is None
    assert service.card_entry(located, question, "de", path="help", about_others=False) is None
    own = "Warum sehe ich die Finanzen nicht?"
    own_located = knowledge.ui_locate(reader, f"{own} Finanzen Recht", "de")
    chosen = service.card_entry(own_located, own, "de", path="access", about_others=False)
    assert chosen is not None and chosen[0]["permission"] == "finances.read" and chosen[1] == "permission_missing", chosen


# ── Zahlen-Karte und Stufe ──────────────────────────────────────────────────

def test_number_card_only_when_the_answer_uses_the_block():
    todo = {"values": {"offen": 3}, "tool": "todo_stats"}
    numbers = {"z1": todo}
    assert data_service.choose_card(numbers, "z1", "Der Austritt war am 8. November.", delivered_blocks=[["z1"]],
                                    count_question=False) is None
    assert data_service.choose_card(numbers, "z1", "Offen sind {z1.offen}.", delivered_blocks=[], count_question=False) == "z1"
    assert data_service.choose_card(numbers, "z1", "", delivered_blocks=[], count_question=True) == "z1"


def test_history_rechecks_rule_one_for_shown_persons(db, org, monkeypatch):
    """Review #671: ein Verlaufseintrag mit person_access/access_who prüft beim Öffnen die Schutzregel 1 für die
    gezeigten Personen erneut - verliert die fragende Person Rechte, ist der Eintrag nicht mehr verfügbar."""
    from contextlib import contextmanager

    from app.assistant import data_service, history, settings_service
    from app.claude_access.sources import people as people_source
    from app.core.tenant_scope import bind_tenant_scope

    @contextmanager
    def test_session(tenant_id: int, *, level: int = 1):
        # Werkzeug-Phase in der Test-Session (die Rolle selbst: test_assistant_tool_role.py)
        bind_tenant_scope(db, tenant_id)
        try:
            yield db
        finally:
            bind_tenant_scope(db, None)

    monkeypatch.setattr(data_service, "tool_session", test_session)

    principal = _principal(db, org["admin"])
    _ask(db, principal, "person_access", {"area": "finanzen"}, who="Kurt Kassenwart")
    assert ("access", org["kassier"].public_id) in principal.emitted
    who_principal = _principal(db, org["admin"])
    _ask(db, who_principal, "access_who", {"area": "finanzen"})
    assert ("access", org["kassier"].public_id) in who_principal.emitted
    objects = [["access", str(org["kassier"].public_id)]]
    monkeypatch.setattr(settings_service, "data_access",
                        lambda db_, user, platform=None: settings_service.DataAccess(reason=None, areas=frozenset(ASSISTANT_AREAS)))
    assert history.still_visible(db, _user(db, org["admin"]), confidential=False, objects=objects, tools=["person_access"])
    # Die Zielperson bekommt ein Recht, das die fragende Person nicht hat -> nicht mehr verfügbar
    monkeypatch.setattr(people_source, "manageable_rights", lambda ctx, rights: False)
    assert not history.still_visible(db, _user(db, org["admin"]), confidential=False, objects=objects, tools=["access_who"])
    # Fremde Person (anderer Mandant) nie
    monkeypatch.setattr(people_source, "manageable_rights", lambda ctx, rights: True)
    assert not history.still_visible(db, _user(db, org["admin"]), confidential=False,
                                     objects=[["access", str(org["stranger"].public_id)]], tools=["person_access"])
