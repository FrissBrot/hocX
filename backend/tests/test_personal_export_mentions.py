"""Datenauskunft je Person: Erwähnungen in Protokolltexten berücksichtigen Leserechte und schützen
Daten Dritter (DSG Art. 25/26, DSGVO Art. 15 Abs. 4).

Selbstbedienung (/users/me): nur abgeschlossene Protokolle, die die Person lesen darf. Formelle
Auskunft (participants.export): alle Protokolle des Mandanten, je Fundstelle nur der Satz, Namen
anderer Personen geschwärzt, auditiert ohne Inhalt."""
from __future__ import annotations

import secrets
from datetime import date

import pytest
from fastapi import HTTPException
from sqlalchemy import text as sql

from app.api.routes.participants import export_participant_personal_data
from app.api.routes.users import export_my_personal_data
from app.schemas.data_export import ProtectedExportRequest
from app.services.data_export import personal
from tests.factories import (
    make_app_user,
    make_current_user,
    make_protocol,
    make_protocol_element,
    make_protocol_element_block,
    make_protocol_text,
    make_template,
    make_tenant,
)


def _text(db, tenant_id: int, template_id: int, number: str, status: str, content: str, day: int):
    protocol = make_protocol(db, tenant_id, template_id, protocol_number=number, protocol_date=date(2026, 3, day), status=status)
    element = make_protocol_element(db, protocol.id)
    element.element_title_snapshot = "Antrag von Bruno Dritter"
    block = make_protocol_element_block(db, element.id, configuration_snapshot_json={}, element_type_code="text")
    make_protocol_text(db, block.id, content=content)
    return protocol


def _setup(db):
    tenant = make_tenant(db, "Erwaehnung")
    anna = make_app_user(db, email="anna-erw@example.com", first_name="Anna", last_name="Erwaehnt", tenant_id=tenant.id)
    make_app_user(db, email="bruno-erw@example.com", first_name="Bruno", last_name="Dritter", tenant_id=tenant.id)
    template = make_template(db, tenant.id)
    _text(db, tenant.id, template.id, "F-1", "abgeschlossen",
          "Einleitung ohne Namen. Anna Erwaehnt leitet die Sitzung mit Bruno Dritter. Bruno erklärt den Rest.", 1)
    _text(db, tenant.id, template.id, "E-1", "durchgeführt", "Entwurf: Anna Erwaehnt und Dritter streiten.", 2)
    _text(db, tenant.id, template.id, "E-2", "geplant", "Geplant: Anna Erwaehnt bringt Kuchen.", 3)
    other = make_tenant(db, "Fremd-Erwaehnung")
    other_template = make_template(db, other.id)
    _text(db, other.id, other_template.id, "X-1", "abgeschlossen", "Anna Erwaehnt im fremden Verein.", 4)
    db.flush()
    return tenant, anna


def _password():
    return ProtectedExportRequest(password=secrets.token_urlsafe(16))


def test_self_service_sees_only_completed_readable_protocols(db):
    tenant, anna = _setup(db)
    # auch ein Konto, das Entwürfe lesen darf, bekommt in der Selbstbedienung keine Entwürfe
    for role in ("reader", "admin"):
        access = personal.self_service_access(db, make_current_user(tenant.id, role=role, user_id=anna.id))
        rows = personal.collect(db, anna, mentions=access)["mentions"]
        assert [row["protocol"] for row in rows] == ["F-1"], role
        assert rows[0]["excerpt"] == "Anna Erwaehnt leitet die Sitzung mit [geschwärzt]."


def test_self_service_without_read_right_or_assignment_finds_nothing(db):
    tenant, anna = _setup(db)
    no_read = personal.self_service_access(db, make_current_user(tenant.id, user_id=anna.id, permissions=frozenset()))
    assert no_read.readable is False
    assert personal.collect(db, anna, mentions=no_read)["mentions"] == []
    # eingeschränkter Leser ohne zugeordnete Protokolle
    restricted = personal.MentionAccess(formal=False, protocol_ids=frozenset())
    assert personal.collect(db, anna, mentions=restricted)["mentions"] == []
    # ohne Angabe, wer auslöst, wird nichts durchsucht
    assert personal.collect(db, anna)["mentions"] == []


def test_formal_request_covers_drafts_but_only_sentences_with_third_parties_redacted(db):
    _tenant, anna = _setup(db)

    rows = personal.collect(db, anna, mentions=personal.FORMAL_REQUEST)["mentions"]

    assert [(row["protocol"], row["status"], row["position"]) for row in rows] == [
        ("F-1", "abgeschlossen", 2), ("E-1", "durchgeführt", 1), ("E-2", "geplant", 1),
    ]
    excerpts = [row["excerpt"] for row in rows]
    assert excerpts[0] == "Anna Erwaehnt leitet die Sitzung mit [geschwärzt]."
    assert excerpts[1] == "Entwurf: Anna Erwaehnt und [geschwärzt] streiten."
    assert {row["element"] for row in rows} == {"Antrag von [geschwärzt]"}
    joined = " ".join(excerpts)
    # andere Sätze desselben Absatzes und Namen Dritter fehlen, fremder Mandant fehlt
    assert "Einleitung" not in joined and "Rest" not in joined
    assert "Bruno" not in joined and "Dritter" not in joined and "fremden" not in joined


def test_long_sentence_is_cut_to_a_window_at_word_boundaries():
    own = personal._name_regex({"Anna Erwaehnt"})
    sentence = "Bruno Dritter " * 40 + "und Anna Erwaehnt " + "sowie Bruno Dritter " * 40
    shortened = personal._shorten(sentence, own.search(sentence))
    assert len(shortened) <= personal._MAX_SENTENCE and "Anna Erwaehnt" in shortened
    redacted = personal._redact(shortened, own, personal._name_regex({"Bruno", "Dritter", "Bruno Dritter"}))
    assert "Bruno" not in redacted and "Dritter" not in redacted and "runo" not in redacted


def test_routes_separate_self_service_and_formal_request_and_audit_without_content(db):
    tenant, anna = _setup(db)
    admin = make_app_user(db, email="erw-admin@example.com", tenant_id=tenant.id, role_code="admin")

    export_my_personal_data(_password(), db, make_current_user(tenant.id, role="reader", user_id=anna.id))
    export_participant_personal_data(anna.public_id, _password(), db, make_current_user(tenant.id, role="admin", user_id=admin.id))

    logged = db.execute(sql(
        "SELECT actor_user_id, details_json FROM audit_log WHERE action = 'personal_data.exported' AND entity_id = :id ORDER BY id"
    ), {"id": anna.id}).all()
    assert [(row.actor_user_id, row.details_json) for row in logged] == [
        (anna.id, {"self": True, "kind": "self_service", "mentions": 1, "contact_included": True}),
        # Formelle Auskunft: Kontaktdaten nur mit participants.contact_details und MFA-Nachweis (1.17, Admin hat beides)
        (admin.id, {"self": False, "kind": "formal_request", "mentions": 3, "contact_included": True}),
    ]


def test_formal_request_for_a_person_of_another_tenant_is_refused(db):
    tenant, anna = _setup(db)
    other = make_tenant(db, "Fremd-Admin")
    other_admin = make_current_user(other.id, role="admin")

    with pytest.raises(HTTPException) as route:
        export_participant_personal_data(anna.public_id, _password(), db, other_admin)
    assert route.value.status_code == 404
    with pytest.raises(HTTPException) as service:
        personal.respond(db, anna, password=secrets.token_urlsafe(16), actor=other_admin, self_export=False)
    assert service.value.status_code == 404
    # Selbstbedienung nur für das eigene Konto
    with pytest.raises(HTTPException):
        personal.respond(db, anna, password=secrets.token_urlsafe(16), actor=make_current_user(tenant.id, role="admin", user_id=anna.id + 999),
                         self_export=True)


def test_self_service_of_a_restricted_reader_uses_only_assigned_completed_protocols(db):
    from app.models.entities import UserProtocolAccess

    tenant, anna = _setup(db)
    template = make_template(db, tenant.id)
    assigned_final = _text(db, tenant.id, template.id, "R-1", "abgeschlossen", "Anna Erwaehnt zugeordnet.", 10)
    assigned_draft = _text(db, tenant.id, template.id, "R-2", "durchgeführt", "Anna Erwaehnt zugeordneter Entwurf.", 11)
    for protocol in (assigned_final, assigned_draft):
        db.add(UserProtocolAccess(user_id=anna.id, protocol_id=protocol.id, tenant_id=tenant.id))
    db.flush()

    access = personal.self_service_access(db, make_current_user(tenant.id, role="reader", user_id=anna.id))

    # Seit 1.15 (Lesekreise) als feste Liste der lesbaren abgeschlossenen Protokolle
    assert access.protocol_ids == frozenset({assigned_final.id})
    assert [row["protocol"] for row in personal.collect(db, anna, mentions=access)["mentions"]] == ["R-1"]


def test_redaction_covers_name_variants_and_email_addresses():
    own = personal._name_regex({"Anna Erwaehnt"})
    others = personal._name_regex(personal._name_variants("Bruno", "von Allmen-Huber", None))
    sentence = "Anna Erwaehnt unterstützt Brunos Antrag, _Allmen_ und Huber (bruno@example.org) auch."
    redacted = personal._redact(sentence, own, others)
    assert redacted == "Anna Erwaehnt unterstützt [geschwärzt] Antrag, _[geschwärzt]_ und [geschwärzt] ([geschwärzt]) auch."


def test_display_name_shared_with_another_person_is_not_searched_alone(db):
    tenant = make_tenant(db, "Mehrdeutig")
    anna = make_app_user(db, email="max-a@example.com", first_name="Anna", last_name="Erwaehnt", tenant_id=tenant.id)
    anna.display_name = "Max"
    make_app_user(db, email="max-b@example.com", first_name="Max", last_name="Fremd", tenant_id=tenant.id)
    template = make_template(db, tenant.id)
    _text(db, tenant.id, template.id, "M-1", "abgeschlossen", "Max Fremd hat Schulden. Anna Erwaehnt zahlt.", 5)
    db.flush()

    rows = personal.collect(db, anna, mentions=personal.FORMAL_REQUEST)["mentions"]

    assert [row["excerpt"] for row in rows] == ["Anna Erwaehnt zahlt."]


def test_own_export_through_the_participant_route_is_self_service(db):
    tenant, _anna = _setup(db)
    admin = make_app_user(db, email="erw-self-admin@example.com", first_name="Anna", last_name="Erwaehnt", tenant_id=tenant.id,
                          role_code="admin")

    export_participant_personal_data(admin.public_id, _password(), db, make_current_user(tenant.id, role="admin", user_id=admin.id))

    details = db.execute(sql(
        "SELECT details_json FROM audit_log WHERE action = 'personal_data.exported' AND entity_id = :id"
    ), {"id": admin.id}).scalar_one()
    assert details["kind"] == "self_service" and details["self"] is True
