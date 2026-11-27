"""Collaboration-Audit F-05: Matrix - Zellsperren blockierten das Speichern anderer Zellen.

Vorher speicherte der Editor jede Zelle als ganzen Block (PATCH). Die REST-Prüfung lehnte ab,
sobald irgendeine Zelle des Blocks von jemand anderem gesperrt war, und zwei gleichzeitige Saves
verschiedener Zellen liefen in config_conflict. Jetzt: PATCH …/matrix-cells setzt nur die Zellen.
"""
from __future__ import annotations

import json
from dataclasses import replace

import pytest
from fastapi import HTTPException

from app.api.routes import protocol_elements as element_routes
from app.schemas.protocol import MatrixCellChange, MatrixCellsUpdate, ProtocolElementBlockUpdate
from tests.factories import (
    make_app_user,
    make_current_user,
    make_protocol,
    make_protocol_element,
    make_protocol_element_block,
    make_template,
    make_tenant,
)

CONFIG = {
    "rows": [{"id": "r1", "label": "Grill", "type": "text"}, {"id": "r2", "label": "Salat", "type": "text"}],
    "columns": [{"id": "c1", "title": "Samstag", "row_values": {}}, {"id": "c2", "title": "Sonntag", "row_values": {}}],
}


class _LockRedis:
    """Sperren wie in Redis: hocx:lock:<protocol>:<field_key> -> JSON des Halters."""

    def __init__(self) -> None:
        self.locks: dict[str, dict] = {}
        self.published: list[dict] = []

    def _value(self, key: str):
        field_key = key.split(":", 3)[3]
        holder = self.locks.get(field_key)
        return json.dumps(holder) if holder else None

    def get(self, key):
        return self._value(key)

    def mget(self, keys):
        return [self._value(key) for key in keys]

    def smembers(self, key):
        block_key = key.split(":", 3)[3]
        return {field_key for field_key in self.locks if field_key.startswith(f"{block_key}-cell-")}

    def srem(self, *args):
        return 0

    def publish(self, channel, message):
        self.published.append(json.loads(message))
        return 1


@pytest.fixture
def redis(monkeypatch):
    fake = _LockRedis()
    monkeypatch.setattr("app.core.redis_client.get_redis_sync", lambda: fake)
    monkeypatch.setattr("app.api.routes.protocol_elements.get_redis_sync", lambda: fake)
    return fake


def _setup(db):
    tenant = make_tenant(db)
    protocol = make_protocol(db, tenant.id, make_template(db, tenant.id).id)
    element = make_protocol_element(db, protocol.id)
    block = make_protocol_element_block(db, element.id, configuration_snapshot_json=json.loads(json.dumps(CONFIG)), element_type_code="matrix")
    users = []
    for name in ("anna", "beat"):
        account = make_app_user(db, email=f"{name}-{tenant.id}@matrix.test", first_name=name.title(), tenant_id=tenant.id, role_code="writer")
        users.append(replace(make_current_user(tenant.id, role="writer", user_id=account.id), user_public_id=account.public_id, display_name=account.display_name))
    return block, users


def _cell(read, column_id: str, row_id: str) -> dict:
    column = next(column for column in read.configuration_snapshot_json["columns"] if column["id"] == column_id)
    return column["row_values"].get(row_id, {})


def test_foreign_lock_on_another_cell_no_longer_blocks(db, redis):
    block, (anna, beat) = _setup(db)
    # Beat bearbeitet gerade Zelle r2 × c2
    redis.locks[f"block-{block.public_id}-cell-r2-c2"] = {"user_id": beat.user_id, "display_name": "Beat User", "connection_id": "x"}

    # Bisheriger Weg (ganzer Block): abgelehnt, obwohl Anna eine andere Zelle ändert (F-05)
    with pytest.raises(HTTPException) as exc_info:
        element_routes.patch_protocol_element_block(
            block.public_id, ProtocolElementBlockUpdate(configuration_snapshot_json=CONFIG), db=db, user=anna
        )
    assert exc_info.value.status_code == 409

    read = element_routes.set_matrix_cells(
        block.public_id, MatrixCellsUpdate(cells=[MatrixCellChange(column_id="c1", row_id="r1", value={"text_value": "Anna"})]), db=db, user=anna
    )
    assert _cell(read, "c1", "r1") == {"text_value": "Anna"}
    assert redis.published[-1]["field_key"] == f"block-{block.public_id}"
    assert redis.published[-1]["revision"] >= 1

    # Dieselbe Zelle, die Beat hält: weiter abgelehnt
    with pytest.raises(HTTPException) as exc_info:
        element_routes.set_matrix_cells(
            block.public_id, MatrixCellsUpdate(cells=[MatrixCellChange(column_id="c2", row_id="r2", value={"text_value": "x"})]), db=db, user=anna
        )
    assert exc_info.value.status_code == 409


def test_two_people_in_different_cells_both_persist(db, redis):
    block, (anna, beat) = _setup(db)
    element_routes.set_matrix_cells(
        block.public_id, MatrixCellsUpdate(cells=[MatrixCellChange(column_id="c1", row_id="r1", value={"text_value": "Anna"}, expected={})]), db=db, user=anna
    )
    # Beat ging vom selben (leeren) Stand aus, ändert aber eine andere Zelle: kein Konflikt
    read = element_routes.set_matrix_cells(
        block.public_id, MatrixCellsUpdate(cells=[MatrixCellChange(column_id="c2", row_id="r2", value={"text_value": "Beat"}, expected={})]), db=db, user=beat
    )
    assert _cell(read, "c1", "r1") == {"text_value": "Anna"}
    assert _cell(read, "c2", "r2") == {"text_value": "Beat"}


def test_same_cell_from_stale_state_is_a_conflict(db, redis):
    block, (anna, beat) = _setup(db)
    element_routes.set_matrix_cells(
        block.public_id, MatrixCellsUpdate(cells=[MatrixCellChange(column_id="c1", row_id="r1", value={"text_value": "Anna"}, expected={})]), db=db, user=anna
    )
    with pytest.raises(HTTPException) as exc_info:
        element_routes.set_matrix_cells(
            block.public_id, MatrixCellsUpdate(cells=[MatrixCellChange(column_id="c1", row_id="r1", value={"text_value": "Beat"}, expected={})]), db=db, user=beat
        )
    assert exc_info.value.status_code == 409
    assert exc_info.value.detail["code"] == "version_conflict"
    assert exc_info.value.detail["current"]["cell"] == {"text_value": "Anna"}


def test_removed_column_asks_for_reload(db, redis):
    block, (anna, _) = _setup(db)
    with pytest.raises(HTTPException) as exc_info:
        element_routes.set_matrix_cells(
            block.public_id, MatrixCellsUpdate(cells=[MatrixCellChange(column_id="weg", row_id="r1", value={"text_value": "x"})]), db=db, user=anna
        )
    assert exc_info.value.detail["code"] == "matrix_structure_changed"
