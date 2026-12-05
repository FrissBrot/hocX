"""Tabellenblock mit verknüpfter Liste: Darstellung «Tabelle»/«Zuordnung» (hocX 1.13, Migration 0790).

Fehlerfall vor 1.13: eine Liste ohne Personen-Spalte (z. B. Material) erschien im Protokoll als
«0 von 5 besetzt». Jetzt gilt ohne Personen-Spalte immer die Tabelle."""
from __future__ import annotations

import importlib.util
from pathlib import Path

import pytest

from app.documents.context import BuildContext
from app.documents.providers import lists as list_provider
from app.models import ProtocolElementBlock
from app.core.element_types import element_type_id_for_code
from app.services import element_config, list_display
from app.services.block_config_shape import BlockConfigShapeError, check_block_config_shape
from tests.factories import (
    make_element_definition,
    make_list_definition,
    make_list_entry,
    make_participant,
    make_protocol,
    make_protocol_element,
    make_protocol_element_block,
    make_template,
    make_tenant,
)

BACKEND_ROOT = Path(__file__).resolve().parents[1]


# ── Regel ─────────────────────────────────────────────────────────────────────────────────


@pytest.mark.parametrize(
    ("stored", "types", "expected"),
    [
        (None, ["text", "participants"], "assignment"),
        (None, ["text", "text"], "table"),
        ("assignment", ["text", "text"], "table"),  # Fehlerfall Materialliste
        ("assignment", ["text", "participant"], "assignment"),
        ("table", ["text", "participants"], "table"),
        ("unbekannt", ["participant"], "assignment"),
        (None, [], "table"),
    ],
)
def test_resolve_display(stored, types, expected):
    assert list_display.resolve_display(stored, types) == expected


def test_with_display_prefers_the_frozen_snapshot_and_keeps_existing_values():
    snapshot = {"columns": [{"id": "a", "value_type": "text"}, {"id": "b", "value_type": "participants"}]}
    # Snapshot hat eine Personen-Spalte, die Live-Liste nicht mehr: der Snapshot zählt
    assert list_display.with_display({"linked_list_id": "x", "list_snapshot": snapshot}, ["text"])["linked_list_display"] == "assignment"
    assert list_display.with_display({"linked_list_id": "x"}, ["text", "event"])["linked_list_display"] == "table"
    assert list_display.with_display({"linked_list_id": "x", "linked_list_display": "table"}, ["participant"])["linked_list_display"] == "table"
    # Ohne Liste bzw. ohne bekannte Spalten unverändert
    assert list_display.with_display({"rows": []}, ["participant"]) == {"rows": []}
    assert list_display.with_display({"linked_list_id": "x"}, None) == {"linked_list_id": "x"}


def test_block_config_accepts_only_known_display_values():
    form_type = element_type_id_for_code("form")
    element_config.validate_block_config(form_type, {"linked_list_display": "assignment"})
    element_config.validate_block_config(form_type, {"linked_list_display": None})
    with pytest.raises(ValueError):
        element_config.validate_block_config(form_type, {"linked_list_display": "cards"})
    with pytest.raises(BlockConfigShapeError):
        check_block_config_shape({"linked_list_display": 5})


# ── PDF ───────────────────────────────────────────────────────────────────────────────────


def _material_list(db, tenant_id):
    definition = make_list_definition(db, tenant_id, name="Material", first_title="Gegenstand", second_title="Ort")
    for index, (item, place) in enumerate((("Zelt", "Keller"), ("Kocher", ""))):
        make_list_entry(db, definition.id, sort_index=index, first_value={"text_value": item}, second_value={"text_value": place} if place else None)
    return definition


def _aemtli_list(db, tenant_id):
    definition = make_list_definition(
        db, tenant_id, name="Ämtli", first_title="Verantwortlich", first_type="participants", second_title="Ämtli",
        extra_columns=[("Bemerkung", "text")],
    )
    anna = make_participant(db, tenant_id, "Anna Muster")
    make_list_entry(db, definition.id, sort_index=0, first_value={"participant_ids": [anna.id]}, second_value={"text_value": "Abwart"})
    make_list_entry(db, definition.id, sort_index=1, second_value={"text_value": "Getränke"})
    return definition


def _cells(table):
    return [[(cell.v, cell.note_key, cell.tone) for cell in row.cells] for group in table.groups for row in group.rows]


def test_pdf_material_list_without_person_column_stays_a_table(db):
    tenant = make_tenant(db, "Darstellung Material")
    definition = _material_list(db, tenant.id)
    ctx = BuildContext(db=db, tenant_id=tenant.id, language="de")
    table = list_provider.list_table(ctx, definition.id, {"linked_list_display": "assignment", "linked_list_highlight_empty": True})
    assert [column.label for column in table.columns] == ["Gegenstand", "Ort"]
    rows = _cells(table)
    assert rows[0] == [("Zelt", None, "default"), ("Keller", None, "default")]
    # Leere Zelle wie bisher «—» (hervorgehoben), kein «offen»
    assert rows[1][1] == ("—", None, "warning")
    assert all(note is None for row in rows for _v, note, _tone in row)


def test_pdf_assignment_puts_label_first_and_marks_open_entries(db):
    tenant = make_tenant(db, "Darstellung Zuordnung")
    definition = _aemtli_list(db, tenant.id)
    ctx = BuildContext(db=db, tenant_id=tenant.id, language="de")

    table = list_provider.list_table(ctx, definition.id, {"linked_list_display": "assignment", "linked_list_highlight_empty": True})
    assert [column.label for column in table.columns] == ["Ämtli", "Bemerkung", "Verantwortlich"]
    rows = _cells(table)
    assert rows[0][0][0] == "Abwart" and rows[0][2][0] == "Anna Muster"
    assert rows[1][0][0] == "Getränke"
    assert rows[1][2] == ("", "listAssignment.open", "warning")

    quiet = _cells(list_provider.list_table(ctx, definition.id, {"linked_list_display": "assignment", "linked_list_highlight_empty": False}))
    assert quiet[1][2] == ("", "listAssignment.open", "default")


def test_pdf_table_mode_and_grouping_keep_the_list_order(db):
    tenant = make_tenant(db, "Darstellung Tabelle")
    definition = _aemtli_list(db, tenant.id)
    ctx = BuildContext(db=db, tenant_id=tenant.id, language="de")
    table = list_provider.list_table(ctx, definition.id, {"linked_list_display": "table"})
    assert [column.label for column in table.columns] == ["Verantwortlich", "Ämtli", "Bemerkung"]
    assert all(note is None for row in _cells(table) for _v, note, _tone in row)
    # Gruppierung zeigt (wie im Protokoll) immer die Tabelle
    grouped = list_provider.list_table(ctx, definition.id, {"linked_list_display": "assignment", "linked_list_group_by": "k2"})
    assert [column.label for column in grouped.columns] == ["Verantwortlich", "Ämtli", "Bemerkung"]


def test_pdf_snapshot_decides_the_display(db):
    """Ein eingefrorener Listenstand ohne Personen-Spalte bleibt eine Tabelle, auch wenn die
    Live-Liste inzwischen eine hat."""
    tenant = make_tenant(db, "Darstellung Snapshot")
    definition = _aemtli_list(db, tenant.id)
    ctx = BuildContext(db=db, tenant_id=tenant.id, language="de")
    snapshot = {
        "snapshot_version": 2,
        "columns": [{"id": "k2", "title": "Ämtli", "value_type": "text", "sort_index": 10}],
        "label_column_id": "k2",
        "entries": [{"id": 1, "sort_index": 0, "values": {"k2": {"text_value": "Abwart"}}}],
    }
    table = list_provider.list_table(ctx, definition.id, {"list_snapshot": snapshot, "linked_list_highlight_empty": True})
    assert [column.label for column in table.columns] == ["Ämtli"]
    assert _cells(table) == [[("Abwart", None, "default")]]


# ── Migration 0790 ────────────────────────────────────────────────────────────────────────


@pytest.fixture
def migration(db, monkeypatch):
    spec = importlib.util.spec_from_file_location("migration_0790", BACKEND_ROOT / "alembic/versions/0790_list_block_display.py")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    monkeypatch.setattr(module.op, "get_bind", lambda: db.connection(), raising=False)
    # Triggerschalter (DISABLE/ENABLE) gehen in der offenen Testtransaktion nicht (ausstehende
    # Trigger-Ereignisse) - hier ohne Wirkung
    monkeypatch.setattr(module.op, "execute", lambda sql: None, raising=False)
    return module


def test_migration_sets_display_per_list(db, migration):
    tenant = make_tenant(db, "Migration Darstellung")
    material = _material_list(db, tenant.id)
    aemtli = _aemtli_list(db, tenant.id)
    definition = make_element_definition(db, tenant.id, "Listen", blocks=[
        {"id": 1, "configuration_json": {"linked_list_id": str(material.public_id)}},
        {"id": 2, "configuration_json": {"linked_list_id": str(aemtli.public_id), "linked_list_highlight_empty": True}},
        {"id": 3, "configuration_json": {"linked_list_id": str(aemtli.public_id), "linked_list_display": "table"}},
        {"id": 4, "configuration_json": {"rows": []}},
    ])
    template = make_template(db, tenant.id)
    open_protocol = make_protocol(db, tenant.id, template.id, protocol_number="P-1")
    closed_protocol = make_protocol(db, tenant.id, template.id, protocol_number="P-2", status="abgeschlossen")
    open_block = make_protocol_element_block(db, make_protocol_element(db, open_protocol.id).id, {"linked_list_id": str(material.public_id)})
    old_id_block = make_protocol_element_block(db, make_protocol_element(db, open_protocol.id, sort_index=10).id, {"linked_list_id": aemtli.id})
    closed_block = make_protocol_element_block(db, make_protocol_element(db, closed_protocol.id).id, {"linked_list_id": str(aemtli.public_id)})

    migration.upgrade()
    db.expire_all()

    blocks = {block["id"]: block["configuration_json"] for block in db.get(type(definition), definition.id).configuration_json["blocks"]}
    assert blocks[1]["linked_list_display"] == "table"
    assert blocks[2]["linked_list_display"] == "assignment"
    assert blocks[2]["linked_list_highlight_empty"] is True
    assert blocks[3]["linked_list_display"] == "table"
    assert "linked_list_display" not in blocks[4]
    assert db.get(ProtocolElementBlock, open_block.id).configuration_snapshot_json["linked_list_display"] == "table"
    assert db.get(ProtocolElementBlock, old_id_block.id).configuration_snapshot_json["linked_list_display"] == "assignment"
    assert "linked_list_display" not in db.get(ProtocolElementBlock, closed_block.id).configuration_snapshot_json

    migration.downgrade()
    db.expire_all()
    assert "linked_list_display" not in db.get(ProtocolElementBlock, open_block.id).configuration_snapshot_json
    blocks = {block["id"]: block["configuration_json"] for block in db.get(type(definition), definition.id).configuration_json["blocks"]}
    assert "linked_list_display" not in blocks[2]


def test_migration_copy_matches_service(migration):
    """0790 trägt eine eingefrorene Kopie der Regel (kein App-Import in Migrationen); zum Stand 1.13
    muss sie mit app/services/list_display.py übereinstimmen."""
    from app.services import list_display

    snapshot = {"columns": [{"value_type": "text"}, {"value_type": "participants"}]}
    cases = [
        ({"linked_list_id": "x"}, ["text"]),
        ({"linked_list_id": "x"}, ["participant"]),
        ({"linked_list_id": "x"}, None),
        ({"linked_list_id": "x", "list_snapshot": snapshot}, ["text"]),
        ({"linked_list_id": "x", "list_snapshot": {"columns": [{}]}}, ["participants"]),
        ({"linked_list_id": "x", "linked_list_display": "table"}, ["participants"]),
        ({"linked_list_id": ""}, ["participants"]),
        ({"rows": []}, ["participants"]),
        ("kein dict", None),
    ]
    for config, types in cases:
        assert migration.with_display(config, types) == list_display.with_display(config, types), config


def test_pdf_ignores_malformed_role_ids_in_snapshot(db):
    tenant = make_tenant(db, "Darstellung kaputter Snapshot")
    definition = _aemtli_list(db, tenant.id)
    ctx = BuildContext(db=db, tenant_id=tenant.id, language="de")
    snapshot = {
        "snapshot_version": 2,
        "columns": [{"id": "k2", "title": "Ämtli", "value_type": "text", "sort_index": 10}, {"id": "k1", "title": "Wer", "value_type": "participants", "sort_index": 20}],
        "label_column_id": ["x"],
        "responsible_column_id": {"x": 1},
        "entries": [{"id": 1, "sort_index": 0, "values": {"k2": {"text_value": "Abwart"}}}],
    }
    table = list_provider.list_table(ctx, definition.id, {"list_snapshot": snapshot})
    assert [column.label for column in table.columns] == ["Ämtli", "Wer"]
