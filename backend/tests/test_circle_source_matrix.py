"""Lesekreise aus Matrizen (hocX 1.17, Paket L4) - Abgleich, Einfrieren, Zell-Schutz, Zurückhalten, Mandant.

Entscheide 14.12.2026: Zeile → ein Kreis (alle oder eine Spalte) und je Spalte ein Kreis; massgebend ist
das jüngste abgeschlossene Protokoll der Vorlage (ältere ändern nichts, Wiedereröffnen lässt den Kreis
stehen); beim Abschluss erst abgleichen, dann einfrieren; Zeilenschutz wie L1 (MFA + Step-up, Audit je
Änderung, kein Selbsteintrag; über 10 Neue oder Selbsteintrag → zurückgehalten bis zur Übernahme).
"""
from __future__ import annotations

import dataclasses
import json
from datetime import UTC, date, datetime
from types import SimpleNamespace

import pytest
from fastapi import HTTPException
from sqlalchemy import select, text

from app.api.routes import protocol_elements as element_routes
from app.api.routes import reading_circles as routes
from app.api.routes import templates as template_routes
from app.core.permissions import P
from app.models import Circle, CircleMember, InboxItem, ProtocolElementBlock
from app.models.entities import CircleSource
from app.schemas.circle_source import CircleMatrixPreviewRequest, CircleMatrixSetCreate, MatrixAnchor
from app.schemas.protocol import MatrixCellChange, MatrixCellsUpdate, ProtocolElementBlockUpdate, ProtocolUpdate
from app.services import circle_source_matrix, circle_source_service
from app.services.protocol_service import ProtocolService
from tests.factories import (
    element_type_id,
    make_app_user,
    make_current_user,
    make_element_definition,
    make_participant,
    make_protocol,
    make_protocol_element,
    make_protocol_element_block,
    make_template,
    make_template_element,
    make_tenant,
)

EDIT = frozenset({P.MEETINGS_READ, P.MEETINGS_READ_DRAFTS, P.MEETINGS_EDIT})
MANAGE = EDIT | {P.READING_CIRCLES_MANAGE, P.TEMPLATES_EDIT, P.TEMPLATES_MANAGE}
BLOCK_KEY = "7"


def _proof(user):
    return dataclasses.replace(user, mfa_verified=True, auth_time=datetime.now(UTC))


def _code(exc: pytest.ExceptionInfo) -> str:
    detail = exc.value.detail
    return detail.get("code") if isinstance(detail, dict) else str(detail)


def _definition_block(matrix_type: int) -> dict:
    return {
        "id": 7, "element_type_id": matrix_type, "render_type_id": 2, "sort_index": 10, "title": "Einteilung",
        "configuration_json": {
            "mode": "manual",
            "rows": [{"id": "r1", "label": "Leitung", "row_type": "participants"}, {"id": "r2", "label": "Notiz", "row_type": "text"}],
            "columns": [{"id": "c1", "title": "Gruppe A"}, {"id": "c2", "title": "Gruppe B"}],
        },
    }


@pytest.fixture
def org(db, monkeypatch):
    monkeypatch.setattr("app.api.routes.protocol_elements.get_redis_sync", lambda: None)
    monkeypatch.setattr("app.api.routes.protocol_elements.conflicting_cell_lock_holder_sync", lambda *args, **kwargs: None)
    monkeypatch.setattr("app.api.routes.protocol_elements.conflicting_lock_holder_sync", lambda *args, **kwargs: None)
    monkeypatch.setattr("app.api.routes.protocol_elements._broadcast_block_update", lambda *args, **kwargs: None)
    tenant = make_tenant(db, "Matrixkreis-Organisation")
    people = {
        key: make_app_user(db, f"{key}-matrix@example.com", tenant_id=tenant.id, first_name=key.title(), last_name="Matrix", role_code=role)
        for key, role in (("anna", "reader"), ("beat", "reader"), ("cora", "writer"), ("verwalter", "admin"))
    }
    crowd = [make_participant(db, tenant.id, f"Person {index}") for index in range(12)]
    matrix_type = element_type_id(db, "matrix")
    definition = make_element_definition(db, tenant.id, "Einteilung", [_definition_block(matrix_type)], element_type_id_=matrix_type)
    template = make_template(db, tenant.id, "Leitungssitzung")
    template_element = make_template_element(db, template.id, definition.id, 10, "Einteilung")
    circle = Circle(tenant_id=tenant.id, name="Leitung")
    db.add(circle)
    db.flush()

    other = make_tenant(db, "Fremde Matrixkreis-Organisation")
    stranger = make_app_user(db, "fremd-matrix@example.com", tenant_id=other.id, role_code="admin")

    def user(key, permissions=EDIT):
        return dataclasses.replace(
            make_current_user(tenant.id, user_id=people[key].id, permissions=frozenset(permissions)),
            user_public_id=people[key].public_id, display_name=people[key].display_name,
        )

    users = {
        "cora": _proof(user("cora")),
        "cora_ohne_mfa": user("cora"),
        "verwalter": _proof(user("verwalter", MANAGE)),
        "fremd": _proof(make_current_user(other.id, user_id=stranger.id, permissions=MANAGE)),
    }
    return SimpleNamespace(tenant=tenant, other=other, people=people, crowd=crowd, definition=definition, template=template,
                           template_element=template_element, circle=circle, users=users, matrix_type=matrix_type, stranger=stranger)


def _protocol(db, org, number, *, day, cells, status="durchgeführt", extra_columns=(), anchor=True, reading_circle=None):
    """Protokoll mit Matrix-Block der Vorlage; ``cells`` = Spalte → Personen (Objekte oder Rohwerte)."""
    protocol = make_protocol(db, org.tenant.id, org.template.id, number, date(2026, 11, day), status=status)
    if reading_circle is not None:
        protocol.reading_circle_id = reading_circle.id
    element = make_protocol_element(db, protocol.id, 10, "Einteilung")
    element.template_element_id = org.template_element.id
    columns = [{"id": "c1", "title": "Gruppe A"}, {"id": "c2", "title": "Gruppe B"}, *extra_columns]
    for column in columns:
        refs = cells.get(column["id"], [])
        column["row_values"] = {"r1": {"participant_ids": [getattr(ref, "id", ref) for ref in refs]}} if refs else {}
    config = {
        "block_kind": "matrix", "mode": "manual",
        "rows": [{"id": "r1", "label": "Leitung", "row_type": "participants"}, {"id": "r2", "label": "Notiz", "row_type": "text"}],
        "columns": columns, "source_sort_index": 10,
    }
    if anchor:
        config["source_block_id"] = 7
    block = make_protocol_element_block(db, element.id, configuration_snapshot_json=config, sort_index=10, element_type_code="matrix")
    db.flush()
    return SimpleNamespace(protocol=protocol, block=block)


def _close(db, protocol, actor_id=None):
    ProtocolService().update_protocol(db, protocol.id, ProtocolUpdate(status="abgeschlossen"), actor_user_id=actor_id)
    db.refresh(protocol)
    return protocol


def _reopen(db, protocol):
    ProtocolService().update_protocol(db, protocol.id, ProtocolUpdate(status="durchgeführt"))
    db.refresh(protocol)


def _derived(db, circle_id):
    return set(db.scalars(select(CircleMember.user_id).where(CircleMember.circle_id == circle_id, CircleMember.source_id.is_not(None))))


def _bind_row(db, org, column=None):
    return routes.bind_reading_circle_matrix(
        circle_id=org.circle.public_id,
        payload=MatrixAnchor(template_element_id=org.template_element.public_id, block_key=BLOCK_KEY, row_id="r1", column_id=column),
        db=db, user=org.users["verwalter"],
    )


def _audits(db, tenant_id, action):
    return db.execute(
        text("SELECT entity_id, details_json, actor_user_id FROM audit_log WHERE tenant_id = :t AND action = :a ORDER BY id"),
        {"t": tenant_id, "a": action},
    ).all()


def _source(db, org):
    db.refresh(org.circle)
    return db.get(CircleSource, org.circle.source_id)


# ── Abgleich ─────────────────────────────────────────────────────────────────────────────────


def test_bind_row_uses_latest_closed_protocol_all_columns_and_one_column(db, org):
    p = org.people
    _protocol(db, org, "M-1", day=1, cells={"c1": [p["anna"]], "c2": [p["beat"]]}, status="abgeschlossen")
    read = _bind_row(db, org)
    assert read.source.kind == "matrix_row" and read.source.matrix_row_label == "Leitung" and read.source.source_protocol_number == "M-1"
    assert _derived(db, org.circle.id) == {p["anna"].id, p["beat"].id}
    _bind_row(db, org, column="c2")
    assert _derived(db, org.circle.id) == {p["beat"].id}
    assert _audits(db, org.tenant.id, "circle.source_bound")


def test_bind_without_closed_protocol_waits_for_first_close(db, org):
    _bind_row(db, org)
    assert _derived(db, org.circle.id) == set()
    m1 = _protocol(db, org, "M-1", day=1, cells={"c1": [org.people["anna"]]})
    _close(db, m1.protocol, org.people["verwalter"].id)
    assert _derived(db, org.circle.id) == {org.people["anna"].id}
    assert _source(db, org).source_protocol_id == m1.protocol.id
    synced = _audits(db, org.tenant.id, "circle.members_synced")
    assert synced[-1].details_json["reason"] == "protocol_closed"


def test_latest_wins_older_close_changes_nothing_and_reopen_keeps_circle(db, org):
    p = org.people
    _bind_row(db, org)
    newer = _protocol(db, org, "M-2", day=20, cells={"c1": [p["anna"]]})
    older = _protocol(db, org, "M-1", day=5, cells={"c1": [p["beat"]]})
    _close(db, newer.protocol, p["verwalter"].id)
    _close(db, older.protocol, p["verwalter"].id)
    assert _derived(db, org.circle.id) == {p["anna"].id}
    _reopen(db, newer.protocol)
    assert _derived(db, org.circle.id) == {p["anna"].id}
    # Nachtabgleich rechnet nicht aus einem wiedereröffneten Protokoll
    circle_source_service.run_job(db)
    assert _derived(db, org.circle.id) == {p["anna"].id}


def test_foreign_and_unknown_people_drop_out_uuid_refs_count(db, org):
    stranger_ref = org.stranger.id
    m1 = _protocol(db, org, "M-1", day=1, cells={"c1": [str(org.people["anna"].public_id), stranger_ref, 999999999, "kaputt"]})
    _bind_row(db, org)
    _close(db, m1.protocol, org.people["verwalter"].id)
    assert _derived(db, org.circle.id) == {org.people["anna"].id}


def test_missing_block_keeps_circle_and_is_audited(db, org):
    p = org.people
    m1 = _protocol(db, org, "M-1", day=1, cells={"c1": [p["anna"]]}, status="abgeschlossen")
    _bind_row(db, org)
    m2 = _protocol(db, org, "M-2", day=10, cells={"c1": [p["beat"]]})
    m2.block.configuration_snapshot_json = {**m2.block.configuration_snapshot_json, "manually_hidden": True}
    db.flush()
    _close(db, m2.protocol, p["verwalter"].id)
    assert _derived(db, org.circle.id) == {p["anna"].id}
    assert _audits(db, org.tenant.id, "circle.source_missing")
    assert _source(db, org).source_protocol_id == m1.protocol.id


def test_column_set_creates_renames_archives_and_restores(db, org):
    p = org.people
    free = {"id": "frei-1", "title": "Frei"}
    _protocol(db, org, "M-1", day=1, cells={"c1": [p["anna"]], "c2": [p["beat"]], "frei-1": [p["cora"]]}, status="abgeschlossen",
              extra_columns=[free])
    read = routes.create_matrix_set(
        payload=CircleMatrixSetCreate(template_element_id=org.template_element.public_id, block_key=BLOCK_KEY, row_id="r1"),
        db=db, user=org.users["verwalter"],
    )
    names = {circle.name: circle for circle in read.circles}
    assert set(names) == {"Gruppe A", "Gruppe B"}  # frei angelegte Spalte ergibt keinen Kreis
    source = db.scalar(select(CircleSource).where(CircleSource.public_id == read.id))
    by_key = {c.source_key: c for c in db.scalars(select(Circle).where(Circle.source_id == source.id))}
    assert _derived(db, by_key["c1"].id) == {p["anna"].id}
    m2 = _protocol(db, org, "M-2", day=10, cells={"c1": [p["beat"]]})
    m2.block.configuration_snapshot_json = {
        **m2.block.configuration_snapshot_json,
        "columns": [{"id": "c1", "title": "Team A", "row_values": {"r1": {"participant_ids": [p["beat"].id]}}}],
    }
    db.flush()
    _close(db, m2.protocol, p["verwalter"].id)
    db.refresh(by_key["c1"])
    db.refresh(by_key["c2"])
    assert by_key["c1"].name == "Team A" and _derived(db, by_key["c1"].id) == {p["beat"].id}
    assert by_key["c2"].archived_at is not None
    m3 = _protocol(db, org, "M-3", day=20, cells={"c2": [p["anna"]]})
    _close(db, m3.protocol, p["verwalter"].id)
    db.refresh(by_key["c2"])
    assert by_key["c2"].archived_at is None and _derived(db, by_key["c2"].id) == {p["anna"].id}


def test_column_set_with_selection_only_creates_chosen_columns(db, org):
    """1.18: «Kreise aus Matrix» mit Häkchen je Spalte (column_ids); gleicher Name wie ein bestehender Kreis
    ergibt «(2)», der bestehende Kreis bleibt unberührt (Entscheid 9)."""
    p = org.people
    _protocol(db, org, "M-1", day=1, cells={"c1": [p["anna"]], "c2": [p["beat"]]}, status="abgeschlossen")
    preview = routes.preview_matrix_source(
        payload=CircleMatrixPreviewRequest(kind="matrix_columns", template_element_id=org.template_element.public_id, block_key=BLOCK_KEY, row_id="r1"),
        db=db, user=org.users["verwalter"],
    )
    assert [item.final_name for item in preview.circles] == [None, None]
    read = routes.create_matrix_set(
        payload=CircleMatrixSetCreate(template_element_id=org.template_element.public_id, block_key=BLOCK_KEY, row_id="r1", column_ids=["c2"]),
        db=db, user=org.users["verwalter"],
    )
    assert [circle.name for circle in read.circles] == ["Gruppe B"]
    bound = db.scalar(select(Circle).where(Circle.name == "Gruppe B"))
    assert _derived(db, bound.id) == {p["beat"].id}
    again = routes.preview_matrix_source(
        payload=CircleMatrixPreviewRequest(kind="matrix_columns", template_element_id=org.template_element.public_id, block_key=BLOCK_KEY, row_id="r1"),
        db=db, user=org.users["verwalter"],
    )
    taken = {item.name: item for item in again.circles}
    assert taken["Gruppe B"].existing_circle_id is not None and taken["Gruppe B"].final_name == "Gruppe B (2)"
    assert taken["Gruppe A"].existing_circle_id is None
    with pytest.raises(HTTPException) as exc:
        routes.create_matrix_set(
            payload=CircleMatrixSetCreate(template_element_id=org.template_element.public_id, block_key=BLOCK_KEY, row_id="r1", column_ids=["nope"]),
            db=db, user=org.users["verwalter"],
        )
    assert _code(exc) == "circle_source_column_invalid"


# ── Einfrieren: erst abgleichen, dann einfrieren ─────────────────────────────────────────────


def test_newly_assigned_read_the_deciding_protocol(db, org):
    p = org.people
    _bind_row(db, org)
    m1 = _protocol(db, org, "M-1", day=1, cells={"c1": [p["anna"]]}, reading_circle=org.circle)
    _close(db, m1.protocol, p["verwalter"].id)
    frozen = db.get(Circle, m1.protocol.reading_circle_id)
    assert frozen.frozen_from_id == org.circle.id
    fixed = set(db.scalars(select(CircleMember.user_id).where(CircleMember.circle_id == frozen.id, CircleMember.frozen.is_(True))))
    assert fixed == {p["anna"].id}


# ── Zurückhalten ─────────────────────────────────────────────────────────────────────────────


def test_self_enrollment_on_close_is_held_until_manager_applies(db, org):
    p = org.people
    _bind_row(db, org)
    m1 = _protocol(db, org, "M-1", day=1, cells={"c1": [p["cora"], p["anna"]]}, reading_circle=org.circle)
    _close(db, m1.protocol, p["cora"].id)
    assert m1.protocol.status == "abgeschlossen"
    assert _derived(db, org.circle.id) == set()
    source = _source(db, org)
    assert source.pending_protocol_id == m1.protocol.id
    held = _audits(db, org.tenant.id, "circle.sync_held")
    assert held and held[-1].details_json["reason"] == "self_enrollment"
    assert db.scalar(select(InboxItem.id).where(InboxItem.user_id == p["verwalter"].id, InboxItem.kind == "circle.sync_held"))
    result = routes.apply_pending_matrix_sync(source_id=source.public_id, db=db, user=org.users["verwalter"])
    assert result.added == 2
    assert _derived(db, org.circle.id) == {p["cora"].id, p["anna"].id}
    db.refresh(source)
    assert source.pending_protocol_id is None and source.source_protocol_id == m1.protocol.id
    # Das festlegende Protokoll friert den übernommenen Stand ein
    db.refresh(m1.protocol)
    frozen = db.get(Circle, m1.protocol.reading_circle_id)
    fixed = set(db.scalars(select(CircleMember.user_id).where(CircleMember.circle_id == frozen.id, CircleMember.frozen.is_(True))))
    assert fixed == {p["cora"].id, p["anna"].id}
    with pytest.raises(HTTPException) as exc:
        routes.apply_pending_matrix_sync(source_id=source.public_id, db=db, user=org.users["verwalter"])
    assert _code(exc) == "circle_source_nothing_pending"


def test_mass_change_is_held_manager_close_is_not(db, org):
    _bind_row(db, org)
    m1 = _protocol(db, org, "M-1", day=1, cells={"c1": org.crowd[:11]})
    _close(db, m1.protocol, org.people["cora"].id)
    assert _derived(db, org.circle.id) == set()
    assert _audits(db, org.tenant.id, "circle.sync_held")[-1].details_json["reason"] == "mass_change"
    m2 = _protocol(db, org, "M-2", day=2, cells={"c1": org.crowd[:11]})
    _close(db, m2.protocol, org.people["verwalter"].id)
    assert _derived(db, org.circle.id) == {person.id for person in org.crowd[:11]}
    assert _source(db, org).pending_protocol_id is None


def test_stale_pending_is_dropped(db, org):
    p = org.people
    _bind_row(db, org)
    m1 = _protocol(db, org, "M-1", day=1, cells={"c1": [p["cora"]]})
    _close(db, m1.protocol, p["cora"].id)
    _reopen(db, m1.protocol)
    source = _source(db, org)
    with pytest.raises(HTTPException) as exc:
        routes.apply_pending_matrix_sync(source_id=source.public_id, db=db, user=org.users["verwalter"])
    assert _code(exc) == "circle_source_pending_stale"
    assert _derived(db, org.circle.id) == set()


# ── Zell-Schutz ──────────────────────────────────────────────────────────────────────────────


def _cells(db, org, block, user, column, people, row="r1"):
    return element_routes.set_matrix_cells(
        protocol_element_block_id=block.public_id,
        payload=MatrixCellsUpdate(cells=[MatrixCellChange(row_id=row, column_id=column, value={"participant_ids": [str(x.public_id) for x in people]})]),
        db=db, user=user,
    )


def test_bound_row_needs_mfa_and_is_audited_other_rows_free(db, org):
    p = org.people
    _bind_row(db, org)
    m1 = _protocol(db, org, "M-1", day=1, cells={})
    with pytest.raises(HTTPException) as exc:
        _cells(db, org, m1.block, org.users["cora_ohne_mfa"], "c1", [p["anna"]])
    assert _code(exc) == "matrix_bound_mfa_required"
    # Freie Zeile (Text) ohne MFA
    element_routes.set_matrix_cells(
        protocol_element_block_id=m1.block.public_id,
        payload=MatrixCellsUpdate(cells=[MatrixCellChange(row_id="r2", column_id="c1", value={"text_value": "Notiz"})]),
        db=db, user=org.users["cora_ohne_mfa"],
    )
    _cells(db, org, m1.block, org.users["cora"], "c1", [p["anna"]])
    changed = _audits(db, org.tenant.id, "matrix.circle_row_changed")
    assert changed and changed[-1].details_json["added"] == [str(p["anna"].public_id)]


def test_stale_step_up_is_challenged(db, org):
    _bind_row(db, org)
    m1 = _protocol(db, org, "M-1", day=1, cells={})
    old_auth = dataclasses.replace(org.users["cora"], auth_time=datetime(2020, 1, 1, tzinfo=UTC))
    with pytest.raises(HTTPException) as exc:
        _cells(db, org, m1.block, old_auth, "c1", [org.people["anna"]])
    assert _code(exc) == "step_up_required"


def test_no_self_enrollment_in_bound_row_via_cells_or_patch(db, org):
    p = org.people
    _bind_row(db, org)
    m1 = _protocol(db, org, "M-1", day=1, cells={})
    with pytest.raises(HTTPException) as exc:
        _cells(db, org, m1.block, org.users["cora"], "c2", [p["cora"]])
    assert _code(exc) == "circle_self_enrollment"
    config = json.loads(json.dumps(m1.block.configuration_snapshot_json))
    config["columns"][0]["row_values"] = {"r1": {"participant_ids": [str(p["cora"].public_id)]}}
    with pytest.raises(HTTPException) as exc:
        element_routes.patch_protocol_element_block(
            protocol_element_block_id=m1.block.public_id, payload=ProtocolElementBlockUpdate(configuration_snapshot_json=config),
            db=db, user=org.users["cora"],
        )
    assert _code(exc) == "circle_self_enrollment"
    # Kreis-Verwaltende dürfen sich selbst eintragen
    _cells(db, org, m1.block, org.users["verwalter"], "c2", [p["verwalter"]])


def test_patch_cannot_rewrite_anchor_to_escape_protection(db, org):
    p = org.people
    _bind_row(db, org)
    m1 = _protocol(db, org, "M-1", day=1, cells={})
    config = json.loads(json.dumps(m1.block.configuration_snapshot_json))
    config["source_block_id"] = 99
    config["source_sort_index"] = 99
    element_routes.patch_protocol_element_block(
        protocol_element_block_id=m1.block.public_id, payload=ProtocolElementBlockUpdate(configuration_snapshot_json=config),
        db=db, user=org.users["cora_ohne_mfa"],
    )
    stored = db.get(ProtocolElementBlock, m1.block.id).configuration_snapshot_json
    assert stored["source_block_id"] == 7 and stored["source_sort_index"] == 10
    with pytest.raises(HTTPException) as exc:
        _cells(db, org, m1.block, org.users["cora_ohne_mfa"], "c1", [p["anna"]])
    assert _code(exc) == "matrix_bound_mfa_required"


def test_old_blocks_without_block_id_are_matched_by_position(db, org):
    _bind_row(db, org)
    m1 = _protocol(db, org, "M-1", day=1, cells={}, anchor=False)
    with pytest.raises(HTTPException) as exc:
        _cells(db, org, m1.block, org.users["cora_ohne_mfa"], "c1", [org.people["anna"]])
    assert _code(exc) == "matrix_bound_mfa_required"


def test_editor_blocks_and_unbound_matrices_are_free(db, org):
    m1 = _protocol(db, org, "M-1", day=1, cells={})
    # ohne Bindung: frei
    _cells(db, org, m1.block, org.users["cora_ohne_mfa"], "c1", [org.people["cora"]])
    _bind_row(db, org)
    m1.block.origin = "protocol"
    db.flush()
    _cells(db, org, m1.block, org.users["cora_ohne_mfa"], "c2", [org.people["cora"]])


# ── Vorlage, Kennzeichen, Mandant, Rechte ────────────────────────────────────────────────────


def test_template_element_and_bound_row_cannot_be_removed(db, org):
    _bind_row(db, org)
    with pytest.raises(HTTPException) as exc:
        template_routes.delete_template_element(template_element_id=org.template_element.public_id, db=db, user=org.users["verwalter"])
    assert _code(exc) == "matrix_bound_to_circle"
    with pytest.raises(HTTPException) as exc:
        template_routes.delete_template(template_id=org.template.public_id, db=db, user=org.users["verwalter"])
    assert _code(exc) == "matrix_bound_to_circle"
    block = _definition_block(org.matrix_type)
    block["configuration_json"]["rows"][0]["row_type"] = "text"
    with pytest.raises(HTTPException) as exc:
        circle_source_matrix.ensure_definition_keeps_bound(db, org.definition, [block])
    assert _code(exc) == "matrix_row_bound_to_circle"
    circle_source_matrix.ensure_definition_keeps_bound(db, org.definition, [_definition_block(org.matrix_type)])


def test_markers_show_circle_names_for_editors(db, org):
    _bind_row(db, org)
    m1 = _protocol(db, org, "M-1", day=1, cells={})
    marks = routes.protocol_matrix_bindings(protocol_id=m1.protocol.public_id, db=db, user=org.users["cora"])
    assert len(marks) == 1 and marks[0].row_id == "r1" and marks[0].circles == ["Leitung"] and marks[0].block_id == m1.block.public_id
    template_marks = routes.template_matrix_bindings(template_id=org.template.public_id, db=db, user=org.users["verwalter"])
    assert template_marks[0].block_key == BLOCK_KEY and template_marks[0].template_element_id == org.template_element.public_id


def test_options_and_preview(db, org):
    _protocol(db, org, "M-1", day=1, cells={"c1": [org.people["anna"]]}, status="abgeschlossen")
    options = routes.list_matrix_options(template_id=org.template.public_id, db=db, user=org.users["verwalter"])
    assert options.blocks[0].block_key == BLOCK_KEY and [row.id for row in options.blocks[0].rows] == ["r1"]
    preview = routes.preview_matrix_source(
        payload=CircleMatrixPreviewRequest(kind="matrix_columns", template_element_id=org.template_element.public_id, block_key=BLOCK_KEY,
                                           row_id="r1"),
        db=db, user=org.users["verwalter"],
    )
    assert preview.protocol_number == "M-1" and {c.name for c in preview.circles} == {"Gruppe A", "Gruppe B"}
    assert preview.people_count == 1


def test_foreign_tenant_cannot_see_or_bind(db, org):
    with pytest.raises(HTTPException) as exc:
        routes.list_matrix_options(template_id=org.template.public_id, db=db, user=org.users["fremd"])
    assert exc.value.status_code == 404
    foreign_circle = Circle(tenant_id=org.other.id, name="Fremd")
    db.add(foreign_circle)
    db.flush()
    with pytest.raises(HTTPException) as exc:
        routes.bind_reading_circle_matrix(
            circle_id=foreign_circle.public_id,
            payload=MatrixAnchor(template_element_id=org.template_element.public_id, block_key=BLOCK_KEY, row_id="r1"),
            db=db, user=org.users["fremd"],
        )
    assert exc.value.status_code == 404
    with pytest.raises(HTTPException) as exc:
        routes.bind_reading_circle_matrix(
            circle_id=org.circle.public_id,
            payload=MatrixAnchor(template_element_id=org.template_element.public_id, block_key=BLOCK_KEY, row_id="r2"),
            db=db, user=org.users["verwalter"],
        )
    assert _code(exc) == "circle_source_matrix_row"


def test_binding_routes_need_circle_right(db, org):
    with pytest.raises(HTTPException) as exc:
        _bind_row_as(db, org, org.users["cora"])
    assert exc.value.status_code == 403


def _bind_row_as(db, org, user):
    return routes.bind_reading_circle_matrix(
        circle_id=org.circle.public_id,
        payload=MatrixAnchor(template_element_id=org.template_element.public_id, block_key=BLOCK_KEY, row_id="r1"), db=db, user=user,
    )


def test_unbind_and_switch_to_list_and_export_restore_missing(db, org):
    p = org.people
    _protocol(db, org, "M-1", day=1, cells={"c1": [p["anna"]]}, status="abgeschlossen")
    _bind_row(db, org)
    rows = circle_source_service.export_rows(db, org.tenant.id)
    assert rows[0]["kind"] == "matrix_row" and rows[0]["matrix_row_id"] == "r1"
    target = make_tenant(db, "Ziel Matrixkreis")
    warnings: list[str] = []
    circle_source_service.restore_sources(db, target.id, rows, list_map={}, entry_map={}, circle_rows=[], circle_map={}, derived_members=[],
                                          warnings=warnings)
    restored = db.scalar(select(CircleSource).where(CircleSource.tenant_id == target.id))
    assert restored.kind == "matrix_row" and restored.template_element_id is None and warnings
    read = routes.unbind_reading_circle_source(circle_id=org.circle.public_id, keep_members=True, db=db, user=org.users["verwalter"])
    assert read.source is None
    assert set(db.scalars(select(CircleMember.user_id).where(CircleMember.circle_id == org.circle.id))) == {p["anna"].id}


# ── Security-Review L4: nur über den Zell-Schutz Eingetragene wirken ohne Kreis-Recht sofort ──


def test_unchecked_prefill_is_held_checked_cell_is_applied(db, org):
    p = org.people
    _bind_row(db, org)
    # Vorbelegung (Vorlage/Liste/Abgleich) ohne Zell-Schutz: Abschluss durch Nicht-Verwaltende wartet
    m1 = _protocol(db, org, "M-1", day=1, cells={"c1": [p["anna"]]})
    _close(db, m1.protocol, p["cora"].id)
    assert _derived(db, org.circle.id) == set()
    assert _audits(db, org.tenant.id, "circle.sync_held")[-1].details_json["reason"] == "unchecked_change"
    # Über den Zell-Schutz (MFA, Audit) eingetragen: wirkt beim Abschluss sofort
    m2 = _protocol(db, org, "M-2", day=2, cells={})
    _cells(db, org, m2.block, org.users["cora"], "c1", [p["anna"]])
    _close(db, m2.protocol, p["cora"].id)
    assert _derived(db, org.circle.id) == {p["anna"].id}
    assert _source(db, org).pending_protocol_id is None


def test_saving_alongside_does_not_vouch_for_prefill(db, org):
    p = org.people
    _bind_row(db, org)
    m1 = _protocol(db, org, "M-1", day=1, cells={"c1": [p["beat"]]})
    _cells(db, org, m1.block, org.users["cora"], "c2", [p["anna"]])
    _close(db, m1.protocol, p["cora"].id)
    assert _derived(db, org.circle.id) == set()
    assert _audits(db, org.tenant.id, "circle.sync_held")[-1].details_json["reason"] == "unchecked_change"


def test_close_without_actor_is_held(db, org):
    _bind_row(db, org)
    m1 = _protocol(db, org, "M-1", day=1, cells={"c1": [org.people["anna"]]})
    _close(db, m1.protocol, None)
    assert _derived(db, org.circle.id) == set()
    assert _audits(db, org.tenant.id, "circle.sync_held")[-1].details_json["reason"] == "no_actor"


def test_checked_marker_cannot_be_forged_and_same_people_need_no_mfa(db, org):
    p = org.people
    _bind_row(db, org)
    m1 = _protocol(db, org, "M-1", day=1, cells={"c1": [p["anna"]]})
    config = json.loads(json.dumps(m1.block.configuration_snapshot_json))
    # gleiche Person als public UUID statt interner Zahl: keine Änderung, kein MFA
    config["columns"][0]["row_values"] = {"r1": {"participant_ids": [str(p["anna"].public_id)]}}
    config["circle_row_checked"] = [f"r1|c1|{p['anna'].public_id}"]
    element_routes.patch_protocol_element_block(
        protocol_element_block_id=m1.block.public_id, payload=ProtocolElementBlockUpdate(configuration_snapshot_json=config),
        db=db, user=org.users["cora_ohne_mfa"],
    )
    assert "circle_row_checked" not in db.get(ProtocolElementBlock, m1.block.id).configuration_snapshot_json
    _close(db, m1.protocol, p["cora"].id)
    assert _derived(db, org.circle.id) == set()
