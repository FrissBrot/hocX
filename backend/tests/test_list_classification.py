"""Klassifizierung der Listen (hocX 1.18, P5; Migration 1540, ``services/list_classification.py``).

Je Leseweg eine Prüfung: ``/lists`` (Übersicht, Einträge, Einzelzugriff), Profil/Personen-Block
(``visible_lists``), globale Suche, KI-Assistent (Quelle und Rolle ``hocx_assistant``), Connector und
Abgabebox (DB-Rollen), Document Studio (Auswahl, Baustein, Datenmarke), Statistik, Tabellen-
Momentaufnahmen. Dazu Sperren je Quelle, Ändern (Heben/Senken), Mindeststufe offener und
abgeschlossener Protokolle, Export/Import und der Hinweis «Prüfen, ob vertraulich».
"""
from __future__ import annotations

import dataclasses
from datetime import UTC, date, datetime
from types import SimpleNamespace

import pytest
from fastapi import HTTPException
from sqlalchemy import select, text
from sqlalchemy.exc import DBAPIError

from app.api.routes import lists as list_routes
from app.api.routes import search as search_routes
from app.api.routes import table_snapshots as snapshot_routes
from app.claude_access.sources import lists as assistant_lists
from app.core.permissions import P
from app.documents import permissions as document_permissions
from app.documents.context import DocumentNotFoundError
from app.documents.providers import lists as document_lists
from app.models import Protocol
from app.schemas.list_definition import ListClassificationChange, ListDefinitionCreate, ListDefinitionUpdate
from app.services import content_access, list_classification, list_profile_service, protocol_classification, statistics_common
from app.services import people_block_service  # noqa: F401 - registriert den Session-Hook (wie die Protokoll-Routen)
from app.services.content_access import Clearance
from tests.factories import (
    make_current_user,
    make_event,
    make_list_definition,
    make_list_entry,
    make_protocol,
    make_protocol_element,
    make_protocol_element_block,
    make_template,
    make_tenant,
)
from app.core.swiss_date import swiss_today

INTERNAL, CONFIDENTIAL = content_access.INTERNAL, content_access.CONFIDENTIAL


def _code(call) -> tuple[int, str]:
    with pytest.raises(HTTPException) as exc_info:
        call()
    detail = exc_info.value.detail
    return exc_info.value.status_code, (detail.get("code") if isinstance(detail, dict) else str(detail))


@pytest.fixture
def org(db):
    tenant = make_tenant(db, "Listen P5")
    internal = make_list_definition(db, tenant.id, "Material", second_title="Anzahl", second_type="number")
    hidden_list = make_list_definition(db, tenant.id, "Disziplinarfälle", second_title="Notiz")
    hidden_list.classification = CONFIDENTIAL
    hidden_list.responsible_column_id = None
    db.flush()
    make_list_entry(db, internal.id, 10, values={"k1": {"text_value": "Zelt"}})
    make_list_entry(db, hidden_list.id, 10, values={"k1": {"text_value": "Fall A"}})
    writer = make_current_user(tenant.id, "writer")  # Rolle bis «intern»
    admin = make_current_user(tenant.id, "admin")  # bis «vertraulich», MFA-Sitzung
    admin_no_mfa = dataclasses.replace(admin, mfa_verified=False)
    db.flush()
    return SimpleNamespace(tenant=tenant, internal=internal, hidden_list=hidden_list, writer=writer, admin=admin, admin_no_mfa=admin_no_mfa)


# ── Eine Regel ────────────────────────────────────────────────────────────────────────────────


def test_visibility_follows_app_clearance(org):
    assert list_classification.can_see(org.admin, org.hidden_list)
    assert not list_classification.can_see(org.writer, org.hidden_list)
    # Rolle reicht, Sitzung ohne zweiten Faktor: höchstens «intern»
    assert not list_classification.can_see(org.admin_no_mfa, org.hidden_list)
    assert list_classification.can_see(org.writer, org.internal)


# ── /lists ────────────────────────────────────────────────────────────────────────────────────


def test_lists_routes_hide_confidential_without_clearance(db, org):
    names = {item.name for item in list_routes.list_definitions(db=db, user=org.writer)}
    assert "Material" in names and "Disziplinarfälle" not in names
    assert str(org.hidden_list.public_id) not in list_routes.list_all_entries(db=db, user=org.writer)
    # Einzelzugriff: dieselbe Antwort wie eine unbekannte Liste (kein Orakel)
    assert _code(lambda: list_routes.list_entries(org.hidden_list.public_id, db=db, user=org.writer))[0] == 404
    assert _code(lambda: list_routes.list_entries(org.hidden_list.public_id, db=db, user=org.admin_no_mfa))[0] == 404
    # Mit Stufe und MFA sichtbar, samt Stufe in der Antwort
    rows = {item.name: item for item in list_routes.list_definitions(db=db, user=org.admin)}
    assert rows["Disziplinarfälle"].classification == CONFIDENTIAL and rows["Material"].classification == INTERNAL
    assert len(list_routes.list_entries(org.hidden_list.public_id, db=db, user=org.admin)) == 1


def test_create_confidential_only_within_own_clearance_and_without_responsible(db, org):
    payload = ListDefinitionCreate(name="Gesundheit", classification=2, columns=[{"title": "Name", "value_type": "participant"}])
    assert _code(lambda: list_routes.create_definition(payload, db=db, user=org.writer))[0] == 403
    created = list_routes.create_definition(payload, db=db, user=org.admin)
    assert created.classification == CONFIDENTIAL and created.responsible_column_id is None


# ── Ändern ────────────────────────────────────────────────────────────────────────────────────


def test_raise_and_lower_rules_with_audit(db, org):
    change = ListClassificationChange(classification=2)
    # Über der eigenen Stufe: nein
    assert _code(lambda: list_routes.put_list_classification(org.internal.public_id, change, db=db, user=org.writer)) == (403, "classification_above_clearance")
    # Gebunden als Verantwortlichen-Quelle: 409 mit Bindungen
    with pytest.raises(HTTPException) as exc_info:
        list_routes.put_list_classification(make_list_definition(db, org.tenant.id, "Ämtli", second_type="participants").public_id, change, db=db, user=org.admin)
    assert exc_info.value.status_code == 409 and exc_info.value.detail["code"] == "list_classification_bound"
    assert exc_info.value.detail["bindings"][0]["kind"] == "responsible_column"

    raised = list_routes.put_list_classification(org.internal.public_id, change, db=db, user=org.admin)
    assert raised.classification == CONFIDENTIAL
    # Senken: settings.manage, Begründung, MFA
    lower = ListClassificationChange(classification=1, reason="Fehlgriff")
    editor = make_current_user(org.tenant.id, permissions=frozenset({P.MEETINGS_EDIT}), max_classification=2)
    assert _code(lambda: list_routes.put_list_classification(org.internal.public_id, lower, db=db, user=editor))[0] == 403
    no_reason = ListClassificationChange(classification=1)
    assert _code(lambda: list_routes.put_list_classification(org.internal.public_id, no_reason, db=db, user=org.admin)) == (422, "classification_reason_required")
    lowered = list_routes.put_list_classification(org.internal.public_id, lower, db=db, user=org.admin)
    assert lowered.classification == INTERNAL
    entries = db.execute(text(
        "SELECT details_json FROM audit_log WHERE action = :a AND entity_type = 'list_definition' AND entity_id = :e ORDER BY id"
    ), {"a": list_classification.AUDIT_ACTION, "e": org.internal.id}).scalars().all()
    assert [(row["from"], row["to"]) for row in entries] == [(1, 2), (2, 1)]
    assert entries[-1]["reason"] == "Fehlgriff"


# ── Quellen ───────────────────────────────────────────────────────────────────────────────────


def test_sources_are_locked_for_confidential_lists(db, org):
    from app.services import circle_source_service, submission_service
    from app.services.element_definition_service import ElementDefinitionService

    hidden_list = make_list_definition(db, org.tenant.id, "Gesundheit", second_title="Person", second_type="participant")
    hidden_list.classification = CONFIDENTIAL
    hidden_list.responsible_column_id = None
    db.flush()
    # Verantwortlichen-Spalte
    assert _code(lambda: list_routes.patch_definition(
        hidden_list.public_id, ListDefinitionUpdate(responsible_column_id="k2"), db=db, user=org.admin,
    )) == (409, "list_confidential_source")
    # Abgabe-Quelle
    assert _code(lambda: submission_service.SubmissionService()._resolve_list_definition_tenant(
        db, hidden_list.public_id, tenant_id=org.tenant.id,
    )) == (409, "list_confidential_source")
    # Kreisnamen aus der Bezeichnung (Kreis je Eintrag)
    assert _code(lambda: circle_source_service.create_set(db, org.admin, list_id=hidden_list.public_id, label_column="k1", person_column="k2")) == (
        409, "list_confidential_source",
    )
    # Matrix-Quelle
    blocks = [{"configuration_json": {"auto_source": {"list_id": hidden_list.id}}}]
    assert _code(lambda: ElementDefinitionService()._validate_linked_lists(db, blocks, tenant_id=org.tenant.id, list_max_level=CONFIDENTIAL)) == (
        409, "list_confidential_source",
    )
    # Listen-Block in einer Vorlage: ohne Stufe wie unbekannt
    with pytest.raises(ValueError):
        ElementDefinitionService()._validate_linked_lists(db, [{"configuration_json": {"linked_list_id": hidden_list.id}}],
                                                          tenant_id=org.tenant.id, list_max_level=INTERNAL)


def test_todo_groups_skip_circles_from_confidential_lists(db, org):
    from app.models import Circle
    from app.models.entities import CircleSource
    from app.services import todo_assign_groups

    source = CircleSource(tenant_id=org.tenant.id, kind="list_column", list_definition_id=org.hidden_list.id, person_column_id=org.hidden_list.columns[0].id)
    db.add(source)
    db.flush()
    db.add(Circle(tenant_id=org.tenant.id, name="Kreis aus Geheimliste", source_id=source.id))
    db.flush()
    editor = make_current_user(org.tenant.id, permissions=frozenset({P.MEETINGS_EDIT}))
    names = {group.name for group in todo_assign_groups.list_groups(db, editor)}
    assert "Kreis aus Geheimliste" not in names


# ── Lesewege ──────────────────────────────────────────────────────────────────────────────────


def test_profile_lists_follow_the_level(db, org):
    org.hidden_list.show_in_profile = True
    org.internal.show_in_profile = True
    db.flush()
    names = lambda user: {d.name for d in list_profile_service.visible_lists(db, user, own=False)}  # noqa: E731
    assert names(org.writer) == {"Material"}
    assert names(org.admin_no_mfa) == {"Material"}
    assert names(org.admin) == {"Material", "Disziplinarfälle"}
    # Eigene Zuweisungen sieht die Person immer (wie in der Auskunft)
    assert "Disziplinarfälle" in {d.name for d in list_profile_service.visible_lists(db, org.writer, own=True)}


def test_global_search(db, org):
    def found(user):
        return {row.name for row in search_routes.search_lists(db, org.tenant.id, "i", max_level=list_classification.max_level(user))}

    assert "Disziplinarfälle" not in found(org.writer) and "Material" in found(org.writer)
    assert "Disziplinarfälle" in found(org.admin)


def test_assistant_source_sees_confidential_only_when_confirmed(db, org):
    def ctx(level):
        return SimpleNamespace(tenant_id=org.tenant.id, clearance=Clearance(tenant_id=org.tenant.id, user_id=1, channel="assistant", max_level=level))

    names = {row.name for row in assistant_lists.search(db, ctx(INTERNAL), None, offset=0, limit=50)}
    assert "Disziplinarfälle" not in names and "Material" in names
    from app.claude_access.policy import NotFound

    with pytest.raises(NotFound):
        assistant_lists.get(db, ctx(INTERNAL), org.hidden_list.public_id, offset=0, limit=10)
    # Bestätigte Frage («vertraulich»)
    assert assistant_lists.get(db, ctx(CONFIDENTIAL), org.hidden_list.public_id, offset=0, limit=10).entry_count == 1


def test_document_studio_list_block(db, org):
    used: list[str] = []
    ctx = SimpleNamespace(
        user=org.writer, note_missing=lambda tag: None, note_used=used.append, tenant_id=org.tenant.id,
        require_entity=lambda model, ref: org.hidden_list,
    )
    spec = SimpleNamespace(title=None)
    params = SimpleNamespace(list_id=org.hidden_list.public_id)
    with pytest.raises(DocumentNotFoundError):
        document_lists.provide(ctx, spec, params)
    assert "confidential_list" not in used
    # Mit Stufe: Datenmarke, das Dokument wird «vertraulich»
    ctx.user = org.admin
    try:
        document_lists.provide(ctx, spec, params)
    except Exception:  # noqa: BLE001 - der Rest des Bausteins braucht einen vollen BuildContext
        pass
    assert "confidential_list" in used
    assert document_permissions.document_level({"confidential_list"}, protocol_level=None) == CONFIDENTIAL
    assert document_permissions.document_level({"lists", "confidential_list"}, protocol_level=INTERNAL) == CONFIDENTIAL


def test_document_sources_list_picker(db, org):
    from app.api.routes import documents as document_routes

    assert not document_routes._list_visible(org.writer, org.hidden_list)
    assert document_routes._list_visible(org.admin, org.hidden_list)


def test_statistics_ignore_confidential_group_lists(db, org):
    org.hidden_list.is_group_source = True
    db.flush()
    make_event(db, org.tenant.id, "Fall A", event_date=swiss_today(), event_category_id=2).tag = "Fall A"
    db.flush()
    rows = statistics_common.fetch_group_session_rows(db, org.tenant.id)
    assert "Fall A" not in {row.group_name for row in rows}


def test_table_snapshot_rows_hide_confidential_lists(db, org):
    rows = [{"id": org.internal.id, "name": "Material"}, {"id": org.hidden_list.id, "name": "Disziplinarfälle"},
            {"id": 999999, "name": "Früher vertraulich", "classification": 2}]
    visible = snapshot_routes._visible_snapshot_rows(db, org.writer, 0, 2025, "list_definition", rows)
    assert [row["name"] for row in visible] == ["Material"]
    assert len(snapshot_routes._visible_snapshot_rows(db, org.admin, 0, 2025, "list_definition", rows)) == 3


# ── Datenbank: Connector, Assistent, Abgabebox ────────────────────────────────────────────────


def _probe(db, tenant_id: int, ids: tuple[int, int], *, setup: list[str], level: str | None = None) -> dict[str, set[int]]:
    connection = db.connection()
    connection.execute(text("SAVEPOINT p5_probe"))
    try:
        for statement in setup[:1]:
            connection.execute(text(statement))
        connection.execute(text("SELECT set_config('app.tenant_id', :tenant, true)"), {"tenant": str(tenant_id)})
        if level is not None:
            connection.execute(text("SELECT set_config('hocx.assistant_level', :level, true)"), {"level": level})
        for statement in setup[1:]:
            connection.execute(text(statement))
        params = {"a": ids[0], "b": ids[1]}
        return {
            "definition": set(connection.execute(text("SELECT id FROM public.list_definition WHERE id IN (:a, :b)"), params).scalars()),
            "entry": set(connection.execute(text("SELECT list_definition_id FROM public.list_entry WHERE list_definition_id IN (:a, :b)"), params).scalars()),
            "column": set(connection.execute(text("SELECT list_definition_id FROM public.list_column WHERE list_definition_id IN (:a, :b)"), params).scalars()),
        }
    except DBAPIError as exc:  # pragma: no cover - Fehlerdiagnose
        raise AssertionError(str(exc.orig)) from exc
    finally:
        connection.execute(text("ROLLBACK TO SAVEPOINT p5_probe"))


@pytest.mark.owner_setup(reason="wechselt per SET SESSION AUTHORIZATION auf die Laufzeitrolle hocx_connector")
def test_connector_role_never_sees_confidential_lists(db, org):
    ids = (org.internal.id, org.hidden_list.id)
    seen = _probe(db, org.tenant.id, ids, setup=["SET LOCAL SESSION AUTHORIZATION hocx_connector"])
    assert seen == {"definition": {org.internal.id}, "entry": {org.internal.id}, "column": {org.internal.id}}


@pytest.mark.owner_setup(reason="wechselt per SET SESSION AUTHORIZATION auf hocx_app und von dort per SET ROLE auf hocx_assistant")
def test_assistant_role_sees_confidential_lists_only_when_confirmed(db, org):
    ids = (org.internal.id, org.hidden_list.id)
    setup = ["SET LOCAL SESSION AUTHORIZATION hocx_app", "SET LOCAL ROLE hocx_assistant"]
    assert _probe(db, org.tenant.id, ids, setup=setup)["definition"] == {org.internal.id}
    assert _probe(db, org.tenant.id, ids, setup=setup, level="3")["entry"] == {org.internal.id}
    assert _probe(db, org.tenant.id, ids, setup=setup, level="2")["definition"] == {org.internal.id, org.hidden_list.id}


@pytest.mark.parametrize("role", ["hocx_abgabebox", "hocx_connector", "hocx_assistant"])
@pytest.mark.parametrize("table", ["list_definition", "list_entry", "list_column", "list_assignment"])
def test_restrictive_policy_per_runtime_role(db, role, table):
    row = db.execute(text(
        "SELECT cmd, qual FROM pg_policies WHERE schemaname = 'public' AND tablename = :table "
        "AND permissive = 'RESTRICTIVE' AND :role = ANY(roles) AND policyname LIKE '%classification%'"
    ), {"role": role, "table": table}).first()
    assert row is not None and row.cmd == "SELECT"
    assert "classification" in row.qual
    assert ("hocx_assistant_max_level" in row.qual) if role == "hocx_assistant" else ("<= 1" in row.qual)


# ── Protokolle ────────────────────────────────────────────────────────────────────────────────


def _protocol_with_list_block(db, org, definition, *, people: bool = False):
    template = make_template(db, org.tenant.id, "Sitzung P5")
    protocol = make_protocol(db, org.tenant.id, template.id, protocol_number=f"P5-{definition.id}-{int(people)}", protocol_date=date(2026, 12, 1))
    element = make_protocol_element(db, protocol.id)
    config = ({"people_block": True, "people_columns": [f"list:{definition.public_id}"]} if people
              else {"linked_list_id": definition.id})
    make_protocol_element_block(db, element.id, config)
    db.commit()
    return db.get(Protocol, protocol.id)


def _level(db, protocol_id: int) -> int:
    row = db.execute(select(Protocol.classification, Protocol.classification_min).where(Protocol.id == protocol_id)).one()
    return content_access.effective_level(row.classification, row.classification_min)


def test_open_protocol_with_confidential_list_block_is_confidential_at_once(db, org):
    protocol = _protocol_with_list_block(db, org, org.hidden_list)
    assert _level(db, protocol.id) == CONFIDENTIAL
    info = protocol_classification.info(db, org.admin, protocol)
    assert "confidential_list" in info.reasons
    # Personen-Block mit Spalte aus der vertraulichen Liste ebenso
    assert _level(db, _protocol_with_list_block(db, org, org.hidden_list, people=True).id) == CONFIDENTIAL


def test_raising_a_list_raises_open_protocols_and_lowering_restores(db, org):
    protocol = _protocol_with_list_block(db, org, org.internal)
    assert _level(db, protocol.id) == INTERNAL
    list_routes.put_list_classification(org.internal.public_id, ListClassificationChange(classification=2), db=db, user=org.admin)
    db.expire_all()
    assert _level(db, protocol.id) == CONFIDENTIAL
    list_routes.put_list_classification(
        org.internal.public_id, ListClassificationChange(classification=1, reason="war intern"), db=db,
        user=dataclasses.replace(org.admin, auth_time=datetime.now(UTC)),
    )
    db.expire_all()
    assert _level(db, protocol.id) == INTERNAL


def test_apply_at_close_counts_confidential_lists(db, org):
    protocol = _protocol_with_list_block(db, org, org.hidden_list)
    protocol.classification_min = 0
    db.flush()
    protocol_classification.apply_at_close(db, protocol)
    assert protocol.classification_min == CONFIDENTIAL


# ── Export/Import, Hinweis ────────────────────────────────────────────────────────────────────


def test_import_rows_keep_only_known_levels():
    rows = list_profile_service.single_system_rows([
        {"id": 1, "classification": 2, "classification_min": 0},
        {"id": 2, "classification": 3, "classification_min": 9},
        {"id": 3},
    ])
    assert [(row["classification"], row["classification_min"]) for row in rows] == [(2, 0), (1, 0), (1, 0)]


def test_export_carries_the_level(db, org):
    from app.services.tenant_export_service import TenantExportService

    rows = TenantExportService()._rows([org.hidden_list], "list_definition")
    assert rows[0]["classification"] == CONFIDENTIAL


def test_review_hint_for_sensitive_column_titles(db, org):
    contacts = make_list_definition(db, org.tenant.id, "Notfall", second_title="Telefon Eltern")
    assert list_classification.review_hint(contacts)
    assert not list_classification.review_hint(org.internal)
    contacts.classification = CONFIDENTIAL
    assert not list_classification.review_hint(contacts)
    read = {item.name: item for item in list_routes.list_definitions(db=db, user=org.admin)}
    assert read["Notfall"].review_hint is False and read["Material"].review_hint is False


def test_circle_source_preview_and_names_need_the_level(db, org):
    from app.services import circle_source_service

    manager = make_current_user(org.tenant.id, permissions=frozenset({P.READING_CIRCLES_MANAGE, P.MEETINGS_EDIT}))
    # Vorschau/Filter einer vertraulichen Liste ohne Stufe: wie unbekannt (kein Werte-Orakel)
    assert _code(lambda: circle_source_service.preview(
        db, org.tenant.id, kind="list_column", list_id=org.hidden_list.public_id, person_column="k1", label_column=None,
        filter_column=None, filter_value=None, circle=None, actor=manager,
    )) == (404, "circle_source_list_not_found")
    assert circle_source_service.get_definition(db, org.tenant.id, org.hidden_list.public_id, org.admin).id == org.hidden_list.id
