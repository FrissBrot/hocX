"""Klassifizierung am Protokoll (hocX 1.15, Paket K3).

Regel: wirksam = Lesekreis ∧ Stufe ≤ Clearance (Rollen-Höchststufe, ab «vertraulich» nur mit
MFA-Nachweis) - einzige Ausnahme «Protokollführung bis vertraulich nur im Lesekreis». Mindeststufe
aus dem Inhalt beim Abschluss (Bussen, Ein-/Austritte), Ausnahme der Organisation ∧ Vorlage,
Bestand ohne automatische Mindeststufe. Dazu: Stufe ändern (Herabstufen mit Begründung, MFA und
Step-up), PDF (Lesekreis ersetzt das Leserecht für Protokollinhalte, Stufe der Datenmarken),
Übernahme von Pendenzen, kommende Sitzungen als neutraler Termin, Abweichungs-Übersicht.
"""
from __future__ import annotations

import dataclasses
from datetime import UTC, date, datetime, timedelta
from types import SimpleNamespace

import pytest
from fastapi import HTTPException
from sqlalchemy import select, text

from app.api.routes import classification as routes
from app.api.routes import protocols as protocol_routes
from app.core.permissions import P
from app.documents.permissions import document_level, level_missing, may_read_final_protocol_pdf
from app.models import Circle, CircleMember, Protocol, Tenant
from app.schemas.classification import ProtocolClassificationUpdate
from app.services import protocol_classification
from app.services.access_service import AccessService
from app.services.protocol_read_scope import ProtocolReadScope
from tests.factories import (
    make_app_user,
    make_current_user,
    make_protocol,
    make_protocol_element,
    make_protocol_element_block,
    make_protocol_todo,
    make_template,
    make_tenant,
)

access = AccessService()
READ = frozenset({P.MEETINGS_READ, P.TODOS_COMPLETE_OWN})
EDIT = READ | {P.MEETINGS_READ_DRAFTS, P.MEETINGS_EDIT}
ADMIN = EDIT | {P.SETTINGS_MANAGE, P.ACCESS_MANAGE}


def _user(tenant_id, user_id, permissions, level, *, mfa=False):
    user = make_current_user(tenant_id, user_id=user_id, permissions=frozenset(permissions), max_classification=level)
    return dataclasses.replace(user, mfa_verified=mfa)


@pytest.fixture
def org(db):
    tenant = make_tenant(db, "Klassifizierungs-Organisation")
    tenant.fines_enabled = True
    template = make_template(db, tenant.id, "Vorstand")
    people = {key: make_app_user(db, f"{key}-k3@example.com", tenant_id=tenant.id, role_code="reader") for key in ("leser", "schreiber", "admin", "kreis")}
    circle = Circle(tenant_id=tenant.id, name="Vorstand")
    db.add(circle)
    db.flush()
    for key in ("schreiber", "kreis"):
        db.add(CircleMember(tenant_id=tenant.id, circle_id=circle.id, kind="user", user_id=people[key].id))

    def protocol(number, status, level=1, circle_id=None):
        row = make_protocol(db, tenant.id, template.id, number, date(2026, 3, 1), status=status)
        row.classification = level
        row.reading_circle_id = circle_id
        db.flush()
        return row

    protocols = {
        "intern_final": protocol("I-1", "abgeschlossen"),
        "vertraulich_final": protocol("V-1", "abgeschlossen", 2),
        "vertraulich_entwurf": protocol("V-2", "vorbereitet", 2),
        "kreis_vertraulich": protocol("K-1", "abgeschlossen", 2, circle.id),
        "kreis_entwurf": protocol("K-2", "vorbereitet", 2, circle.id),
    }
    users = {
        "leser": _user(tenant.id, people["leser"].id, READ, 1),
        "kreisleser": _user(tenant.id, people["kreis"].id, READ, 1, mfa=True),
        "schreiber": _user(tenant.id, people["schreiber"].id, EDIT, 1),
        "schreiber_mfa": _user(tenant.id, people["schreiber"].id, EDIT, 1, mfa=True),
        "admin_ohne_mfa": _user(tenant.id, people["admin"].id, ADMIN, 2),
        "admin": _user(tenant.id, people["admin"].id, ADMIN, 2, mfa=True),
    }
    return SimpleNamespace(tenant=tenant, template=template, circle=circle, protocols=protocols, users=users, people=people)


EXPECTED = {
    "leser": {"intern_final"},
    # Kreismitglied ohne «Vertraulich» in der Rolle: Stufe gilt auch im Kreis
    "kreisleser": {"intern_final"},
    "schreiber": {"intern_final"},
    # Protokollführung bis vertraulich nur im Lesekreis (mit MFA): Kreis-Protokolle jedes Status
    "schreiber_mfa": {"intern_final", "kreis_vertraulich", "kreis_entwurf"},
    # Rolle «vertraulich», aber Sitzung ohne MFA-Nachweis: höchstens intern
    "admin_ohne_mfa": {"intern_final"},
    "admin": {"intern_final", "vertraulich_final", "vertraulich_entwurf", "kreis_vertraulich", "kreis_entwurf"},
}


@pytest.mark.parametrize("who", sorted(EXPECTED))
def test_level_rule_is_the_same_for_single_list_and_sql(db, org, who):
    user = org.users[who]
    single = {key for key, row in org.protocols.items() if access.can_read_protocol(db, user, row.id)}
    assert single == EXPECTED[who]
    visible = access.protocol_visibility(db, user)
    assert {key for key, row in org.protocols.items() if visible(row)} == EXPECTED[who]
    scope = access.protocol_read_scope(db, user)
    ids = {row.id: key for key, row in org.protocols.items()}
    if scope is None:
        assert EXPECTED[who] == set(org.protocols)
        return
    in_sql = {ids[pid] for pid in db.scalars(select(Protocol.id).where(Protocol.id.in_(ids), scope.condition(Protocol)))}
    assert in_sql == EXPECTED[who]
    fragment, params = scope.sql_fragment("p")
    rows = db.execute(text("SELECT p.id FROM protocol p WHERE p.id = ANY(:ids)" + fragment), {"ids": list(ids), **params}).scalars()  # sql-ok: Fragment aus ProtocolReadScope
    assert {ids[pid] for pid in rows} == EXPECTED[who]


def test_connector_style_user_without_mfa_stays_internal(db, org):
    """Der Connector baut sein Konto ohne MFA-Nachweis: auch eine Admin-Rolle liest nur «intern»."""
    scope = access.protocol_read_scope(db, org.users["admin_ohne_mfa"]).only_final()
    assert scope.max_level == 1
    assert not scope.allows(org.protocols["vertraulich_final"])


def test_scope_without_level_keeps_old_rule():
    scope = ProtocolReadScope(tenant_id=1, mode="final")
    row = SimpleNamespace(id=1, tenant_id=1, status="abgeschlossen", reading_circle_id=None, classification=2, classification_min=0)
    assert scope.allows(row)
    assert not dataclasses.replace(scope, max_level=1).allows(row)


def _fine_list(db, protocol):
    element = make_protocol_element(db, protocol.id, sort_index=90)
    make_protocol_element_block(db, element.id, {}, element_type_code="fine_list")


def test_content_minimum_applies_at_close(db, org):
    protocol = make_protocol(db, org.tenant.id, org.template.id, "B-1", date(2026, 4, 1), status="durchgeführt")
    _fine_list(db, protocol)
    assert protocol_classification.content_reasons(db, protocol.id) == ["fines"]
    info = protocol_classification.info(db, org.users["admin"], protocol)
    assert info.projected_minimum == 2 and info.level == 1
    protocol_classification.apply_at_close(db, protocol)
    assert protocol.classification_content == 2
    assert protocol.classification_min == 2


def test_fines_switch_off_means_no_fine_reason(db, org):
    org.tenant.fines_enabled = False
    db.flush()
    protocol = make_protocol(db, org.tenant.id, org.template.id, "B-2", date(2026, 4, 1), status="durchgeführt")
    _fine_list(db, protocol)
    assert protocol_classification.content_reasons(db, protocol.id) == []


def test_entry_exit_is_personnel(db, org):
    protocol = make_protocol(db, org.tenant.id, org.template.id, "B-3", date(2026, 4, 1), status="durchgeführt")
    element = make_protocol_element(db, protocol.id, sort_index=91)
    make_protocol_element_block(db, element.id, {}, element_type_code="entry_exit")
    assert protocol_classification.content_reasons(db, protocol.id) == ["personnel"]


def test_exception_needs_tenant_and_template(db, org):
    protocol = make_protocol(db, org.tenant.id, org.template.id, "B-4", date(2026, 4, 1), status="durchgeführt")
    _fine_list(db, protocol)
    org.template.sensitive_content_internal = True
    db.flush()
    protocol_classification.apply_at_close(db, protocol)
    assert protocol.classification_min == 2  # Organisation erlaubt es nicht
    protocol.classification_min = 0
    org.tenant.classification_sensitive_internal_allowed = True
    db.flush()
    protocol_classification.apply_at_close(db, protocol)
    assert protocol.classification_min == 1 and protocol.classification_content == 2


def test_legacy_protocol_keeps_internal_and_shows_as_deviation(db, org):
    protocol = make_protocol(db, org.tenant.id, org.template.id, "L-1", date(2025, 1, 1), status="durchgeführt")
    protocol.classification_auto = False
    _fine_list(db, protocol)
    protocol_classification.apply_at_close(db, protocol)
    protocol.status = "abgeschlossen"
    db.flush()
    assert protocol.classification_min == 0 and protocol.classification_content == 2
    rows = routes.get_classification_deviations(db=db, user=org.users["admin"])
    assert [(row.protocol_number, row.cause) for row in rows] == [("L-1", "legacy")]
    with pytest.raises(HTTPException) as exc:
        routes.get_classification_deviations(db=db, user=org.users["leser"])
    assert exc.value.status_code == 403


def _put(db, user, protocol, level, reason=None):
    return routes.put_protocol_classification(
        protocol_id=protocol.public_id, payload=ProtocolClassificationUpdate(classification=level, reason=reason), db=db, user=user,
    )


def test_raise_lower_and_guards(db, org):
    protocol = make_protocol(db, org.tenant.id, org.template.id, "C-1", date(2026, 5, 1), status="vorbereitet")
    admin = org.users["admin"]
    assert _put(db, admin, protocol, 2).level == 2
    # Herabstufen: Begründung Pflicht
    with pytest.raises(HTTPException) as exc:
        _put(db, admin, protocol, 1)
    assert exc.value.status_code == 422 and exc.value.detail["code"] == "classification_reason_required"
    # Herabstufen: frische Bestätigung (Step-up) Pflicht
    stale = dataclasses.replace(admin, auth_time=datetime.now(UTC) - timedelta(hours=2))
    with pytest.raises(HTTPException) as exc:
        _put(db, stale, protocol, 1, "Versehen")
    assert exc.value.detail["code"] == "step_up_required"
    assert _put(db, admin, protocol, 1, "Keine Bussen mehr").level == 1
    audit = db.execute(text("SELECT action, details_json FROM audit_log WHERE entity_id = :id AND action LIKE 'protocol.classification%' ORDER BY id"),
                       {"id": protocol.id}).all()
    assert [row.action for row in audit] == ["protocol.classification_raised", "protocol.classification_lowered"]
    assert audit[1].details_json["reason"] == "Keine Bussen mehr"
    # Schreiber ohne Kreis: nicht über die eigene Clearance hochstufen (keine Selbstaussperrung)
    with pytest.raises(HTTPException) as exc:
        _put(db, org.users["schreiber"], protocol, 2)
    assert exc.value.status_code == 403
    # Öffentlich ist am Protokoll nicht wählbar (veröffentlichen folgt mit K4/K9)
    with pytest.raises(HTTPException) as exc:
        _put(db, admin, protocol, 0, "öffentlich")
    assert exc.value.status_code == 422


def test_lowering_needs_mfa_session(db, org):
    protocol = org.protocols["kreis_entwurf"]
    with pytest.raises(HTTPException) as exc:
        _put(db, org.users["admin_ohne_mfa"], protocol, 1, "Grund")
    assert exc.value.status_code == 404  # liest das vertrauliche Protokoll gar nicht


def test_final_protocol_keeps_level(db, org):
    with pytest.raises(HTTPException) as exc:
        _put(db, org.users["admin"], org.protocols["intern_final"], 2)
    assert exc.value.detail["code"] == "classification_protocol_final"


def test_foreign_tenant_protocol_is_404(db, org):
    other = make_tenant(db, "Fremde K3-Organisation")
    foreign = make_protocol(db, other.id, make_template(db, other.id, "Fremd").id, "F-1", date(2026, 1, 1), status="vorbereitet")
    with pytest.raises(HTTPException) as exc:
        routes.get_protocol_classification(protocol_id=foreign.public_id, db=db, user=org.users["admin"])
    assert exc.value.status_code == 404


def test_pdf_rules():
    member = make_current_user(1, permissions=READ, max_classification=1)
    options = {"access": ["photos", "files"], "access_version": 3}
    assert not may_read_final_protocol_pdf(member, options)
    assert may_read_final_protocol_pdf(member, options, circle_member=True)
    # Kontaktdaten gehören nicht zum Protokoll: auch der Kreis öffnet sie nicht
    assert not may_read_final_protocol_pdf(member, {"access": ["contacts"], "access_version": 3}, circle_member=True)
    assert document_level({"finance"}, protocol_level=None) == 2
    assert document_level({"finance"}, protocol_level=1) == 1
    assert document_level({"contacts"}, protocol_level=1) == 2
    assert document_level(set(), protocol_level=2) == 2
    assert level_missing(member, 2) == "classification"
    kassier = dataclasses.replace(make_current_user(1, permissions=READ, max_classification=2), mfa_verified=False)
    assert level_missing(kassier, 2) == "classification_mfa"
    assert level_missing(dataclasses.replace(kassier, mfa_verified=True), 2) is None


def test_carry_over_needs_same_circle_and_level(db, org):
    from app.services.protocol_service import ProtocolService

    service = ProtocolService()
    source = org.protocols["kreis_vertraulich"]
    element = make_protocol_element(db, source.id, sort_index=95)
    block = make_protocol_element_block(db, element.id, {}, element_type_code="todo")
    todo_id = make_protocol_todo(db, block.id, "Offen").id

    def new(number, level, circle_id):
        row = make_protocol(db, org.tenant.id, org.template.id, number, date(2026, 6, 1), status="geplant")
        row.classification = level
        row.reading_circle_id = circle_id
        db.flush()
        return row

    assert service._carry_over_filter(db, new("N-1", 2, org.circle.id), lambda _id: True)(todo_id)
    # tiefere Stufe bzw. anderer Kreis: nicht übernehmen
    assert not service._carry_over_filter(db, new("N-2", 1, org.circle.id), lambda _id: True)(todo_id)
    assert not service._carry_over_filter(db, new("N-3", 2, None), lambda _id: True)(todo_id)
    # die Sicht der anlegenden Person gilt weiterhin
    assert not service._carry_over_filter(db, new("N-4", 2, org.circle.id), lambda _id: False)(todo_id)


def test_upcoming_sessions_neutral_outside_level(db, org):
    reader = org.users["admin_ohne_mfa"]
    upcoming = make_protocol(db, org.tenant.id, org.template.id, "U-1", date(2099, 1, 1), status="vorbereitet")
    upcoming.classification = 2
    db.flush()
    sessions = protocol_routes.get_upcoming_sessions(db=db, user=reader)
    mine = [session for session in sessions if session.slot is not None and session.slot.date == date(2099, 1, 1)]
    assert mine and all(session.protocol is None for session in mine)
    full = protocol_routes.get_upcoming_sessions(db=db, user=org.users["admin"])
    assert any(session.protocol is not None and session.protocol.protocol_number == "U-1" for session in full)


def test_open_agenda_items_of_circle_template_hidden_outside(db, org):
    org.template.default_reading_circle_id = org.circle.id
    db.flush()
    restricted_scope = ProtocolReadScope(tenant_id=org.tenant.id, mode="assigned", max_level=1, circle_level=1)
    assert not access._open_agenda_template_allows(db, org.users["leser"], restricted_scope, org.template.id)
    member_scope = dataclasses.replace(restricted_scope, circle_ids=frozenset({org.circle.id}))
    assert access._open_agenda_template_allows(db, org.users["leser"], member_scope, org.template.id)


def test_migration_function_matches_service_constants(db):
    source = db.scalar(text("SELECT prosrc FROM pg_proc WHERE proname = 'hocx_protocol_content_reasons'"))
    for code in protocol_classification.CONTENT_ELEMENT_TYPES:
        assert f"'{code}'" in source
    for reason in protocol_classification.REASONS:
        assert f"'{reason}'" in source
    assert db.get(Tenant, -1) is None  # Funktion liefert für unbekannte Protokolle nichts
    assert db.scalar(text("SELECT public.hocx_protocol_content_reasons(-1)")) is None


def _chart(db, protocol, chart_type, sort_index=95):
    element = make_protocol_element(db, protocol.id, sort_index=sort_index)
    make_protocol_element_block(db, element.id, {"chart_type": chart_type}, element_type_code="chart")


def test_finance_chart_raises_to_internal_at_close(db, org):
    # Finanz-Diagramm (FD, 1.18) im Protokoll -> Mindeststufe «intern» beim Abschluss.
    protocol = make_protocol(db, org.tenant.id, org.template.id, "FD-1", date(2026, 4, 1), status="durchgeführt")
    _chart(db, protocol, "finance_account_balance")
    assert protocol_classification.finance_chart_level(db, protocol.id) == 1
    protocol_classification.apply_at_close(db, protocol)
    assert protocol.classification_min == 1


def test_non_finance_chart_does_not_raise(db, org):
    protocol = make_protocol(db, org.tenant.id, org.template.id, "FD-2", date(2026, 4, 1), status="durchgeführt")
    _chart(db, protocol, "attendance_over_time")
    assert protocol_classification.finance_chart_level(db, protocol.id) == 0
    protocol_classification.apply_at_close(db, protocol)
    assert int(protocol.classification_min or 0) == 0


def test_finance_by_month_chart_also_raises(db, org):
    protocol = make_protocol(db, org.tenant.id, org.template.id, "FD-3", date(2026, 4, 1), status="durchgeführt")
    _chart(db, protocol, "finance_by_month")
    assert protocol_classification.finance_chart_level(db, protocol.id) == 1
